"""libraries.py --- reference libraries: other .bib files (a Zotero export, a colleague's, an old project's) that a
citation can be taken from. Inserting a citation searches the project's own bibliography first and then these; picking
an entry from a library copies it into the project's .bib, so the project stays complete on its own.

Two lists, both on this computer only (the paths are this computer's), in ~/.config/suntagma/libraries.json:
  every project   e.g. your Zotero library export
  this project    extra files for one paper or volume
The MASTERBIB of a project's local.mk (the command-line setting) counts as one of this project's.

Routes (server.py):  GET /libraries   GET /bib/lib-find?keys=   POST /libraries/add   POST /libraries/remove   POST /bib/adopt
                     POST /bib/adopt-many (keys=a,b,c: copy the cited entries a library has; the GUI's link-citations)
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import appfolder as AF  # noqa: E402
import who as WHO  # noqa: E402

FILE = AF.folder() / "libraries.json"
_ENTRY = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", re.S)
_PARSED: dict[str, tuple[float, list[dict]]] = {}


def _load() -> dict:
    try:
        d = json.loads(WHO.own(FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"all": list(d.get("all") or []), "projects": dict(d.get("projects") or {})}


def _save(d: dict) -> None:
    WHO.own(FILE).parent.mkdir(parents=True, exist_ok=True)
    WHO.own(FILE).write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")


def _key(root: Path) -> str:
    return str(Path(root).expanduser().resolve())


def _masterbib(root: Path) -> str:
    try:
        t = (Path(root) / "local.mk").read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r"(?m)^\s*MASTERBIB\s*[:?]?=\s*(.+?)\s*$", t)
    return str(Path(m.group(1)).expanduser()) if m else ""


def listing(root: Path | None) -> dict:
    """{all: [...], project: [...], masterbib: path or ""} with whether each file is there."""
    d = _load()
    row = lambda p: {"path": p, "name": Path(p).name, "exists": Path(p).expanduser().is_file()}  # noqa: E731
    proj = d["projects"].get(_key(root), []) if root else []
    mb = _masterbib(root) if root else ""
    if mb and WHO.user():                                       # the project names a file: on the web, only one of the person's own
        import webspace as WS
        mb = mb if WS.inside(mb, WHO.user()) else ""
    return {"all": [row(p) for p in d["all"]], "project": [row(p) for p in proj], "masterbib": row(mb) if mb else None}


def paths(root: Path) -> list[Path]:
    """The library files for this project that exist, this project's first, without the project's own .bib."""
    import paths as P
    own = P.bib_file(root).resolve() if root else None
    d = listing(root)
    seen, out = set(), []
    for r in d["project"] + ([d["masterbib"]] if d["masterbib"] else []) + d["all"]:
        p = Path(r["path"]).expanduser()
        try:
            rp = p.resolve()
        except OSError:
            continue
        if p.is_file() and rp != own and rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


def add(root: Path | None, path: str, scope: str) -> dict:
    p = Path(path.strip()).expanduser()
    if not p.is_file() or p.suffix.lower() != ".bib":
        return {"ok": False, "error": "choose a .bib file"}
    d = _load()
    s = str(p.resolve())
    if scope == "project" and root:
        lst = d["projects"].setdefault(_key(root), [])
    else:
        lst = d["all"]
    if s not in lst:
        lst.append(s)
    _save(d)
    return {"ok": True, "libraries": listing(root)}


def remove(root: Path | None, path: str, scope: str) -> dict:
    d = _load()
    lst = d["projects"].get(_key(root), []) if scope == "project" and root else d["all"]
    if path in lst:
        lst.remove(path)
    _save(d)
    return {"ok": True, "libraries": listing(root)}


def _entries(p: Path) -> list[dict]:
    """[{key, author, year, title, start, end}] of one .bib file, kept until the file changes."""
    import richapi as RA
    try:
        mt = p.stat().st_mtime
    except OSError:
        return []
    hit = _PARSED.get(str(p))
    if hit and hit[0] == mt:
        return hit[1]
    text = p.read_text(encoding="utf-8", errors="replace")
    ms = list(_ENTRY.finditer(text))
    out = []
    for k, m in enumerate(ms):
        if m.group(1).lower() in ("comment", "string", "preamble"):
            continue
        end = ms[k + 1].start() if k + 1 < len(ms) else len(text)
        body = text[m.end():end]
        who = RA._field(body, "author") or RA._field(body, "editor") or RA._field(body, "translator")
        year = RA._field(body, "year") or RA._field(body, "date")[:4]
        out.append({"key": m.group(2), "author": RA._clean(who), "year": year, "title": RA._clean(RA._field(body, "title")),
                    "start": m.start(), "end": end})
    _PARSED[str(p)] = (mt, out)
    return out


def search(root: Path, q: str, have: set[str], limit: int = 8) -> list[dict]:
    """Entries of the libraries that match every word of q and are not in the project yet."""
    import richapi as RA
    words = q.strip().lower().split()
    if not words:
        return []
    out = []
    for p in paths(root):
        for e in _entries(p):
            if e["key"] in have:
                continue
            hay = " ".join([e["key"], e["author"] or "", e["title"] or "", str(e["year"] or "")]).lower()
            if all(w in hay for w in words):
                out.append({"key": e["key"], "label": RA.short_label(e), "title": (e["title"] or "")[:90], "lib": p.name, "libpath": str(p)})
                have = have | {e["key"]}
                if len(out) >= limit:
                    return out
    return out


def adopt(root: Path, key: str, libpath: str) -> dict:
    """Copies the entry `key` from a library into the project's .bib (when it is not there yet)."""
    import paths as P
    import undo as UN
    lib = Path(libpath).expanduser()
    if lib not in paths(root):
        return {"ok": False, "error": "that file is not one of this project's libraries"}
    e = next((x for x in _entries(lib) if x["key"] == key), None)
    if not e:
        return {"ok": False, "error": f"{key} is no longer in {lib.name}"}
    bib = P.bib_file(root)
    cur = bib.read_text(encoding="utf-8") if bib.exists() else ""
    if re.search(r"@\w+\s*\{\s*" + re.escape(key) + r"\s*,", cur):
        return {"ok": True, "added": False}
    raw = lib.read_text(encoding="utf-8", errors="replace")[e["start"]:e["end"]].strip()
    new = cur.rstrip("\n") + ("\n\n" if cur.strip() else "") + raw + "\n"
    bib.parent.mkdir(parents=True, exist_ok=True)
    UN.write(Path(root), bib, new.encode("utf-8"), f"added {key} from {lib.name}")
    return {"ok": True, "added": True}


def find_keys(root: Path, keys: list[str]) -> dict:
    """Which of `keys` the project's .bib lacks, and which library has each (the first library that does).
    {bib: "paper-library.bib", have: [...], found: {key: {lib, libpath, label, title}}, missing: [...]}"""
    import paths as P
    import richapi as RA
    keys = [k for k in dict.fromkeys(k.strip() for k in keys) if k]
    have = {e["key"] for e in RA._bib_entries(root)}
    found, missing = {}, []
    want = [k for k in keys if k not in have]
    libs = paths(root) if want else []
    by = [(p, {e["key"]: e for e in _entries(p)}) for p in libs]
    for k in want:
        hit = next(((p, es[k]) for p, es in by if k in es), None)
        if hit:
            p, e = hit
            found[k] = {"lib": p.name, "libpath": str(p), "label": RA.short_label(e), "title": (e["title"] or "")[:90]}
        else:
            missing.append(k)
    return {"ok": True, "bib": Path(P.bib_rel(root)).name, "have": [k for k in keys if k in have], "found": found,
            "missing": missing, "libraries": len(libs) if want else len(paths(root))}


def adopt_many(root: Path, keys: list[str]) -> dict:
    """Copies every key of `keys` that a library has and the project lacks into the project's .bib, in one write
    (one step in History). The GUI form of `make link-citations` for citations already written as [@key]."""
    import paths as P
    import undo as UN
    f = find_keys(root, keys)
    if not f["found"]:
        return {"ok": True, "added": [], "missing": f["missing"], "bib": f["bib"]}
    bib = P.bib_file(root)
    cur = bib.read_text(encoding="utf-8") if bib.exists() else ""
    texts: dict[str, str] = {}
    added = []
    for k, hit in f["found"].items():
        if re.search(r"@\w+\s*\{\s*" + re.escape(k) + r"\s*,", cur):
            continue
        lib = Path(hit["libpath"])
        if str(lib) not in texts:
            texts[str(lib)] = lib.read_text(encoding="utf-8", errors="replace")
        e = next((x for x in _entries(lib) if x["key"] == k), None)
        if not e:
            continue
        cur = cur.rstrip("\n") + ("\n\n" if cur.strip() else "") + texts[str(lib)][e["start"]:e["end"]].strip() + "\n"
        added.append(k)
    if added:
        bib.parent.mkdir(parents=True, exist_ok=True)
        libs = sorted({f["found"][k]["lib"] for k in added})
        UN.write(Path(root), bib, cur.encode("utf-8"), f"added {len(added)} cited entr{'y' if len(added) == 1 else 'ies'} from {', '.join(libs)}")
    return {"ok": True, "added": added, "missing": f["missing"], "bib": f["bib"]}


# ------------------------------------------------------------------ Settings
def settings_html(S, root: Path | None, scope: str = "all") -> str:
    """The lists of libraries: "all", for every project (App settings), or "project", this one's own (Project settings)."""
    tok = json.dumps(S.TOKEN)
    intro = ("<p class=by style='max-width:760px'>.bib files searched only when you insert a citation in this project. Those for every project are in the "
             "<a href='/app-settings#libs'>app settings</a>.</p>") if scope == "project" else None
    return ("<h2>Reference libraries</h2>" + (intro or "<p class=by style='max-width:760px'>Other .bib files a citation can come from: your Zotero export, a "
            "colleague’s, an older project’s. When you insert a citation, the project’s own bibliography is searched first, then these; "
            "an entry you pick from a library is copied into the project’s .bib, so the project stays complete by itself. "
            "The list is kept on this computer only.</p>")
            +
            "<div id=libs style='max-width:760px'>…</div>"
            "<style>#libs .lr{display:flex;gap:8px;align-items:center;padding:4px 0;border-bottom:1px solid #EEEAE1}#libs .lr code{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
            "#libs h3{font-size:14px;margin:14px 0 4px}#libs .miss{color:#A33;font-size:12px}#libs button{font-size:12.5px;padding:2px 10px}</style>"
            "<script>(function(){const T=" + tok + ",B=document.getElementById('libs');"
            "async function post(u,d){return (await fetch(u+location.search,{method:'POST',body:new URLSearchParams(Object.assign({token:T},d))})).json()}"
            "function sec(rows,scope,extra){"
            "(rows||[]).forEach(r=>{const d=document.createElement('div');d.className='lr';const c=document.createElement('code');c.textContent=r.path;c.title=r.path;d.append(c);"
            "if(!r.exists){const m=document.createElement('span');m.className='miss';m.textContent='not found';d.append(m)}"
            "if(scope){const x=document.createElement('button');x.type='button';x.className='alt';x.textContent='Remove';x.onclick=async()=>{const j=await post('/libraries/remove',{path:r.path,scope});if(j.ok)draw(j.libraries)};d.append(x)}B.append(d)});"
            "if(extra)B.append(extra);if(scope){const w=document.createElement('div');w.className='lr';w.style.border='0';const i=document.createElement('input');i.type='text';i.placeholder='the path of a .bib file';i.style.flex='1';"
            "const c=document.createElement('button');c.type='button';c.className='alt';c.textContent='Choose…';c.onclick=async()=>{const p=window.pickFile?await pickFile('Choose a .bib file',['bib'],T):'';if(p)i.value=p};"
            "const a=document.createElement('button');a.type='button';a.textContent='Add';const m=document.createElement('span');m.className='miss';"
            "a.onclick=async()=>{if(!i.value.trim())return;const j=await post('/libraries/add',{path:i.value,scope});if(j.ok)draw(j.libraries);else m.textContent=j.error};w.append(i,c,a,m);B.append(w)}}"
            "function draw(L){B.innerHTML='';"
            + ("sec(L.all,'all')}" if scope == "all" else
               "sec(L.project,'project',L.masterbib?Object.assign(document.createElement('p'),{className:'by',textContent:'Also: '+L.masterbib.path+' (MASTERBIB in this project’s local.mk)'}):null)}") +
            "fetch('/libraries'+location.search).then(r=>r.json()).then(draw)})()</script>")


def route_list(S, v: dict | None) -> dict:
    return listing(Path(v["path"]) if v else None)


def route(S, v: dict | None, path: str, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    root = Path(v["path"]) if v else None
    if path == "/libraries/add":
        return add(root, g("path"), g("scope"))
    if path == "/libraries/remove":
        return remove(root, g("path"), g("scope"))
    if path == "/bib/adopt" and root:
        return adopt(root, g("key"), g("lib"))
    if path == "/bib/adopt-many" and root:
        return adopt_many(root, [k for k in re.split(r"[\s,;]+", g("keys")) if k])
    return {"ok": False, "error": "unknown"}
