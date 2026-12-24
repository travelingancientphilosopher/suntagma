"""toced.py --- the volume's contents: its parts, the order of its chapters, and their titles and short titles.

    /toc            the page (Volume ▸ Contents…, and a link on the Overview)
    /toc/data       the contents as JSON: groups of chapters (a part, or chapters outside any part), plus chapter files
                    the contents do not list
    /toc/save       writes the `contents:` block of chapters/_toc.yaml and any changed chapter titles (front matter `title:`)

Only the `contents:` block is rewritten; the `volume:` block, the comments above it and everything else in the file stay
as they were, and so does a comment at the end of a chapter's line. Every write goes through the undo journal.
The block is read in the forms the volume's own files use:

    contents:
      - 00-introduction
      - part: "I. Antiquity"
        chapters:
          - {id: 01-x, short-title: "Aristotle"}
          - 02-y
      - 99-afterword
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import paths as P

ITEM = re.compile(r"""^(?P<ind>\s*)-\s+(?P<body>.*?)\s*(?P<cm>\s#.*)?$""")
FLOW = re.compile(r"""^\{(.*)\}$""")
PART = re.compile(r"""^part:\s*(?P<v>"(?:[^"\\]|\\.)*"|'[^']*'|[^#]*?)\s*$""")


def _unq(v: str) -> str:
    v = v.strip()
    if v.startswith('"'):
        try:
            return json.loads(v)
        except ValueError:
            return v.strip('"')
    if v.startswith("'") and v.endswith("'"):
        return v[1:-1].replace("''", "'")
    return v


def _flow(s: str) -> dict | None:
    """{id: x, short-title: "…"} -> dict (quoted values may hold commas)."""
    m = FLOW.match(s.strip())
    if not m:
        return None
    out, rest = {}, m.group(1)
    for km in re.finditer(r"""\s*([\w-]+)\s*:\s*("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^,]*)\s*(?:,|$)""", rest):
        out[km.group(1)] = _unq(km.group(2))
    return out


def _block(lines: list[str]) -> tuple[int, int] | None:
    """(first line after `contents:`, end) of the contents block."""
    for i, ln in enumerate(lines):
        if re.match(r"^contents:\s*(#.*)?$", ln):
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or lines[j].startswith((" ", "\t")) or lines[j].lstrip().startswith("#")):
                j += 1
            while j > i + 1 and not lines[j - 1].strip():
                j -= 1
            return i + 1, j
    return None


def _fm_title(root: Path, cid: str) -> str:
    p = P.chapter_file(root, cid)
    if not p.exists():
        return ""
    t = p.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n(?:---|\.\.\.)\s*\n", t, re.S)
    if not m:
        return ""
    tm = re.search(r"^title:\s*(.*)$", m.group(1), re.M)
    return _unq(tm.group(1)) if tm else ""


def read(root: Path) -> dict:
    root = Path(root)
    tp = P.toc_file(root)
    if not tp.exists():
        return {"ok": False, "error": "this project has no chapters/_toc.yaml"}
    lines = tp.read_text(encoding="utf-8").split("\n")
    b = _block(lines)
    groups: list[dict] = []
    comments: dict[str, str] = {}
    if b:
        cur = None
        for ln in lines[b[0]:b[1]]:
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            if re.match(r"^\s+chapters:\s*(#.*)?$", ln):
                continue
            m = ITEM.match(ln)
            if not m:
                return {"ok": False, "error": f"this line of chapters/_toc.yaml is in a form the contents editor does not read: “{ln.strip()}”. Edit the file by hand."}
            ind, body, cm = len(m.group("ind")), m.group("body"), (m.group("cm") or "").strip()
            pm = PART.match(body)
            if pm:
                cur = {"part": _unq(pm.group("v")), "chapters": []}
                groups.append(cur)
                continue
            f = _flow(body)
            ch = {"id": f.get("id", ""), "short": f.get("short-title", "")} if f else {"id": _unq(body), "short": ""}
            if f and set(f) - {"id", "short-title"}:
                ch["extra"] = {k: v for k, v in f.items() if k not in ("id", "short-title")}
            if not ch["id"]:
                return {"ok": False, "error": f"a chapter line without an id in chapters/_toc.yaml: “{ln.strip()}”"}
            if cm:
                comments[ch["id"]] = cm
            if ind <= 2 or cur is None:
                if not groups or groups[-1]["part"] is not None:
                    groups.append({"part": None, "chapters": []})
                groups[-1]["chapters"].append(ch)
                cur = None if ind <= 2 else cur
            else:
                cur["chapters"].append(ch)
    listed = {c["id"] for g in groups for c in g["chapters"]}
    for g in groups:
        for c in g["chapters"]:
            c["title"] = _fm_title(root, c["id"])
            c["missing"] = not P.chapter_file(root, c["id"]).exists()
    unlisted = [{"id": p.stem, "short": "", "title": _fm_title(root, p.stem), "missing": False}
                for p in sorted(P.chapters_dir(root).glob("*.md")) if p.stem not in listed and not p.stem.startswith("_") and not p.stem.endswith(("_merged", "_reviewed"))]
    import hashlib
    return {"ok": True, "groups": groups, "unlisted": unlisted, "comments": comments,
            "sig": hashlib.md5("\n".join(lines).encode("utf-8")).hexdigest()}


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def _chapter_line(c: dict, ind: int, comment: str) -> str:
    extra = c.get("extra") or {}
    if c.get("short") or extra:
        bits = [f"id: {c['id']}"] + ([f"short-title: {_q(c['short'])}"] if c.get("short") else []) + [f"{k}: {_q(str(v))}" for k, v in extra.items()]
        s = " " * ind + "- {" + ", ".join(bits) + "}"
    else:
        s = " " * ind + "- " + c["id"]
    return s + ("      " + comment if comment else "")


def render(groups: list[dict], comments: dict[str, str]) -> list[str]:
    out = []
    for g in groups:
        if g.get("part") is None:
            out += [_chapter_line(c, 2, comments.get(c["id"], "")) for c in g["chapters"]]
        else:
            out.append(f"  - part: {_q(g['part'])}")
            out.append("    chapters:")
            out += [_chapter_line(c, 6, comments.get(c["id"], "")) for c in g["chapters"]]
    return out


def save(root: Path, data: dict) -> dict:
    root = Path(root)
    cur = read(root)
    if not cur["ok"]:
        return cur
    if data.get("sig") != cur["sig"]:
        return {"ok": False, "error": "the contents changed since this page was drawn; reload it first"}
    groups = []
    seen = set()
    old = {c["id"]: c for g in cur["groups"] for c in g["chapters"]}
    for g in data.get("groups") or []:
        part = g.get("part")
        if part is not None:
            part = re.sub(r"\s+", " ", str(part)).strip()
            if not part:
                return {"ok": False, "error": "a part needs a title"}
        chs = []
        for c in g.get("chapters") or []:
            cid = str(c.get("id") or "")
            if not re.match(r"^[\w.-]+$", cid):
                return {"ok": False, "error": f"“{cid}” is not a chapter id"}
            if cid in seen:
                return {"ok": False, "error": f"{cid} is listed twice"}
            seen.add(cid)
            chs.append({"id": cid, "short": re.sub(r"\s+", " ", str(c.get("short") or "")).strip(), "extra": (old.get(cid) or {}).get("extra")})
        if part is None and not chs:
            continue
        if part is None and groups and groups[-1]["part"] is None:
            groups[-1]["chapters"] += chs
        else:
            groups.append({"part": part, "chapters": chs})
    tp = P.toc_file(root)
    lines = tp.read_text(encoding="utf-8").split("\n")
    b = _block(lines)
    new_block = render(groups, cur["comments"])
    if b:
        lines = lines[:b[0]] + new_block + lines[b[1]:]
    else:
        lines = lines + ["", "contents:"] + new_block
    text = "\n".join(lines)
    import undo as UN
    out = {"ok": True, "titles": 0}
    if text != tp.read_text(encoding="utf-8"):
        out["undo"] = UN.write(root, tp, text.encode("utf-8"), "edited the volume’s contents", "")
    # chapter titles live in each chapter's front matter
    titles = {str(k): str(v) for k, v in (data.get("titles") or {}).items()}
    if titles:
        import volmeta as VM
        for cid, t in titles.items():
            t = re.sub(r"\s+", " ", t).strip()
            if not t or cid not in seen or t == _fm_title(root, cid):
                continue
            d = VM.read_chapter(root, cid)
            if not d.get("ok"):
                continue
            r = VM.save_chapter(root, cid, {"sig": d["sig"], "fields": {"title": t}})
            if not r.get("ok"):
                return {"ok": False, "error": f"{cid}: {r.get('error')}"}
            out["titles"] += 1
    try:
        import reader as RD
        RD._CACHE.clear()
    except Exception:                                      # noqa: BLE001
        pass
    return out


def page(S, v: dict) -> tuple[int, bytes]:
    q = "?v=" + S.e(v["name"])
    body = (S.nav(v, "chapters") + CSS + "<h1>Contents</h1><p class=sub>The volume’s parts and the order of its chapters, with the titles they carry. "
            "Drag a chapter (or a part) to move it; chapters outside a part are not numbered. Saved into <span class=mono>chapters/_toc.yaml</span> "
            "and each chapter’s front matter, with Undo.</p><div id=toc><p>Loading…</p></div>"
            "<div class=tcfoot><button type=button class=alt id=addpart>＋ Add a part</button><button type=button class=alt id=addloose title='A place for chapters outside any part, such as an introduction or afterword'>＋ Add chapters outside a part</button>"
            "<span class=sp></span><span id=tcmsg></span><button type=button class=alt id=tcrev>Revert</button><button type=button id=tcsave>Save</button></div>"
            f"<script src=/static/ui.js></script><script>const V={json.dumps(v['name'])},TOKEN={json.dumps(S.TOKEN)};</script><script>{JS}</script>")
    return 200, S.page("Contents", body)


CSS = """<style>main{max-width:860px}.mono{font-family:ui-monospace,Menlo,monospace;font-size:12.5px}
#toc .grp{background:#fff;border:1px solid #E3DED3;border-radius:12px;margin:0 0 12px;padding:6px 8px 8px}#toc .grp.loose{background:transparent;border-style:dashed}
#toc .gh{display:flex;align-items:center;gap:8px;padding:4px 4px 6px}#toc .gh .h{cursor:grab;color:#A59E90;user-select:none}#toc .gh input{flex:1;font:600 16px 'Source Serif 4',Charter,Georgia,serif;border:1px solid transparent;border-radius:7px;padding:4px 8px;background:none}
#toc .gh input:hover,#toc .gh input:focus{border-color:#DDD6C6;background:#fff;outline:none}#toc .gh .lb{font:600 11.5px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#7A8088;padding:4px 8px}
#toc .gh button,#toc .ch button{border:0;background:none;color:#8A9096;cursor:pointer;border-radius:6px;padding:2px 7px;font-size:15px}#toc .gh button:hover,#toc .ch button:hover{background:#F1EEE6;color:#A33B0E}
#toc .ch{display:grid;grid-template-columns:18px 28px minmax(0,1.6fr) minmax(0,1fr) 28px;align-items:center;gap:6px;padding:3px 4px;border-radius:8px}#toc .ch:hover{background:#FAF8F3}
#toc .ch .h{cursor:grab;color:#B5AFA2;user-select:none;text-align:center}#toc .ch .n{color:#7A8088;font-size:12.5px;text-align:right}
#toc .ch input{font:14px system-ui;border:1px solid transparent;border-radius:6px;padding:4px 7px;background:none;min-width:0}#toc .ch input:hover,#toc .ch input:focus{border-color:#DDD6C6;background:#fff;outline:none}
#toc .ch input.ti{font:15px 'Source Serif 4',Charter,Georgia,serif}#toc .ch input.sh{color:#4A5158}#toc .ch .id{grid-column:3/5;font:11.5px ui-monospace,Menlo,monospace;color:#9AA0A6;padding:0 8px;margin-top:-3px}
#toc .ch.miss .id::after{content:' · no file yet';color:#A33B0E}#toc .drag{opacity:.35}#toc .over{box-shadow:0 -2px 0 #1F5C73}#toc .grp.overg{outline:2px dashed #9CC0CD}
#toc .empty{color:#8A9096;font-size:13px;padding:6px 10px}#toc .cols{display:grid;grid-template-columns:18px 28px minmax(0,1.6fr) minmax(0,1fr) 28px;gap:6px;font:600 11px system-ui;letter-spacing:.04em;text-transform:uppercase;color:#9AA0A6;padding:0 4px 4px}
.tcfoot{position:sticky;bottom:0;display:flex;gap:8px;align-items:center;padding:12px 0;background:linear-gradient(transparent,var(--bg,#FBFAF7) 30%)}.tcfoot .sp{flex:1}.tcfoot button{font:14px system-ui;border-radius:8px;padding:6px 14px;cursor:pointer}
.tcfoot button.alt{background:#fff;color:#1F5C73;border:1px solid #CFC8B8}#tcsave{background:#1F5C73;color:#fff;border:0;font-weight:600}#tcsave:disabled{opacity:.45;cursor:default}#tcmsg{font-size:13px;color:#5E656C}#tcmsg.err{color:#A33B0E}
</style>"""

JS = r"""
const $=s=>document.querySelector(s),A=u=>u+(u.includes('?')?'&':'?')+'v='+encodeURIComponent(V);
let D=null,G=[],UN=[],DIRTY=false;
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function load(){D=await (await fetch(A('/toc/data'))).json();if(!D.ok){$('#toc').innerHTML='<p class=err>'+esc(D.error)+'</p>';$('.tcfoot').style.display='none';return}
 G=D.groups.map(g=>({part:g.part,chapters:g.chapters.map(c=>Object.assign({},c,{t0:c.title}))}));UN=D.unlisted.map(c=>Object.assign({},c,{t0:c.title}));DIRTY=false;draw()}
function mark(){DIRTY=true;$('#tcsave').disabled=false;$('#tcmsg').textContent='Not saved yet';$('#tcmsg').className=''}
let drag=null;
function row(c,n,where){const r=document.createElement('div');r.className='ch'+(c.missing?' miss':'');r.draggable=true;
 r.innerHTML='<span class=h title="Drag to move">⋮⋮</span><span class=n></span><input class=ti aria-label=Title placeholder="Title"><input class=sh aria-label="Short title" placeholder="Short title"><button type=button title="Take out of the contents (the file stays)" aria-label="Take out">×</button><span class=id></span>';
 r.querySelector('.n').textContent=n||'';const ti=r.querySelector('.ti'),sh=r.querySelector('.sh');ti.value=c.title||'';sh.value=c.short||'';r.querySelector('.id').textContent=c.id;
 ti.oninput=()=>{c.title=ti.value;mark()};sh.oninput=()=>{c.short=sh.value;mark()};
 r.querySelector('button').onclick=()=>{where.splice(where.indexOf(c),1);if(where!==UN)UN.push(c);else return;mark();draw()};
 if(where===UN){r.querySelector('button').style.visibility='hidden'}
 r.ondragstart=e=>{drag={c,from:where};r.classList.add('drag');e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',c.id)};r.ondragend=()=>{r.classList.remove('drag');drag=null;document.querySelectorAll('.over,.overg').forEach(x=>x.classList.remove('over','overg'))};
 r.ondragover=e=>{if(!drag||!drag.c)return;e.preventDefault();e.stopPropagation();r.classList.add('over')};r.ondragleave=()=>r.classList.remove('over');
 r.ondrop=e=>{e.preventDefault();e.stopPropagation();if(!drag||!drag.c||drag.c===c)return;drag.from.splice(drag.from.indexOf(drag.c),1);where.splice(where.indexOf(c),0,drag.c);mark();draw()};
 return r}
function group(g,gi,num){const w=document.createElement('div');w.className='grp'+(g.part===null?' loose':'');
 const h=document.createElement('div');h.className='gh';
 if(g.part===null){h.innerHTML='<span class=h title="Drag to move">⋮⋮</span><span class=lb>Outside any part (not numbered)</span><span style="flex:1"></span><button type=button title="Remove this place (its chapters go out of the contents)" aria-label=Remove>×</button>'}
 else{h.innerHTML='<span class=h title="Drag to move the part">⋮⋮</span><input aria-label="Part title" placeholder="Part title"><button type=button title="Remove the part (its chapters go out of the contents)" aria-label="Remove part">×</button>';const i=h.querySelector('input');i.value=g.part;i.oninput=()=>{g.part=i.value;mark()}}
 h.querySelector('button').onclick=async()=>{if(g.chapters.length&&!await ask('Remove '+(g.part?'“'+g.part+'”':'this place')+'? Its '+g.chapters.length+' chapter(s) go to “Not in the contents”.','Remove'))return;UN.push(...g.chapters);G.splice(gi,1);mark();draw()};
 const hd=h.querySelector('.h');h.draggable=true;h.ondragstart=e=>{drag={g};w.classList.add('drag');e.dataTransfer.setData('text/plain','part')};h.ondragend=()=>{w.classList.remove('drag');drag=null;document.querySelectorAll('.over,.overg').forEach(x=>x.classList.remove('over','overg'))};
 w.append(h);
 if(!g.chapters.length)w.append(Object.assign(document.createElement('div'),{className:'empty',textContent:'Drag chapters here'}));
 g.chapters.forEach(c=>{w.append(row(c,g.part===null?'':(++num.n),g.chapters))});
 w.ondragover=e=>{if(!drag)return;e.preventDefault();w.classList.add('overg')};w.ondragleave=e=>{if(!w.contains(e.relatedTarget))w.classList.remove('overg')};
 w.ondrop=e=>{e.preventDefault();if(!drag)return;if(drag.c){drag.from.splice(drag.from.indexOf(drag.c),1);g.chapters.push(drag.c)}else if(drag.g&&drag.g!==g){const k=G.indexOf(drag.g);G.splice(k,1);G.splice(G.indexOf(g),0,drag.g)}else return;mark();draw()};
 return w}
function draw(){const t=$('#toc');t.innerHTML='';const cols=document.createElement('div');cols.className='cols';cols.innerHTML='<span></span><span></span><span>Title</span><span>Short title</span><span></span>';t.append(cols);
 const num={n:0};G.forEach((g,i)=>t.append(group(g,i,num)));
 const u=document.createElement('div');u.className='grp loose';u.innerHTML='<div class=gh><span class=lb>Not in the contents</span></div>';
 if(!UN.length)u.append(Object.assign(document.createElement('div'),{className:'empty',textContent:'Every chapter file is in the contents.'}));
 UN.forEach(c=>u.append(row(c,'',UN)));u.ondragover=e=>{if(drag&&drag.c){e.preventDefault();u.classList.add('overg')}};u.ondragleave=e=>{if(!u.contains(e.relatedTarget))u.classList.remove('overg')};
 u.ondrop=e=>{e.preventDefault();if(!drag||!drag.c||drag.from===UN)return;drag.from.splice(drag.from.indexOf(drag.c),1);UN.push(drag.c);mark();draw()};t.append(u);
 $('#tcsave').disabled=!DIRTY}
$('#addpart').onclick=()=>{const k=G.length&&G[G.length-1].part===null&&G.length>1?G.length-1:G.length;G.splice(k,0,{part:'New part',chapters:[]});mark();draw();const ins=[...document.querySelectorAll('#toc .gh input')];const i=ins[Math.min(k,ins.length-1)];if(i){i.focus();i.select()}};
$('#addloose').onclick=()=>{G.push({part:null,chapters:[]});mark();draw()};
$('#tcrev').onclick=async()=>{if(!DIRTY||await ask('Forget the changes made here?','Forget them'))load()};
$('#tcsave').onclick=async()=>{const titles={};G.forEach(g=>g.chapters.forEach(c=>{if((c.title||'')!==(c.t0||''))titles[c.id]=c.title}));
 const b=new URLSearchParams({token:TOKEN,data:JSON.stringify({sig:D.sig,groups:G.map(g=>({part:g.part,chapters:g.chapters.map(c=>({id:c.id,short:c.short||''}))})),titles})});
 $('#tcmsg').textContent='Saving…';const j=await (await fetch(A('/toc/save'),{method:'POST',body:b})).json();
 if(!j.ok){$('#tcmsg').textContent=j.error||'Not saved';$('#tcmsg').className='err';return}
 await load();$('#tcmsg').textContent='Saved'+(j.titles?' ('+j.titles+' title'+(j.titles>1?'s':'')+' changed in the chapter files)':'')+'. Undo is in Edit ▸ History.';
 try{parent.refreshShell&&parent.refreshShell()}catch(e){}};
addEventListener('beforeunload',e=>{if(DIRTY){e.preventDefault();e.returnValue=''}});
load();
"""
