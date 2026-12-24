#!/usr/bin/env python3
"""newproject.py --- the New sheet: start a volume or a paper, keep its history, share it.

    /new                    the sheet (three steps: what it is, history, sharing)
    POST /new/upload        a Word file for "start from Word files", kept in a staging folder until Create
    POST /new/create        writes the spec and runs this file as a job:  python3 newproject.py SPEC.json
    /github/status          signed in or not;  POST /github/start, /github/poll, /github/signout  (github.py)

What Create does, in order, printing each step (the job page shows it):
  1. copy one a co-editor shared: `volume.py init` (clone, then the per-machine settings), and that is all;
     otherwise make the folder with volumes.create (no Git yet)
  2. from Word: each staged .docx becomes a chapter (scripts/ingest/ingest_docx.py), in the order given; a paper takes one
  3. version history: git init, your name as the author, a first saved version. With a Dropbox or iCloud folder the history
     lives outside it, on this Mac (~/.config/volume-editor/history/<name>.git), so the cloud never syncs Git's files
  4. GitHub: a private repository under the signed-in account, the first copy sent, co-editors invited by GitHub name
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import volumes as VOLS  # noqa: E402

CONF = Path(os.environ.get("VOLUME_APP_CONFIG") or Path.home() / ".config" / "volume-editor" / "config.json").parent
STAGE = CONF / "staging"
HISTORY = CONF / "history"


def cloud_dirs() -> dict:
    """Dropbox and iCloud Drive folders that exist on this Mac."""
    home = Path.home()
    out = {}
    for p in sorted((home / "Library" / "CloudStorage").glob("Dropbox*")) + [home / "Dropbox"]:
        if p.is_dir():
            out["dropbox"] = str(p)
            break
    ic = home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    if ic.is_dir():
        out["icloud"] = str(ic)
    return out


def git_name() -> str:
    r = subprocess.run(["git", "config", "--global", "user.name"], capture_output=True, text=True)
    return r.stdout.strip()


def git_email() -> str:
    r = subprocess.run(["git", "config", "--global", "user.email"], capture_output=True, text=True)
    return r.stdout.strip()


# ------------------------------------------------------------------------------------------------ staging Word files ---

def stage_dir(session: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,40}", session or ""):
        raise ValueError("bad session")
    d = STAGE / session
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_upload(session: str, name: str, stream, length: int) -> str:
    n = re.sub(r"[^\w.\-\[\] ,()+&']+", "_", Path(name).name).strip(". ") or "chapter.docx"
    if not n.lower().endswith(".docx"):
        raise ValueError("only .docx files")
    d = stage_dir(session)
    left = length
    with open(d / n, "wb") as out:
        while left > 0:
            chunk = stream.read(min(1 << 20, left))
            if not chunk:
                break
            out.write(chunk)
            left -= len(chunk)
    return n


def chapter_id(n: int, filename: str) -> str:
    stem = re.sub(r"^\d+[\s._-]*", "", Path(filename).stem)
    words = re.findall(r"[a-z0-9]+", stem.lower().replace("’", "").replace("'", ""))
    return f"{n:02d}-" + ("-".join(words[:5]) or "chapter")


# ------------------------------------------------------------------------------------------------ the steps ---

def say(msg: str) -> None:
    print(msg, flush=True)


def _git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    if check and r.returncode:
        raise RuntimeError(f"git {args[0]}: {(r.stderr or r.stdout).strip()}")
    return r


def take_in_word(dest: Path, kind: str, files: list[Path]) -> list[str]:
    import engine as E
    py = sys.executable
    done = []
    if kind == "paper":
        files = files[:1]
    toc = dest / "chapters" / "_toc.yaml"
    for i, f in enumerate(files, 1):
        cid = "paper" if kind == "paper" else chapter_id(i, f.name)
        say(f"Taking in {f.name} as {cid}…")
        if kind != "paper":                                 # the chapter list first: the converter checks the id against it
            t = toc.read_text(encoding="utf-8")
            t = re.sub(r"^contents:\s*\[\]\s*$", "contents:", t, flags=re.M)
            toc.write_text(t.rstrip("\n") + f"\n  - {cid}\n", encoding="utf-8")
        cmd = E.fix_cmd(dest, ["scripts/ingest/ingest_docx.py", "--docx", str(f), "--id", cid])
        r = subprocess.run([py, *cmd], cwd=dest, capture_output=True, text=True, timeout=900)
        if r.returncode:
            say(f"  could not take it in: {((r.stderr or r.stdout).strip().splitlines() or ['?'])[-1]}")
            continue
        done.append(cid)
    return done


def turn_on_history(dest: Path, name: str, email: str, separate: bool) -> None:
    args = ["init", "-q", "-b", "main"]
    if separate:
        gd = HISTORY / (dest.name + ".git")
        if gd.exists():
            raise RuntimeError(f"a history for a folder named {dest.name} already exists in {HISTORY}")
        gd.parent.mkdir(parents=True, exist_ok=True)
        args += ["--separate-git-dir", str(gd)]
    _git(args, dest)
    if name:
        _git(["config", "user.name", name], dest)
    _git(["config", "user.email", email or git_email() or "editor@localhost"], dest)
    import volume as V
    V.ensure_merge_driver(dest)
    _git(["add", "-A"], dest)
    _git(["commit", "-q", "-m", "First version"], dest)
    say("Version history is on: the first version is saved.")


def share_github(dest: Path, repo: str, title: str, invites: list[str]) -> str:
    import github as GH
    s = GH.stored()
    if not s:
        raise RuntimeError("not signed in to GitHub")
    login, token = s
    ok, url, html = GH.create_repo(token, repo, title)
    if not ok:
        raise RuntimeError(f"GitHub did not make the repository: {url}")
    say(f"Made the private repository {html}")
    _git(["remote", "add", "origin", url], dest)
    r = _git(["push", "-u", "origin", "main"], dest, check=False)
    if r.returncode:
        raise RuntimeError("the first copy could not be sent: " + (r.stderr.strip().splitlines() or ["?"])[-1])
    say("Sent the first copy.")
    full = re.sub(r"^https://github\.com/|\.git$", "", url)
    for who in invites:
        if "@" in who.strip("@"):
            say(f"  {who}: GitHub invites only by GitHub name. Send them the address {html} instead.")
            continue
        okk, msg = GH.invite(token, full, who)
        say(f"  {who}: {msg}" if okk else f"  {who}: not invited ({msg})")
    return html


def run(spec: dict) -> int:
    kind = spec.get("kind") or "volume"
    src = spec.get("src") or "new"
    if src == "clone":
        url = spec.get("clone_url", "").strip()
        if not re.match(r"^(https://|ssh://|git@)", url):
            say("That does not look like a repository address (it should start with https:// or git@).")
            return 2
        import volume as V
        if spec.get("remote_user") and spec.get("remote_tok") and url.startswith("https://"):
            import remotes as RM
            RM.store_global(url, spec["remote_user"], spec["remote_tok"])
        dest = Path(spec.get("parent") or "~/Documents/Volumes").expanduser() / V.repo_name(url)
        cmd = [sys.executable, str(HERE / "volume.py"), "init", "--yes", url, "--dir", str(dest)]
        if spec.get("git_name"):
            cmd += ["--git-name", spec["git_name"]]
        rc = subprocess.call(cmd)
        if rc == 0:
            say(f"Open: {dest}")                      # /new/open goes there when the job is done
        return rc
    share = spec.get("share") or "none"
    parent = spec.get("parent") or "~/Documents/Volumes"
    if share == "folder":
        cd = cloud_dirs().get(spec.get("cloud") or "dropbox")
        if not cd:
            say("No Dropbox or iCloud Drive folder was found on this Mac.")
            return 2
        parent = str(Path(cd) / "Volumes")
    Path(parent).expanduser().mkdir(parents=True, exist_ok=True)
    try:
        entry = VOLS.create(parent, spec.get("title", ""), kind, make_git=False,
                             facing=spec.get("facing") if kind == "facing" else None)
    except ValueError as e:
        say(str(e))
        return 2
    dest = Path(entry["path"])
    say(f"Made the {'facing translation' if kind == 'facing' else kind} in {dest}")
    if src == "word" and spec.get("session"):
        files = [stage_dir(spec["session"]) / n for n in spec.get("files", [])]
        files = [f for f in files if f.is_file()]
        got = take_in_word(dest, kind, files)
        if kind == "paper" and got:
            import prefs as PF
            PF.fill_front_matter(dest / "paper.md", spec.get("title", ""))
        say(f"Took in {len(got)} of {len(files)} Word file{'s' if len(files) != 1 else ''}.")
        shutil.rmtree(STAGE / spec["session"], ignore_errors=True)
    if spec.get("history", True) or share in ("github", "other"):
        try:
            import prefs as PF
            me = PF.get()
            turn_on_history(dest, spec.get("git_name", "").strip() or me["name"], spec.get("git_email", "").strip() or me["email"], separate=share == "folder")
        except RuntimeError as e:
            say(f"Version history could not be turned on: {e}")
            return 1
    if share == "github":
        try:
            share_github(dest, VOLS.slug(spec.get("repo") or dest.name).lower(), spec.get("title", ""),
                         [w for w in re.split(r"[,\s]+", spec.get("invite", "")) if w])
        except RuntimeError as e:
            say(f"Sharing on GitHub did not finish: {e}. The {kind} is made and works; share it later from Settings.")
            return 1
    if share == "other":
        import remotes as RM
        r = RM.connect(dest, spec.get("remote_url", ""), spec.get("remote_user", ""), spec.get("remote_tok", ""))
        if r.get("ok"):
            say(f"Sent the first copy to {r['web']}")
        else:
            VOLS.adopt(str(dest), True)
            say(f"Sharing did not finish: {r.get('error')} The {kind} is made and works; connect it later in Settings.")
            return 1
    VOLS.adopt(str(dest), True)
    say("Done.")
    say(f"Open: {dest}")
    return 0


# ------------------------------------------------------------------------------------------------ the sheet ---

CSS = """
html,body{background:#E9E6DF}main{max-width:1060px}
.sheet{display:flex;background:#fff;border-radius:14px;box-shadow:0 10px 40px rgba(0,0,0,.14);overflow:hidden}
.sheet>section{flex:1 1 0;min-width:0;padding:30px 34px}
.sheet>aside{flex:0 0 280px;background:#F8F6F1;border-left:1px solid #E3DED3;padding:30px 24px}
.steps{list-style:none;display:flex;gap:6px;padding:0;margin:0 0 22px;flex-wrap:wrap}
.steps button{display:flex;align-items:center;gap:8px;border:0;border-radius:99px;padding:5px 12px 5px 5px;background:transparent;color:#4A5158;font-weight:400}
.sheet .steps button:hover{background:#F1EEE7}.sheet .steps button.on{background:#DCE9EE;color:#123E4F;font-weight:600}
.steps i{display:inline-flex;width:22px;height:22px;border-radius:50%;align-items:center;justify-content:center;font-size:12px;font-style:normal;background:#E7E2D6;color:#4A5158}
.steps .on i,.steps .done i{background:#1F5C73;color:#fff}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-bottom:18px}
.sheet .card{white-space:normal;overflow-wrap:anywhere;text-align:left;border:1.5px solid #E3DED3;background:#fff;border-radius:10px;padding:12px 14px;color:#23272B;font-weight:400}
.sheet .card:hover{background:#FAF8F3}.sheet .card.on{border-color:#1F5C73;background:#EEF5F8}.card b{display:block;font-size:15px}.card span{display:block;color:#5E656C}
.opt{display:flex;gap:10px;align-items:flex-start;padding:8px 10px;border-radius:8px;cursor:pointer}.opt.on{background:#F3F0E8}.opt span span{display:block;color:#5E656C}
.fld{display:flex;flex-direction:column;gap:4px;margin:0 0 14px;max-width:520px}.fld>span{color:#4A5158}
.fld input[type=text]{min-width:0;width:100%;padding:8px 10px;border-radius:8px;border:1px solid #D6CFC0}
.box{background:#F8F6F1;border:1px solid #E3DED3;border-radius:10px;padding:14px 16px;margin-bottom:16px}
.foot{display:flex;gap:10px;margin-top:28px;padding-top:18px;border-top:1px solid #EEEAE1;align-items:center}
.drop{border:2px dashed #CFC8B8;border-radius:10px;padding:18px;text-align:center;color:#5E656C;margin:6px 0 10px}.drop.over{border-color:#1F5C73;background:#EEF5F8}
.files div{display:flex;gap:8px;align-items:center;font-size:13px;padding:3px 0}.files code{background:#F1EEE7;border-radius:5px;padding:0 6px}
.tree{font:12.5px/1.75 ui-monospace,Menlo,monospace}.tree div{display:flex;flex-wrap:wrap;align-items:baseline;column-gap:10px;line-height:1.5;padding:2px 0}.tree small{font:12px system-ui;color:#5E656C;margin-left:auto;text-align:right;white-space:nowrap}
.code{font:600 26px ui-monospace,Menlo,monospace;letter-spacing:.12em;background:#fff;border:1px solid #D6CFC0;border-radius:8px;padding:6px 14px;display:inline-block}
.gh{background:#23272B}.sheet button.gh:hover{background:#000}
.note{background:#FBF0CF;color:#6B4E00;border-radius:8px;padding:10px 12px;white-space:normal;max-width:600px}
.st{display:none;white-space:normal;font-size:inherit;font-weight:inherit;padding:0;border-radius:0}.st.on{display:block}   /* not the app-wide .st pill */
#where{overflow-wrap:anywhere;word-break:break-all}
.tree div{display:grid!important;grid-template-columns:auto 1fr;column-gap:12px}.tree small{margin-left:0!important;text-align:right;white-space:normal!important}
.prow{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,190px) auto;gap:8px;margin-bottom:8px;align-items:center}.prow input{min-width:0;padding:8px 10px;border-radius:8px;border:1px solid #D6CFC0}.prow button{padding:4px 10px}
.chips{display:flex;flex-wrap:wrap;gap:6px}.chip{border:1px solid #D6CFC0;background:#fff;color:#3B434B;border-radius:99px;padding:3px 11px;font-size:13px;font-weight:400}.chip.on{background:#DCE9EE;border-color:#9CC3D1;color:#123E4F;font-weight:600}
.explain p{font-size:13px;line-height:1.5;color:#30363C;margin:0 0 10px;white-space:normal}.rmsteps{font-size:13.5px;font-weight:400;padding-left:20px;margin:6px 0 12px;white-space:normal}.rmsteps li{margin:3px 0}
.rmsvc{display:flex;flex-direction:column;gap:2px;margin-bottom:6px}.rmopt{display:flex;gap:10px;align-items:flex-start;padding:6px 8px;border-radius:8px;cursor:pointer;white-space:normal}.rmopt span span{display:block;color:#5E656C;font-size:13px}.rmform input[type=password]{min-width:0;width:100%;padding:8px 10px;border-radius:8px;border:1px solid #D6CFC0}
"""

JS = r"""
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const ST={step:1,people:[{name:ME,side:'both'}],kind:['paper','facing'].includes(new URLSearchParams(location.search).get('kind'))?new URLSearchParams(location.search).get('kind'):'volume',extras:{intro:1,comm:1,bib:1,idx:1},src:'new',share:'none',cloud:CLOUD.dropbox?'dropbox':'icloud',files:[],gh:null,flow:null};
const SESSION=Math.random().toString(36).slice(2,12)+Date.now().toString(36);
function post(u,o){return fetch(u,{method:'POST',body:new URLSearchParams(Object.assign({token:TOKEN},o))}).then(r=>r.json())}
function slug(t){return t.trim().normalize('NFKD').replace(/[\u0300-\u036f]/g,'').replace(/ß/g,'ss').replace(/ł/g,'l').replace(/Ł/g,'L').replace(/ø/g,'o').replace(/Ø/g,'O').replace(/[^A-Za-z0-9._-]+/g,'-').replace(/^-+|-+$/g,'').slice(0,60)||'…'}
function draw(){
 $$('.steps button').forEach((b,i)=>{b.classList.toggle('on',ST.step===i+1);b.classList.toggle('done',ST.step>i+1);b.querySelector('i').textContent=ST.step>i+1?'✓':String(i+1)});
 $$('.st').forEach((s,i)=>s.classList.toggle('on',ST.step===i+1&&ST.src!=='clone'||(ST.src==='clone'&&i===0&&ST.step===1)));
 $$('[data-kind]').forEach(b=>b.classList.toggle('on',b.dataset.kind===ST.kind));
 $$('[data-share]').forEach(b=>b.classList.toggle('on',b.dataset.share===ST.share));
 $$('.opt').forEach(o=>{const on=o.querySelector('input').value===ST.src;o.classList.toggle('on',on);o.querySelector('input').checked=on});
 const vol=ST.kind==='volume',fac=ST.kind==='facing';$('#facbox').style.display=fac?'':'none';$$('.opt').forEach(o=>{if(o.querySelector('input').value!=='new')o.style.display=fac?'none':''});if(fac&&ST.src!=='new'){ST.src='new'}
 $$('[data-x]').forEach(b=>b.classList.toggle('on',!!ST.extras[b.dataset.x]));$('#fpeople').style.display=fac?'':'none';if(fac)people();
 $('#hint-new').textContent=fac?'The first part of the text as a pair of files, and the chapters ticked above':'An empty '+(vol?'volume: chapters are added from the Overview':'paper, paper.md, ready to write');
 $('#hint-word').textContent=vol?'Drop in the chapters you have, one .docx each':'Drop in the .docx you have';
 {const one=ST.kind==='paper';$('#lbl-word').textContent=one?'Start from a Word file':'Start from Word files';$('#drop-word').textContent=one?'Drop the .docx here, or':'Drop .docx files here, or';
  $('#choose-word').textContent=one?'choose it':'choose them';$('#pick').multiple=!one;
  $('#note-word').textContent=one?'It becomes the paper; comments and footnotes come along.':'Each becomes a chapter, in this order; comments and footnotes come along.'}
 $('#wordbox').style.display=ST.src==='word'?'':'none';$('#clonebox').style.display=ST.src==='clone'?'':'none';$('#titlebox').style.display=ST.src==='clone'?'none':'';
 const t=$('#title').value.trim(),sl=slug(t);
 $('#where').textContent=(ST.share==='folder'?(CLOUD[ST.cloud]||'(no cloud folder found)')+'/Volumes':$('#parent').value)+'/'+sl;
 $('#repo').placeholder=sl.toLowerCase();
 // the folder preview
 const L=$('#fl').value,R=$('#fr').value;
 const T=fac?[[sl+'/','',0],['contents.yaml','the book in order',1],['text/','the facing parts',1],['01-text.'+L+'.md','left page',2],['01-text.'+R+'.md','right page, same paragraph ids',2],['chapters/','introduction, commentary…',1],['library.bib','references',1],['style/','PDF (LaTeX) and Word layout',1],['project.yaml','languages, who edits which side',1]]:vol?[[sl+'/','',0],['chapters/','one .md per chapter',1],['_toc.yaml','order and parts',2],['bib/volume.bib','all references',1],['style/','Word and PDF layout',1],['sent/','what went to authors',1],['project.yaml','title and settings',1],['TODO.md','your to-do list, once you add one',1]]
  :[[sl+'/','',0],['paper.md','the text',1],['paper-library.bib','references',1],['style/','layout',1],['project.yaml','title and settings',1],['TODO.md','your to-do list, once you add one',1]];
 const hist=$('#hist').checked||ST.share==='github'||ST.share==='other';
 $('#gnamebox').style.display=$('#gnamenote').style.display=$('#hist').checked?'':'none';
 if(hist)T.push([ST.share==='folder'?'(history)':'.git/',ST.share==='folder'?'kept on this Mac, outside the cloud folder':(ST.step>=2?'version history':'added in step 2'),1]);
 const tr=$('#tree');tr.innerHTML='';T.forEach(x=>{const d=document.createElement('div');d.style.paddingLeft=(x[2]*18)+'px';const a=document.createElement('span');a.textContent=x[0];if(!x[2])a.style.fontWeight=600;const n=document.createElement('small');n.textContent=x[1];d.append(a,n);tr.append(d)});
 $('#ghbox').style.display=ST.share==='github'?'':'none';$('#otherbox').style.display=ST.share==='other'?'':'none';
 $('#asfold').style.display=ST.step===3&&ST.src!=='clone'?'none':'';$('#asshare').style.display=ST.step===3&&ST.src!=='clone'?'':'none';$('#folderbox').style.display=ST.share==='folder'?'':'none';
 $('#back').style.display=ST.step>1?'':'none';const last=ST.step===3||ST.src==='clone';$('#next').style.display=last?'none':'';$('#create').style.display=last?'':'none';
 $('#create').textContent=ST.src==='clone'?'Copy and open':'Create and open';
 $('#create').disabled=ST.src==='clone'?!$('#url').value.trim():(!t||(ST.share==='github'&&!(ST.gh&&ST.gh.signed_in))||(ST.share==='other'&&!$('#npurl').value.trim())||(ST.src==='word'&&!ST.files.length));
 $('#skip').style.display=ST.step===3&&ST.share!=='none'?'':'none';
 const g=ST.gh;$('#gh-out').style.display=g&&g.signed_in?'none':'';$('#gh-in').style.display=g&&g.signed_in?'':'none';
 if(g&&g.signed_in)$('#gh-who').textContent='Signed in as '+g.login;
 if(g&&!g.configured&&!g.signed_in){$('#gh-sign').disabled=true;$('#gh-msg').textContent='GitHub sign-in is not set up in this copy of the app yet. Choose another way for now, or share later.'}
}
$$('.steps button').forEach((b,i)=>b.onclick=()=>{ST.step=i+1;draw()});
$$('[data-kind]').forEach(b=>b.onclick=()=>{ST.kind=b.dataset.kind;draw()});
// the people of a facing translation: a row each (name, side), as many as needed
function people(){const L=$('#plist'),ln=$('#fl').selectedOptions[0].textContent,rn=$('#fr').selectedOptions[0].textContent;
 if(L.dataset.k===JSON.stringify([ST.people.length,ln,rn]))return;L.dataset.k=JSON.stringify([ST.people.length,ln,rn]);L.innerHTML='';
 ST.people.forEach((p,i)=>{const r=document.createElement('div');r.className='prow';
  const n=document.createElement('input');n.type='text';n.value=p.name;n.placeholder=i?'Name':'Your name';n.oninput=()=>{p.name=n.value};
  const s=document.createElement('select');[['both','Both sides'],['left',ln+' (left)'],['right',rn+' (right)']].forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;o.selected=p.side===v;s.append(o)});s.onchange=()=>{p.side=s.value};
  const x=document.createElement('button');x.type='button';x.className='alt';x.textContent='✕';x.title='Remove';x.disabled=ST.people.length<2;x.onclick=()=>{ST.people.splice(i,1);people()};
  r.append(n,s,x);L.append(r)})}
$('#padd').onclick=()=>{ST.people.push({name:'',side:'right'});people();const ins=$$('#plist input');ins[ins.length-1].focus()};
$$('[data-x]').forEach(b=>b.onclick=()=>{ST.extras[b.dataset.x]=ST.extras[b.dataset.x]?0:1;draw()});$$('#facbox select').forEach(x=>x.onchange=draw);
$$('[data-share]').forEach(b=>b.onclick=()=>{ST.share=b.dataset.share;if(ST.share==='github'&&!ST.gh)ghStatus();draw()});
$$('.opt input').forEach(i=>i.onchange=()=>{ST.src=i.value;if(ST.src==='clone')ST.step=1;draw()});
$$('input[type=text],#hist,#cloud').forEach(i=>i.addEventListener('input',draw));
$('#cloud').onchange=e=>{ST.cloud=e.target.value;draw()};
$('#next').onclick=()=>{ST.step=Math.min(3,ST.step+1);draw()};$('#back').onclick=()=>{ST.step=Math.max(1,ST.step-1);draw()};
$('#skip').onclick=()=>{ST.share='none';draw()};
// Word files
const dz=$('#drop');dz.ondragover=e=>{e.preventDefault();dz.classList.add('over')};dz.ondragleave=()=>dz.classList.remove('over');
dz.ondrop=e=>{e.preventDefault();dz.classList.remove('over');up([...e.dataTransfer.files])};$('#pick').onchange=e=>up([...e.target.files]);
async function up(fs){for(const f of fs){if(!/\.docx$/i.test(f.name))continue;const r=await fetch('/new/upload?session='+SESSION+'&name='+encodeURIComponent(f.name),{method:'POST',headers:{'X-Token':TOKEN},body:f}).then(r=>r.json());
 if(r.ok&&!ST.files.includes(r.name))ST.files.push(r.name)}if(ST.kind==='paper')ST.files=ST.files.slice(-1);files();draw()}
function files(){const L=$('#files');L.innerHTML='';ST.files.forEach((n,i)=>{const d=document.createElement('div');const c=document.createElement('code');c.textContent=n;
 const up=document.createElement('button');up.type='button';up.className='alt';up.textContent='↑';up.title='Earlier';up.style.padding='0 8px';up.onclick=()=>{if(i){ST.files.splice(i-1,0,ST.files.splice(i,1)[0]);files()}};
 const x=document.createElement('button');x.type='button';x.className='alt';x.textContent='✕';x.title='Leave out';x.style.padding='0 8px';x.onclick=()=>{ST.files.splice(i,1);files();draw()};
 d.append(String(i+1)+'.',c,up,x);L.append(d)})}
// GitHub
async function ghStatus(){ST.gh=await fetch('/github/status').then(r=>r.json());draw()}
$('#gh-sign').onclick=async()=>{const r=await post('/github/start',{});if(!r.ok){$('#gh-msg').textContent=r.error;return}
 $('#gh-code').textContent=r.user_code;$('#gh-wait').style.display='';$('#gh-msg').textContent='';try{await navigator.clipboard.writeText(r.user_code)}catch(e){}
 fetch('/open-url?u='+encodeURIComponent(r.verification_uri));ST.flow=r.flow;poll((r.interval||5)*1000)};
async function poll(ms){if(!ST.flow)return;const r=await post('/github/poll',{flow:ST.flow});
 if(r.state==='waiting')return setTimeout(()=>poll(ms),ms);ST.flow=null;$('#gh-wait').style.display='none';
 if(r.state==='done'){ST.gh={signed_in:true,login:r.login,configured:true};draw()}else $('#gh-msg').textContent=r.state==='denied'?'GitHub sign-in was declined.':r.state==='expired'?'The code ran out. Press Sign in again.':(r.error||'That did not work.')}
$('#gh-out-btn').onclick=async()=>{await post('/github/signout',{});ghStatus()};
// folder picker
document.addEventListener('DOMContentLoaded',async()=>{if(await pickFolderAvailable())$('#pickp').style.display=''});
$('#pickp').onclick=async()=>{const p=await pickFolder('Choose where the new folder goes',TOKEN);if(p){$('#parent').value=p.replace(/\/$/,'');draw()}};
// create
$('#create').onclick=()=>{const f=$('#cf');const spec={kind:ST.kind,src:ST.src,title:$('#title').value.trim(),parent:$('#parent').value.trim(),history:$('#hist').checked,
  git_name:$('#gname').value.trim(),share:ST.share,cloud:ST.cloud,repo:$('#repo').value.trim(),invite:$('#invite').value,clone_url:$('#url').value.trim(),session:SESSION,files:ST.files,
  remote_url:ST.share==='other'?$('#npurl').value.trim():'',remote_user:ST.share==='other'?$('#npuser').value.trim():$('#cluser').value.trim(),remote_tok:ST.share==='other'?$('#nptok').value:$('#cltok').value,
  facing:ST.kind==='facing'?{left:$('#fl').value,right:$('#fr').value,people:ST.people.filter(p=>p.name.trim()),extras:Object.keys(ST.extras).filter(k=>ST.extras[k]),text:$('#ftext').value}:null};
 f.spec.value=JSON.stringify(spec);f.submit()};
draw();
"""


def page(S, v) -> bytes:
    import setup_pages as SP
    import remotes as RM
    e = S.e
    cl = cloud_dirs()
    import prefs as PF
    _p = PF.get()
    me = _p["name"] or git_name()
    parent_dir = e(_p["parent"])
    import facing as FC

    def langs(sel):
        return "".join(f"<option value='{k}'{' selected' if k == sel else ''}>{e(n)}</option>" for k, n in FC.FM.LANGS.items())
    chips = "".join(f"<button type=button class=chip data-x={k}>{n}</button>" for k, n in
                    (("intro", "Introduction"), ("abbr", "Abbreviations"), ("comm", "Commentary"), ("app", "Appendix"), ("bib", "Bibliography"), ("idx", "Index locorum")))
    FACING_BOX = (f"<div id=facbox class=box style='display:none'><div style='display:grid;grid-template-columns:1fr 1fr;gap:4px 14px'>"
                  f"<label class=fld><span>Left page</span><select id=fl>{langs('grc')}</select></label>"
                  f"<label class=fld><span>Right page</span><select id=fr>{langs('en')}</select></label>"
                  "</div>"
                  f"<div class=by style='margin:8px 0 6px'>Also in the book</div><div class=chips>{chips}</div>"
                  "<label class=fld style='margin-top:10px'><span>The original’s text, if you have it (optional): one paragraph per block, numbered 1, 2, 3…</span>"
                  "<textarea id=ftext rows=4 style='width:100%;font:13px/1.5 ui-monospace,Menlo,monospace;border:1px solid #D6CFC0;border-radius:8px;padding:8px'></textarea></label></div>"
                  "<div id=fpeople class=box style='display:none'><div style='font-weight:600;margin-bottom:2px'>Who works on it</div>"
                  "<div class=by style='margin:0 0 10px'>Just you, or as many as there are. Each person’s side decides who is named over that column; you can change it later in project.yaml.</div>"
                  f"<div id=plist></div><button type=button class=alt id=padd style='font-size:13px;padding:4px 12px'>+ Add a person</button></div>")
    body = f"""<h1 style='margin-bottom:14px'>New academic project</h1>
<div class=sheet><section>
<ol class=steps><li><button type=button><i>1</i>What it is</button></li><li><button type=button><i>2</i>History</button></li><li><button type=button><i>3</i>Sharing</button></li></ol>

<div class='st on'>
<h2 style='margin:0 0 4px'>What are you starting?</h2><p class=by style='margin:0 0 16px'>You can change any of this later in Settings, and a paper can grow into a volume.</p>
<div class=cards><button type=button class=card data-kind=volume><b>An edited volume</b><span>Several chapters, authors and rounds</span></button>
<button type=button class=card data-kind=paper><b>A paper</b><span>One text, with or without co-authors</span></button>
<button type=button class=card data-kind=facing><b>A facing translation</b><span>Original and translation on facing pages, with commentary</span></button></div>
{FACING_BOX}
<div style='display:flex;flex-direction:column;gap:6px;margin-bottom:16px'>
<label class=opt><input type=radio name=src value=new><span><b>Start empty</b><span id=hint-new></span></span></label>
<label class=opt><input type=radio name=src value=word><span><b id=lbl-word>Start from Word files</b><span id=hint-word></span></span></label>
<label class=opt><input type=radio name=src value=clone><span><b>Copy one a co-editor shared</b><span>Paste the address they sent you (Codeberg, GitHub, GitLab…)</span></span></label></div>
<div id=wordbox style='display:none'><div class=drop id=drop><span id=drop-word>Drop .docx files here, or</span> <label style='color:#1F5C73;text-decoration:underline;cursor:pointer'><span id=choose-word>choose them</span><input type=file id=pick accept='.docx' multiple hidden></label>
<div class=by style='margin-top:4px' id=note-word>Each becomes a chapter, in this order; comments and footnotes come along.</div></div><div class=files id=files></div></div>
<div id=clonebox style='display:none'><label class=fld><span>Address of the shared copy</span><input type=text id=url placeholder='https://codeberg.org/…/….git'></label>
<details style='margin:0 0 10px'><summary class=by style='cursor:pointer'>A private copy on Codeberg, GitLab or another site: your sign-in</summary>
<label class=fld><span>Your user name on that site</span><input type=text id=cluser autocomplete=off></label>
<label class=fld><span>Access token (or password)</span><input type=password id=cltok autocomplete=off></label></details>
<p class=by>If it is private, they must add you on that site first. For GitHub, sign in first (step 3 of a new one, or Settings); for other sites, give your sign-in above.</p></div>
<div id=titlebox><label class=fld><span>Title</span><input type=text id=title autocomplete=off></label></div>
<div id=wherebox style='display:flex;align-items:center;gap:10px;flex-wrap:wrap'><span class=by>Saved in</span><span class=mono id=where style='background:#F1EEE7;border-radius:6px;padding:3px 8px'></span></div>
<label class=fld id=parentbox style='margin-top:10px'><span class=by>Folder it goes in</span><span style='display:flex;gap:8px'><input type=text id=parent value='{parent_dir}'><button type=button class=alt id=pickp style='display:none'>Choose…</button></span></label>
</div>

<div class=st>
<h2 style='margin:0 0 4px'>Keep a history of every version</h2>
<p style='margin:0 0 16px;color:#4A5158;max-width:560px'>The app saves a version each time you sync, bring in a Word file or send a chapter out, so you can always compare with or go back to an earlier state. You never need to type a command for it.</p>
<div class=box><label style='display:flex;gap:10px;align-items:flex-start'><input type=checkbox id=hist checked style='margin-top:3px'><span><b>Turn on version history</b><span style='display:block;color:#5E656C'>Recommended. Works offline, on this Mac only, until you share it in the next step.</span></span></label></div>
<label class=fld id=gnamebox style='max-width:360px'><span>Your name in the history</span><input type=text id=gname value='{e(me)}'></label>
<p class=by style='margin:0' id=gnamenote>Shown next to your saved versions. (Behind the scenes this is Git.)</p>
</div>

<div class=st>
<h2 style='margin:0 0 4px'>Share with your co-editors</h2><p style='margin:0 0 16px;color:#4A5158'>Pick how the others get your changes. You can skip this and do it later.</p>
<div style='display:flex;flex-direction:column;gap:10px;margin-bottom:16px'>
<button type=button class=card data-share=other><b>Codeberg, GitLab or your university’s server</b><span>A private online copy on a site you choose; Codeberg is a non-profit in the EU. Everyone syncs with one button and sees who changed what.</span></button>
<button type=button class=card data-share=github><b>GitHub</b><span>The same, on GitHub, with a one-step sign-in from the app.</span></button>
<button type=button class=card data-share=folder{'' if cl else ' disabled'}><b>Dropbox or iCloud folder</b><span>{'No account needed. Best when one person edits at a time.' if cl else 'No Dropbox or iCloud Drive folder on this Mac.'}</span></button>
<button type=button class=card data-share=none><b>Only on this Mac</b><span>You can share it later.</span></button></div>
<div id=ghbox class=box style='display:none'>
<div id=gh-out><button type=button class=gh id=gh-sign>Sign in with GitHub</button>
<p class=by style='margin:8px 0 0'>Opens your browser once. No token to copy: the sign-in is kept in your Mac’s Keychain.</p>
<div id=gh-wait style='display:none;margin-top:12px'><p style='margin:0 0 6px'>Type this code on the GitHub page that opened (it is also on your clipboard):</p><span class=code id=gh-code></span><p class=by>Waiting for GitHub…</p></div>
<p class=warn id=gh-msg style='margin:8px 0 0;background:none;padding:0'></p></div>
<div id=gh-in style='display:none'><div style='display:flex;gap:12px;align-items:center;margin-bottom:10px'><b style='color:#245C2F' id=gh-who></b><button type=button class=alt id=gh-out-btn style='padding:2px 10px;font-size:12px'>Sign out</button></div>
<label class=fld><span>Private repository</span><input type=text id=repo class=mono></label>
<label class=fld><span>Invite co-editors (GitHub names, separated by commas)</span><input type=text id=invite placeholder='nora-h, wen-li'></label></div></div>
<div id=otherbox class=box style='display:none'>{RM.form_html(S, None, 'np')}</div>
<div id=folderbox style='display:none'><label class=fld style='max-width:260px'><span>Which</span><select id=cloud>{''.join(f"<option value={k}>{'Dropbox' if k == 'dropbox' else 'iCloud Drive'}</option>" for k in cl)}</select></label>
<p class=note>The folder goes into Dropbox or iCloud and the history stays on this Mac. Fine for one editor. With several editors editing at once, the cloud folder can keep two copies of a chapter, and the app will ask you to settle them.</p></div>
</div>

<div class=foot><button type=button class=alt id=back style='display:none'>Back</button><span style='flex:1'></span>
<button type=button class=alt id=skip style='display:none;border:0'>Skip for now</button><button type=button id=next>Continue</button><button type=button id=create style='display:none'>Create and open</button></div>
</section>
<aside><div id=asfold><div style='font:600 12px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C;margin-bottom:10px'>What goes in the folder</div>
<div class=tree id=tree></div><p class=by style='margin-top:16px'>Plain files you can open without the app. Chapters are Markdown, references are one .bib file, and the to-do list is TODO.md.</p></div>
<div id=asshare class=explain style='display:none'><div style='font:600 12px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C;margin-bottom:10px'>Sharing, in plain words</div>{RM.EXPLAIN}</div></aside></div>
<form id=cf method=post action='/new/create' style='display:none'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=spec></form>
<script>const TOKEN={json.dumps(S.TOKEN)},CLOUD={json.dumps(cl)},ME={json.dumps(me)};{JS}{RM.FORM_JS}</script>"""
    return SP.page(S, v, "New", f"<style>{CSS}</style>" + body, "volumes")


def opened(jid: str) -> str:
    """Where "Open it" goes after a New project job: the project it made ("Open: <folder>" in its log), else the app."""
    import exports as X
    import volume as V
    from urllib.parse import quote
    j = X.job_json(jid) or {}
    made = [ln[6:].strip() for ln in j.get("lines", []) if ln.startswith("Open: ")]
    if made:
        want = Path(made[-1]).expanduser().resolve()
        for v in V.load_cfg().get("volumes", []):
            if Path(v["path"]).expanduser().resolve() == want:
                return "/workspace?v=" + quote(v["name"])
    return "/workspace"


def start(S, form) -> tuple[int, bytes]:
    """Write the spec to a file and run this module as a job; the job page shows each step."""
    import exports as X
    try:
        spec = json.loads((form.get("spec") or ["{}"])[0])
    except ValueError:
        return 400, b"bad request"
    spec = {k: spec.get(k) for k in ("kind", "src", "title", "parent", "history", "git_name", "share", "cloud", "repo", "invite", "clone_url", "session", "files",
                                    "remote_url", "remote_user", "remote_tok", "facing")}
    STAGE.mkdir(parents=True, exist_ok=True)
    f = STAGE / f"spec-{int(time.time() * 1000)}.json"
    f.touch(mode=0o600)
    f.write_text(json.dumps(spec), encoding="utf-8")          # holds a token for a moment: read and deleted by the job
    title = "Copy the shared volume" if spec.get("src") == "clone" else f"Make the new {'facing translation' if spec.get('kind') == 'facing' else spec.get('kind') or 'volume'}"
    jid = X.start_job(title, [sys.executable, str(HERE / "newproject.py"), str(f)], HERE, S.tool_env(None), back=("/new/open", "Open it"), project=None)
    return 303, f"/job/{jid}".encode()


if __name__ == "__main__":
    if os.environ.get("VE_WEB_USER"):                 # the web version: this person's settings (name in the front matter)
        import who as WHO
        WHO.set_user(os.environ["VE_WEB_USER"])
    p = Path(sys.argv[1])
    spec = json.loads(p.read_text(encoding="utf-8"))
    p.unlink(missing_ok=True)
    sys.exit(run(spec))
