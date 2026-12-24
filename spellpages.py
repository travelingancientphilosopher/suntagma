"""spellpages.py --- the "Spelling and style" page of the app (imported by server.py).

    /spelling                 the page: run a check, read the findings per chapter, add words to the shared word list
    /spelling/run  (POST)     start a check in the background (chapter, lt)         -> {"ok":true,"id":...}
    /spelling/status          is it done?                                            -> {"state":"running|done|error",...}
    /spelling/terms (POST)    start the "common terms" scan (unknown words ranked by chapters)
    /spelling/accept (POST)   add words to the shared word list (the volume's own accept.txt)
    /spelling/forget (POST)   take words out of it again
    /spelling/ignore (POST)   hide one finding for good (or, for a grammar rule, switch the rule off); /spelling/unignore undoes it
    /spelling/goto            open the reading page at the place of a finding (line -> paragraph)

The checking itself is the volume's `scripts/checks/check_spelling.py` (Vale for spelling and house style, optionally
LanguageTool for grammar), run with `--json`. Nothing in chapters/ is ever changed; the only file written is the
shared word list (style/vale/styles/config/vocabularies/House/accept.txt), plus a cached copy of the last result in
build/spelling-last.json.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import paths as P

SCRIPT = "scripts/checks/check_spelling.py"
VOCAB = "style/vale/styles/config/vocabularies/House/accept.txt"     # a new project's; vocab_path() reads the project's own


def vocab_path(root: Path) -> Path:
    """The shared word list, under the name `Vocab = ...` in the project's vale.ini gives it."""
    try:
        m = re.search(r"^\s*Vocab\s*=\s*(\S+)", (root / "style/vale/vale.ini").read_text(encoding="utf-8"), re.M)
    except OSError:
        m = None
    return root / (f"style/vale/styles/config/vocabularies/{m.group(1)}/accept.txt" if m else VOCAB)
CACHE = "build/spelling-last.json"
TERMS_CACHE = "build/spelling-terms.json"
IGNORED = "style/languagetool/ignored-findings.jsonl"
DISABLED = "style/languagetool/disabled-rules.txt"

_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


# ------------------------------------------------------------------------------------------------ tools ---
def tools(S, root: Path) -> dict:
    env = S.tool_env(root)
    path = env.get("PATH", "")
    vale = env.get("VALE") or shutil.which("vale", path=path)
    lt_cmd = shutil.which("languagetool-server", path=path)
    lt_home = env.get("LT_HOME") and (Path(env["LT_HOME"]) / "languagetool-server.jar").exists()
    java = shutil.which("java", path=path)
    lt_url = env.get("LT_URL")
    lt_running = False
    try:
        with urllib.request.urlopen("http://localhost:8081/v2/languages", timeout=0.6) as r:
            lt_running = r.status == 200
    except Exception:
        pass
    return {"vale": vale, "lt": bool(lt_cmd or lt_home or lt_url or lt_running), "java": bool(java),
            "script": __import__("engine").script(root, SCRIPT).exists(), "vocab": vocab_path(root).exists()}


def read_vocab(root: Path) -> list[str]:
    p = vocab_path(root)
    if not p.exists():
        return []
    return [w.strip() for w in p.read_text(encoding="utf-8").splitlines() if w.strip()]


def _good_word(w: str) -> bool:
    return bool(w) and len(w) <= 60 and not w.startswith("-") and re.fullmatch(r"[^\s]+", w) is not None


def accept(S, root: Path, words: list[str]) -> dict:
    words = [w for w in dict.fromkeys(words) if _good_word(w)]
    if not words:
        return {"ok": False, "error": "no words"}
    r = S.run_script(root, [SCRIPT, "--accept", *words])
    return {"ok": r.returncode == 0, "message": (r.stdout.strip().splitlines() or [""])[-1], "error": r.stderr.strip()[-300:],
            "count": len(read_vocab(root))}


def forget(root: Path, words: list[str]) -> dict:
    p = vocab_path(root)
    cur = read_vocab(root)
    keep = [w for w in cur if w not in set(words)]
    p.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
    return {"ok": True, "removed": len(cur) - len(keep), "count": len(keep)}


# ------------------------------------------------------------------------------------------------ ignoring ---
def read_ignored(root: Path) -> list[dict]:
    out = []
    try:
        for ln in (root / IGNORED).read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def write_ignored(root: Path, items: list[dict]) -> None:
    p = root / IGNORED
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(i, ensure_ascii=False, sort_keys=True) + "\n" for i in items), encoding="utf-8")


def ignore(root: Path, c: str, r: str, m: str, x: str) -> dict:
    items = read_ignored(root)
    it = {"c": c, "r": r, "m": m, "x": x}
    if it not in items:
        items.append(it)
        write_ignored(root, items)
    return {"ok": True, "n": len(items)}


def unignore(root: Path, c: str, r: str, m: str, x: str) -> dict:
    items = [i for i in read_ignored(root) if i != {"c": c, "r": r, "m": m, "x": x}]
    write_ignored(root, items)
    return {"ok": True, "n": len(items)}


def disabled_rules(root: Path) -> list[str]:
    try:
        return [ln.strip() for ln in (root / DISABLED).read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    except OSError:
        return []


def set_rule(root: Path, rule: str, off: bool) -> dict:
    if not re.fullmatch(r"(?:CAT:)?[A-Za-z0-9_:.\-]+", rule or ""):
        return {"ok": False, "error": "that is not a rule name"}
    p = root / DISABLED
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    has = any(ln.strip() == rule for ln in lines)
    if off and not has:
        lines.append(rule)
    elif not off and has:
        lines = [ln for ln in lines if ln.strip() != rule]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"ok": True, "rules": disabled_rules(root)}


def goto(S, root: Path, cid: str, line: int, word: str, edit: bool, qs: str) -> str:
    """Where to send the browser for a finding: the reading page at the paragraph holding that line of the file."""
    import issues as IS
    import reviewunits as RU
    sep = "&" if qs else "?"
    base = f"/read/{S.quote(cid)}{qs}"
    try:
        B = RU.parse_blocks((P.chapter_file(root, cid)).read_text(encoding="utf-8"))
    except OSError:
        return base
    fm = IS.front_matter_end(B)
    at = 1
    for i, b in enumerate(B):
        last = at + b.body.count("\n")
        if line <= last or i == len(B) - 1:
            if i < fm:
                return base
            out = f"{base}{sep}b={i}" + (f"&find={S.quote(word)}" if word else "") + ("&edit=1" if edit else "")
            return out
        at = last + b.tail.count("\n")
    return base


# ------------------------------------------------------------------------------------------------ jobs ---
def start(S, root: Path, kind: str, chapter: str = "", lt: bool = False, lang: str = "") -> str:
    jid = f"{int(time.time() * 1000):x}"
    args = [SCRIPT]
    if chapter:
        args.append(chapter)
    args.append("--json")
    if kind == "terms":
        args.append("--vocab-candidates")
    if lt and kind == "check":
        args.append("--lt")
    if lang in ("en-US", "en-GB", "en-GB-oxendict"):
        args += ["--lang", lang, "--force-lang"]
    else:
        lang = ""
    st = {"state": "running", "started": time.time(), "kind": kind, "chapter": chapter, "lt": lt}
    with _LOCK:
        _JOBS[jid] = st

    def work():
        try:
            r = S.run_script(root, args, timeout=1800)
            out = r.stdout.strip()
            try:
                data = json.loads(out[out.index("{"):]) if "{" in out else None
            except ValueError:
                data = None
            if data is None:
                msg = (r.stderr.strip() or out or "the checker gave no answer").splitlines()
                st.update(state="error", error=" ".join(msg[-3:])[:600])
                return
            data.update(at=time.strftime("%Y-%m-%d %H:%M"), chapter=chapter, force=lang, warnings=r.stderr.strip()[-500:])
            p = root / (CACHE if kind == "check" else TERMS_CACHE)
            if kind != "check" or not chapter:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            elif p.exists():       # one chapter re-checked: replace just that chapter in the stored result
                try:
                    old = json.loads(p.read_text(encoding="utf-8"))
                    old["chapters"] = [c for c in old["chapters"] if c["id"] != chapter] + data["chapters"]
                    old["chapters"].sort(key=lambda c: c["id"])
                    old["at"] = data["at"]
                    data = old
                    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                except (OSError, ValueError, KeyError):
                    pass
            st.update(state="done", data=data)
        except Exception as ex:  # noqa: BLE001
            st.update(state="error", error=str(ex)[:600])

    threading.Thread(target=work, daemon=True).start()
    return jid


def status(jid: str) -> dict:
    st = _JOBS.get(jid)
    if not st:
        return {"state": "error", "error": "unknown check"}
    d = {"state": st["state"], "secs": int(time.time() - st["started"])}
    if st["state"] == "error":
        d["error"] = st.get("error", "")
    if st["state"] == "done":
        d["data"] = st["data"]
    return d


def cached(root: Path, name: str = CACHE):
    try:
        return json.loads((root / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ page ---
CSS = """
.sp{max-width:960px}
.card{background:#fff;border:1px solid #E4DFD5;border-radius:10px;padding:12px 16px;margin:0 0 14px}
.tools{display:flex;gap:18px;flex-wrap:wrap;font-size:14px}.tools span.yes{color:#1B4F26}.tools span.no{color:#7A1F12}
.bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 14px}
.tabs2{display:flex;gap:4px;margin:0 0 14px;border-bottom:1px solid #E4DFD5}.tabs2 a{padding:6px 14px;cursor:pointer;border-radius:8px 8px 0 0;font-size:14.5px;color:#4A5158;text-decoration:none}
.tabs2 a.on{background:#fff;border:1px solid #E4DFD5;border-bottom-color:#fff;margin-bottom:-1px;font-weight:600;color:#1B1F23}
.ch{margin:0 0 16px}.ch h3{font:600 16px/1.3 system-ui;margin:0 0 6px;display:flex;gap:10px;align-items:baseline}.ch h3 small{font-weight:400;color:#5B636B}
.f{display:flex;gap:12px;padding:6px 10px;border-top:1px solid #EFEBE2;align-items:flex-start}.f:first-of-type{border-top:0}
.f .w{min-width:150px;font-weight:600}.f .x{flex:1;color:#3A4046;font-size:14px;line-height:1.45}.f .x i{color:#5B636B;font-style:normal;font-size:12.5px}
.f mark{background:#FFE68A;border-radius:3px;padding:0 2px}
.f button{font-size:12.5px;padding:2px 10px;white-space:nowrap}
.tag{font-size:11px;letter-spacing:.04em;text-transform:uppercase;border-radius:4px;padding:1px 6px;background:#EFEBE2;color:#4A5158;margin-right:6px}
.tag.gr{background:#E4EEF8;color:#1F4F7A}.tag.st{background:#EDE6F6;color:#4B2F7A}
.empty{color:#5B636B;padding:14px 4px}
.bt{display:flex;flex-direction:column;gap:4px;align-items:stretch;min-width:150px}.bt a.btn,.bt button{font-size:12.5px;padding:2px 10px;white-space:nowrap;text-align:center;border:1px solid #1F5C73;border-radius:8px;color:#1F5C73;background:#fff;text-decoration:none;cursor:pointer;font-family:inherit}.bt a.btn:hover,.bt button:hover{background:#EAF2F5}
.f.ig{opacity:.55}
.vlist{columns:3;column-gap:20px;font-size:13.5px;margin:8px 0}.vlist label{display:block;break-inside:avoid;padding:1px 0}
#msg{min-height:20px;font-size:14px}
table.tm{width:100%;border-collapse:collapse;font-size:14px}table.tm td,table.tm th{padding:5px 8px;border-top:1px solid #EFEBE2;text-align:left;vertical-align:top}
table.tm th{font-size:12.5px;color:#5B636B;font-weight:600;border-top:0}
"""

JS = r"""
const TOKEN=%TOKEN%,Q=%Q%;
const $=s=>document.querySelector(s),esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let IGN=%IGN%,DIS=new Set(%DIS%),DATA=%DATA%,TERMS=%TERMS%,ACC=new Set(%ACC%),TITLES=%TITLES%,tab='findings',skipped=new Set();
function post(path,obj){const b=new URLSearchParams(Object.assign({token:TOKEN},obj));return fetch(path+Q,{method:'POST',body:b,headers:{'Content-Type':'application/x-www-form-urlencoded'}}).then(r=>r.json())}
function msg(t,bad){const m=$('#msg');m.textContent=t||'';m.style.color=bad?'#7A1F12':'#1B4F26'}
function mark(ctx,w){const i=ctx.indexOf(w);if(i<0||!w)return esc(ctx);return esc(ctx.slice(0,i))+'<mark>'+esc(w)+'</mark>'+esc(ctx.slice(i+w.length))}
function tag(f){const r=(f.rule||'').split('.').pop();return f.tool==='lt'?'<span class="tag gr">grammar</span>':'<span class="tag st">style</span>'}
const ikey=(c,f)=>({c:c,r:f.rule,m:f.match,x:f.context});
const isIgn=(c,f)=>DIS.has(f.rule)||IGN.some(i=>i.c===c&&i.r===f.rule&&i.m===f.match&&i.x===f.context);
const goUrl=(c,line,w,edit)=>'/spelling/goto?chapter='+encodeURIComponent(c)+'&line='+line+'&w='+encodeURIComponent(w||'')+(edit?'&edit=1':'')+Q.replace('?','&');
function renderFindings(){
 const el=$('#out');if(!DATA){el.innerHTML='<div class=empty>Nothing checked yet. Press <b>Check</b> above.</div>';return}
 const only=$('#fsel').value,showsp=$('#fsp').checked,showot=$('#fot').checked,showig=$('#fig').checked;let h='',total=0,hid=0;
 for(const c of DATA.chapters){if(only&&c.id!==only)continue;
  const sp=c.spelling.filter(x=>!ACC.has(x.word)&&!skipped.has(x.word));
  const ot=c.other.map(f=>({f:f,ig:isIgn(c.id,f)}));hid+=ot.filter(x=>x.ig).length;
  const vis=ot.filter(x=>showig||!x.ig);
  const n=(showsp?sp.length:0)+(showot?vis.filter(x=>!x.ig).length:0);total+=n;
  let rows='';
  if(showsp)for(const x of sp){const l=x.lines[0];rows+=`<div class=f><div class=w>${esc(x.word)}<div class=by style="font-weight:400;font-size:12.5px;color:#5B636B">${x.count}× · line${x.lines.length>1?'s':''} ${x.lines.slice(0,5).join(', ')}${x.lines.length>5?'…':''}</div></div>
   <div class=x>${mark(x.context,x.word)}</div><div class=bt><button class=alt data-acc="${esc(x.word)}" title="Correct as written: never flag it again, in any chapter">Add to word list</button><a class=btn href="${goUrl(c.id,l,x.word,0)}" target=_blank>Show in text</a><a class=btn href="${goUrl(c.id,l,x.word,1)}" target=_blank>Edit</a><button class=alt data-skip="${esc(x.word)}" title="Hide until you check again">Hide</button></div></div>`}
  if(showot)vis.forEach(({f,ig},k)=>{const tl=f.tool==='lt';rows+=`<div class="f${ig?' ig':''}"><div class=w>${tag(f)}<span style="font-weight:400;font-size:12.5px;color:#5B636B">line ${f.line}</span></div>
   <div class=x>${esc(f.message)}${f.suggestions&&f.suggestions.length?' <i>→ '+f.suggestions.map(esc).join(', ')+'</i>':''}<br><i>${mark(f.context,f.match)}</i>${ig?'<br><i>(ignored)</i>':''}</div>
   <div class=bt><a class=btn href="${goUrl(c.id,f.line,f.match,0)}" target=_blank>Show in text</a><a class=btn href="${goUrl(c.id,f.line,f.match,1)}" target=_blank>Edit</a>
   ${ig?(DIS.has(f.rule)?`<button class=alt data-ruleon="${esc(f.rule)}">Switch this rule back on</button>`:`<button class=alt data-unign="${c.id}|${k}">Stop ignoring</button>`):`<button class=alt data-ign="${esc(c.id)}" data-fi="${c.other.indexOf(f)}" title="Not a real error here: hide this one for good (kept in the volume, so everyone sees the same)">Ignore this one</button>${tl?`<button class=alt data-ruleoff="${esc(f.rule)}" title="Switch this kind of hint off for every chapter">Never flag this kind</button>`:''}`}</div></div>`});
  h+=`<div class=ch><h3><a href="/chapter/${esc(c.id)}${Q}">${esc(TITLES[c.id]||c.id)}</a><small>${c.lang} · ${n?n+' to look at':'clean'}</small>
   <span style="flex:1"></span><a href="/read/${esc(c.id)}${Q}" target=_blank style="font-size:13px">Read</a></h3>${rows?'<div class=card style="padding:4px 0">'+rows+'</div>':''}</div>`}
 el.innerHTML=(h||'<div class=empty>Nothing to show.</div>');
 const fo=DATA.force?' as '+({'en-US':'American','en-GB':'British','en-GB-oxendict':'British (-ize)'}[DATA.force]):'';
 $('#sum').textContent=DATA.at?`Last checked ${DATA.at}${fo}${DATA.lt?' (with grammar)':''} · ${total} thing${total==1?'':'s'} to look at`+(hid?` · ${hid} ignored`:''):'';
 $('#figl').style.display=hid?'':'none';
 el.querySelectorAll('[data-acc]').forEach(b=>b.onclick=()=>accept([b.dataset.acc]));
 el.querySelectorAll('[data-skip]').forEach(b=>b.onclick=()=>{skipped.add(b.dataset.skip);renderFindings()});
 const chap=id=>DATA.chapters.find(c=>c.id===id);
 el.querySelectorAll('[data-ign]').forEach(b=>b.onclick=async()=>{const f=chap(b.dataset.ign).other[+b.dataset.fi],k=ikey(b.dataset.ign,f);const r=await post('/spelling/ignore',{chapter:k.c,rule:k.r,match:k.m,context:k.x});if(r.ok){IGN.push(k);renderFindings();msg('Ignored. (It stays hidden after the next check too.)')}else msg(r.error||'failed',1)});
 el.querySelectorAll('[data-unign]').forEach(b=>b.onclick=async()=>{const [cid,k]=b.dataset.unign.split('|');const vis=chap(cid).other.map(f=>({f:f,ig:isIgn(cid,f)})).filter(x=>showig||!x.ig);const f=vis[+k].f,kk=ikey(cid,f);const r=await post('/spelling/unignore',{chapter:kk.c,rule:kk.r,match:kk.m,context:kk.x});if(r.ok){IGN=IGN.filter(i=>!(i.c===kk.c&&i.r===kk.r&&i.m===kk.m&&i.x===kk.x));renderFindings()}});
 el.querySelectorAll('[data-ruleoff]').forEach(b=>b.onclick=async()=>{const r=await post('/spelling/rule',{rule:b.dataset.ruleoff,off:'1'});if(r.ok){DIS=new Set(r.rules);renderFindings();msg('Switched off for every chapter. You can switch it back on from the “ignored” list.')}else msg(r.error||'failed',1)});
 el.querySelectorAll('[data-ruleon]').forEach(b=>b.onclick=async()=>{const r=await post('/spelling/rule',{rule:b.dataset.ruleon,off:''});if(r.ok){DIS=new Set(r.rules);renderFindings()}});
}
async function accept(ws){const r=await post('/spelling/accept',{words:ws.join('\n')});if(r.ok){ws.forEach(w=>ACC.add(w));msg(r.message||'Added.');renderFindings();renderTerms();renderVocab()}else msg(r.error||'Could not add','bad')}
function renderTerms(){
 const el=$('#terms');if(!TERMS){el.innerHTML='<div class=empty>Press <b>Scan for common terms</b>: it lists every word the spell-checker does not know, ranked by how many chapters use it (names and technical terms come first).</div>';return}
 const rows=TERMS.words.filter(w=>!ACC.has(w.word));const min=+$('#tmin').value;const cap=$('#tcap').checked;const sh=rows.filter(w=>w.chapters.length>=min&&(!cap||/^[A-ZÀ-ÞĀ-Ž]/.test(w.word)));
 el.innerHTML=`<div class=by style="margin:0 0 8px">${rows.length} unknown words in all; showing ${sh.length} used in ${min} or more chapters. Tick the ones that are correct (names, technical terms, quoted foreign words) and add them. Leave typos unticked, and correct them in the text.</div>
 <div class=bar><button class=go id=tall>Tick all shown</button><button class=alt id=tnone>Tick none</button><button class=go id=tadd>Add ticked words to the word list</button></div>
 <table class=tm><tr><th></th><th>Word</th><th>Chapters</th><th>Hits</th><th>Example</th></tr>${sh.slice(0,400).map(w=>`<tr><td><input type=checkbox class=tk value="${esc(w.word)}"></td><td><b>${esc(w.word)}</b></td><td>${w.chapters.length}</td><td>${w.hits}</td><td style="font-size:13px;color:#4A5158">${mark(w.context,w.word)}</td></tr>`).join('')}</table>${sh.length>400?'<div class=by>(first 400 shown)</div>':''}`;
 $('#tall').onclick=()=>el.querySelectorAll('.tk').forEach(c=>c.checked=true);$('#tnone').onclick=()=>el.querySelectorAll('.tk').forEach(c=>c.checked=false);
 $('#tadd').onclick=()=>{const ws=[...el.querySelectorAll('.tk:checked')].map(c=>c.value);if(!ws.length){msg('Tick some words first.',1);return}accept(ws)}}
function renderVocab(){const el=$('#vocab');const f=($('#vf').value||'').toLowerCase();const ws=[...ACC].sort((a,b)=>a.toLowerCase()<b.toLowerCase()?-1:1).filter(w=>!f||w.toLowerCase().includes(f));
 $('#vn').textContent=ACC.size+' words';el.innerHTML=ws.map(w=>`<label><input type=checkbox class=vk value="${esc(w)}"> ${esc(w)}</label>`).join('')||'<div class=empty>No words.</div>'}
function show(t){tab=t;document.querySelectorAll('.tabs2 a').forEach(a=>a.classList.toggle('on',a.dataset.t===t));for(const p of['findings','terms','vocabp'])$('#p-'+p).style.display=(p===t?'':'none')}
async function poll(id,done){const r=await fetch('/spelling/status?id='+id+'&'+Q.slice(1)).then(r=>r.json());
 if(r.state==='running'){msg('Checking… '+r.secs+' s');setTimeout(()=>poll(id,done),1200)}else if(r.state==='done'){msg('');done(r.data)}else{msg(r.error||'The check failed.',1);$('#go').disabled=false;$('#scan').disabled=false}}
async function run(){$('#go').disabled=true;msg('Starting…');const r=await post('/spelling/run',{chapter:$('#csel').value,lt:$('#lt').checked?'1':'',lang:$('#lang').value});
 if(!r.ok){msg(r.error,1);$('#go').disabled=false;return}poll(r.id,d=>{DATA=d;$('#go').disabled=false;show('findings');fillSel();renderFindings()})}
async function scan(){$('#scan').disabled=true;msg('Scanning…');const r=await post('/spelling/terms',{});if(!r.ok){msg(r.error,1);$('#scan').disabled=false;return}poll(r.id,d=>{TERMS=d;$('#scan').disabled=false;renderTerms()})}
function fillSel(){const s=$('#fsel'),cur=s.value;s.innerHTML='<option value="">all chapters</option>'+(DATA?DATA.chapters.map(c=>`<option value="${esc(c.id)}">${esc(TITLES[c.id]||c.id)}</option>`).join(''):'');s.value=cur}
document.querySelectorAll('.tabs2 a').forEach(a=>a.onclick=()=>show(a.dataset.t));
$('#go').onclick=run;$('#scan').onclick=scan;$('#fsel').onchange=$('#fsp').onchange=$('#fot').onchange=$('#fig').onchange=renderFindings;$('#tmin').onchange=$('#tcap').onchange=renderTerms;$('#vf').oninput=renderVocab;
$('#seed').onclick=async()=>{msg('Reading the bibliography…');const r=await post('/spelling/seed',{});msg(r.ok?r.message:(r.error||'failed'),!r.ok);if(r.ok){ACC=new Set(r.words);renderVocab();renderFindings();renderTerms()}};
$('#vdel').onclick=async()=>{const ws=[...document.querySelectorAll('.vk:checked')].map(c=>c.value);if(!ws.length)return;if(!await ask(ws.length+' word'+(ws.length==1?'':'s')+' will be flagged again if they appear. Remove them?','Remove'))return;
 const r=await post('/spelling/forget',{words:ws.join('\n')});if(r.ok){ws.forEach(w=>ACC.delete(w));renderVocab();msg('Removed '+r.removed+'.')}};
fillSel();renderFindings();renderTerms();renderVocab();show('findings');
"""


def page(S, v: dict, q: dict) -> bytes:
    import imports as IM
    root = Path(v["path"])
    e = S.e
    qs = "?v=" + S.quote(v["name"]) if v and not S.ROOT_OVERRIDE else ""
    t = tools(S, root)
    titles = {}
    for c in IM.chapters_of(S, root):
        titles[c["id"]] = re.sub(r"\s+", " ", re.sub(r"[*_]|\s*//\s*", " ", c.get("short_title") or c.get("title") or c["id"])).strip()
    ok = lambda b, yes, no: f"<span class={'yes' if b else 'no'}>{'✓' if b else '✗'} {yes if b else no}</span>"  # noqa: E731
    status = (ok(bool(t["vale"]), "Vale (spelling and house style) is installed", "Vale is not installed") +
              ok(t["lt"], "LanguageTool (grammar) is available", "LanguageTool not found (optional)"))
    help_ = ""
    if not t["script"]:
        help_ = "<div class=warn>This volume does not have <code>scripts/checks/check_spelling.py</code>.</div>"
    elif not t["vale"]:
        help_ = ("<div class=warn>Spelling needs <b>Vale</b>, a free program. In Terminal run <code>brew install vale</code>, then reopen this page. "
                 "Grammar and style hints (optional) use <b>LanguageTool</b>: <code>brew install languagetool</code> (it needs Java).</div>")
    elif not t["lt"]:
        help_ = "<div class=by style='margin:0 0 10px'>For grammar and writing-style hints as well, run <code>brew install languagetool</code> in Terminal (needs Java); a tick-box appears here once it is found.</div>"
    opts = "<option value=''>all chapters</option>" + "".join(f"<option value='{e(c)}'>{e(titles[c])}</option>" for c in titles)
    last, terms = cached(root), cached(root, TERMS_CACHE)
    body = (S.nav(v, "spelling") +
            ("<div class=sp><h1>Spelling and style</h1><p class=sub style='color:#5B636B;max-width:720px'>Checks the paper for unknown words, repeated words, house-style slips "
             "and, if LanguageTool is installed, grammar. <b>Nothing in the text is changed.</b> A word you mark as correct goes into the paper's word list.</p>"
             if __import__('paths').is_paper(root) else
             "<div class=sp><h1>Spelling and style</h1><p class=sub style='color:#5B636B;max-width:720px'>Checks every chapter for unknown words, repeated words, house-style slips "
             "(the volume's style rules) and, if LanguageTool is installed, grammar. <b>Nothing in the chapters is changed.</b> A word you mark as correct goes into one shared word list for the whole volume.</p>") +
            f"<div class='card tools'>{status}</div>{help_}"
            f"<div class=bar><select id=csel>{opts}</select>"
            "<select id=lang title='Which spelling to check against. Normally each chapter uses the lang: in its own header.'><option value=''>spelling: as set in each chapter</option><option value='en-US'>check all as American</option><option value='en-GB'>check all as British</option><option value='en-GB-oxendict'>check all as British (-ize)</option></select>"
            f"<label style='font-size:14px'><input type=checkbox id=lt{'' if t['lt'] else ' disabled'}> also check grammar (slower)</label>"
            f"<button class=go id=go{'' if (t['vale'] and t['script']) else ' disabled'}>Check</button><span id=sum class=by></span></div><div id=msg></div>"
            "<div class=tabs2><a data-t=findings>Findings</a><a data-t=terms>Common terms</a><a data-t=vocabp>Word list</a></div>"
            "<div id=p-findings><div class=bar style='margin-top:0'><span class=by>Show:</span><select id=fsel></select>"
            "<label style='font-size:14px'><input type=checkbox id=fsp checked> unknown words</label><label style='font-size:14px'><input type=checkbox id=fot checked> style and grammar</label><label id=figl style='font-size:14px;display:none'><input type=checkbox id=fig> show ignored</label></div><div id=out></div></div>"
            f"<div id=p-terms style='display:none'><p class=by style='max-width:720px'>Names, titles and technical terms that recur in many chapters are better added once than flagged again and again. "
            f"This scan lists every unknown word, most widely used first.</p><div class=bar><button class=go id=scan{'' if (t['vale'] and t['script']) else ' disabled'}>Scan for common terms</button>"
            "<label style='font-size:14px'>used in at least <select id=tmin><option value=1>1</option><option value=2 selected>2</option><option value=3>3</option><option value=5>5</option></select> chapter(s)</label><label style='font-size:14px'><input type=checkbox id=tcap> only Capitalized words (usually names)</label></div><div id=terms></div></div>"
            "<div id=p-vocabp style='display:none'><p class=by style='max-width:720px'>The shared word list: words every chapter may use as written. It lives in the project "
            "(<code>style/vale/styles/config/vocabularies/House/accept.txt</code>), so it is saved and synced with everything else.</p>"
            "<div class=bar><input type=text id=vf class=filter placeholder='filter…' style='min-width:200px'><span id=vn class=by></span><span style='flex:1'></span>"
            "<button class=alt id=seed title='Adds the surnames and names found in the Bibliography'>Add names from the Bibliography</button><button class=alt id=vdel>Remove ticked words</button></div><div id=vocab class=vlist></div></div></div>")
    js = (JS.replace("%TOKEN%", json.dumps(S.TOKEN)).replace("%Q%", json.dumps(qs))
          .replace("%IGN%", json.dumps(read_ignored(root), ensure_ascii=False).replace("</", "<\\/")).replace("%DIS%", json.dumps(disabled_rules(root))).replace("%DATA%", json.dumps(last, ensure_ascii=False).replace("</", "<\\/"))
          .replace("%TERMS%", json.dumps(terms, ensure_ascii=False).replace("</", "<\\/"))
          .replace("%ACC%", json.dumps(read_vocab(root), ensure_ascii=False).replace("</", "<\\/"))
          .replace("%TITLES%", json.dumps(titles, ensure_ascii=False).replace("</", "<\\/")))
    return S.page("Spelling and style", f"<style>{CSS}</style>{body}<script src='/static/ui.js'></script><script>{js}</script>")


def seed(S, root: Path) -> dict:
    r = S.run_script(root, [SCRIPT, "--seed-from-bib"])
    return {"ok": r.returncode == 0, "message": (r.stdout.strip().splitlines() or [""])[-1], "error": (r.stderr.strip() or r.stdout.strip())[-300:],
            "words": read_vocab(root)}
