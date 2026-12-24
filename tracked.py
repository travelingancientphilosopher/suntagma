"""tracked.py --- a Word file with the changes since an earlier version as tracked changes (the Send out page).

Two Word files are made the same way, the earlier text and the text now (engine/scripts/export/tracked_pair.py), and
compared as Word files: that way changes in notes, tables, lists and headings are tracked too, which comparing the
Markdown never managed. The comparison is Docxodus, running in the page (engine/docxodus/compare.js); the page posts the
result to /send/tracked, where it is tidied, checked and saved as build/docx/<id>-tracked.docx.

choices(root, id, to)       the versions to compare with, and which one to start with
prepare(root, id, vid, …)   the command that makes the two files
finish(root, id, bytes)     saves the compared file; says whether accepting and rejecting everything gives the two texts
pair(root, id, stem)        the two files under readable names, for Word's own Review > Compare
"""
from __future__ import annotations

import hashlib
import io
import re
import shutil
import time
import zipfile
from pathlib import Path

import paths as P

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
FRAMEWORK = Path(__file__).resolve().parent / "engine" / "docxodus"


# ---- which version -------------------------------------------------------------------------------------------------

def _day(t: float) -> str:
    return time.strftime("%d %b %Y, %H:%M", time.localtime(t)).lstrip("0")


def _saved_is_now(root: Path, cid: str) -> bool:
    import volume as V
    try:
        return (root / ".git").exists() and V.git(["diff", "--quiet", "HEAD", "--", P.chapter_rel(root, cid)], root).returncode == 0
    except OSError:
        return False


def _words(p: Path) -> str:
    """A chapter's file without its stage, which "Mark as sent" itself changes."""
    try:
        return re.sub(r"(?m)^status:.*\n", "", p.read_text(encoding="utf-8"), count=1)
    except OSError:
        return ""


def choices(root: Path, cid: str, to: str, rounds: list[dict]) -> dict:
    """{"versions": [{id, group, label}], "since": id}. First choice: what went out last to these people, as marked on
    this page; without a mark, the text as it came back last; then the newest file made to send; then the newest save."""
    import versions as VR
    now = hashlib.sha1(P.chapter_file(root, cid).read_bytes()).hexdigest()[:8]
    words = _words(P.chapter_file(root, cid))
    out, seen, sent = [], set(), []
    same = _saved_is_now(root, cid)
    for t in VR.timeline(root, cid):
        if t["kind"] == "now":
            continue
        if t["kind"] == "git" and same:                    # the newest save is the text as it is
            same = False
            continue
        if t["kind"] == "sent":
            m = re.match(r"sent:\d{8}-\d{6}-([0-9a-f]{8})-", t["id"])
            t = dict(t, same=bool(m) and (m.group(1) == now or _words(root / "sent" / cid / t["id"][5:]) == words))
            sent.append(t)
            if t["same"]:                                  # the text has not changed since: nothing to show
                continue
            if m and m.group(1) in seen:                   # the same text, made again
                continue
            if m:
                seen.add(m.group(1))
        group = {"sent": "Files made to send", "baseline": "Last returned", "git": "Saved versions"}[t["kind"]]
        label = _day(t["when"])
        if t["kind"] == "baseline":
            label = "As it came back, " + label
        elif t["kind"] == "git":
            label += " · " + (t["title"] if len(t["title"]) <= 50 else t["title"][:49] + "…")
        out.append({"id": t["id"], "group": group, "label": label, "kind": t["kind"]})
    first = ""
    mark = max((e for e in rounds if e.get("ts")), key=lambda e: e["ts"], default=None)
    if mark:
        # the snapshot is written when the file is made, so it is the newest one from before the mark; its name has no
        # seconds in the timeline
        s = next((t for t in sorted(sent, key=lambda t: -t["when"]) if t["when"] <= mark["ts"]), None)
        if s and not s["same"]:
            first = s["id"]
            if not any(v["id"] == first for v in out):
                out.append({"id": first, "group": "", "label": "", "kind": "sent"})
            v = next(v for v in out if v["id"] == first)
            v.update(group="Last sent", label="Last sent, " + _day(mark["ts"]) + (f", round {mark['round']}" if mark.get("round") else ""))
            out.sort(key=lambda x: x["id"] != first)
    for kind in ("baseline", "sent", "git"):
        first = first or next((v["id"] for v in out if v["kind"] == kind), "")
    return {"versions": [{k: v[k] for k in ("id", "group", "label")} for v in out], "since": first}


# Two Word files -> one with tracked changes, in a worker (engine/docxodus): the page stays usable, nothing leaves the
# computer. trackedCompare(c, cid, token, url, stem): c = compare() above, url = adds the project to an address.
JS = r"""
let TWORK=null;
function trackedCompare(c,cid,token,url,stem){return new Promise((yes,no)=>{(async()=>{const get=async p=>{const r=await fetch(url('/file?p='+encodeURIComponent(p)+'&t='+Date.now()));if(!r.ok)throw new Error('a file to compare is missing');return r.arrayBuffer()};
 const [old,now]=await Promise.all([get(c.old),get(c.now)]);TWORK=TWORK||new Worker('/static/docxodus/compare.js',{type:'module'});const W=TWORK,t=setTimeout(()=>stop('it took longer than five minutes'),300000);
 function stop(m){clearTimeout(t);W.terminate();TWORK=null;no(new Error(m))}
 W.onerror=e=>{e.preventDefault&&e.preventDefault();stop(e.message||'this window cannot run the comparison')};
 W.onmessage=async e=>{if(!e.data.ok)return stop(e.data.error);clearTimeout(t);try{const r=await (await fetch(url('/send/tracked?chapter='+encodeURIComponent(cid)+(stem?'&stem='+encodeURIComponent(stem):'')),{method:'POST',headers:{'X-Token':token,'Content-Type':'application/octet-stream'},body:e.data.bytes})).json();
   r.note=!r.changes?'Nothing changed since that version, so no changes are marked.':r.exact?'':'Some changes may not be marked in this file: compare the two files in Word to be sure.';r.ok?yes(r):no(new Error(r.error))}catch(x){no(x)}};
 W.postMessage({old,now,author:c.author,date:c.date},[old,now])})().catch(no)})}
"""


# ---- the two files -------------------------------------------------------------------------------------------------

def _bib(root: Path, cid: str, vid: str, folder: Path) -> str:
    """The bibliography of that version, when it was kept: so an entry corrected since shows as changed."""
    now = P.bib_file(root)
    if vid.startswith("sent:"):
        f = root / "sent" / "_bib" / (vid.rsplit(".", 1)[0].rsplit("-", 1)[-1] + ".bib")
        return str(f) if f.exists() else ""
    if vid.startswith("git:") and now.exists():
        import volume as V
        try:
            r = V.git(["show", f"{vid[4:]}:{now.resolve().relative_to(root.resolve()).as_posix()}"], root)
        except ValueError:
            return ""
        if r.returncode == 0 and r.stdout.strip():
            f = folder / f"{cid}.bib"
            f.write_text(r.stdout, encoding="utf-8")
            return str(f)
    return ""


def resolve(root: Path, cid: str, vid: str) -> tuple[str, str, float]:
    """(its text, its id in the timeline, when) of a version, also by the names Changes mode uses: `seen` (last time you
    looked), `sent` (the newest file made to send) and git: with a short commit. LookupError when it is not there."""
    import versions as VR
    if vid == "seen":
        import seen as SN
        got, ent = SN.text_at(root, cid), SN.load(root).get(cid)
        if not got:
            raise LookupError("nothing is recorded yet for when you last looked at this chapter")
        return got[0], "git:" + ent["rev"], float(ent["ts"])
    tl = VR.timeline(root, cid)
    if vid == "sent":
        vid = next((t["id"] for t in tl if t["kind"] == "sent"), "sent:")
    if vid.startswith("git:") and len(vid) >= 8:
        vid = next((t["id"] for t in tl if t["id"].startswith(vid)), vid)
    text, _label = VR.load(root, cid, vid)
    return text, vid, next((t["when"] for t in tl if t["id"] == vid), 0.0)


def prepare(root: Path, cid: str, vid: str, mode: str, csl: str = "", noabstract: bool = False) -> list[str]:
    """The command that makes build/docx/<id>-old.docx and -now.docx. LookupError when the version is not there."""
    import critic as C
    import engine as E
    import templates as TP
    if vid == "now":
        raise LookupError("choose an earlier version")
    text, vid, _when = resolve(root, cid, vid)
    # a suggestion was not in the text yet then; one still open now is a change like any other (compared as tracked changes
    # inside the two files, its whole paragraph would count as replaced)
    text = C.NOTE.sub("", C.decide_all(C.split_paragraphs(text), False))
    now = P.chapter_file(root, cid).read_text(encoding="utf-8")
    settled = C.decide_all(C.split_paragraphs(now), True) if C.suggestions(now) else ""
    if mode == "clean" and C.NOTE.search(settled or now):   # {>>comment<<} is a Word comment in any mode (criticmarkup.lua)
        settled = C.NOTE.sub("", settled or now)
    d = root / "build" / "_since"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{cid}.md"
    f.write_text(text, encoding="utf-8")
    g = d / f"{cid}.now.md"
    g.write_text(settled, encoding="utf-8")
    for n in ("old", "now"):
        (root / "build" / "docx" / f"{cid}-{n}.docx").unlink(missing_ok=True)
    defaults = TP.with_page(root, TP.defaults_dir(root, cid, csl) or "style/defaults")
    bib = _bib(root, cid, vid, d)
    # always the app's own script, also for a project with its own scripts/ (which may be older than this one)
    return ["python3", str(E.ENGINE / "scripts" / "export" / "tracked_pair.py"), "--id", cid, "--old", str(f),
            "--commentmode", mode, "--defaults", defaults] + (["--old-bib", bib] if bib else []) + (["--now", str(g)] if settled else [])\
        + (["--csl", csl] if csl else []) + (["--no-abstract"] if noabstract else [])


def files(cid: str) -> dict:
    return {"old": f"build/docx/{cid}-old.docx", "now": f"build/docx/{cid}-now.docx", "out": f"build/docx/{cid}-tracked.docx"}


def compare(cid: str) -> dict:
    """What the page needs to compare the two files (JS: trackedCompare)."""
    import prefs as PF
    import who as WHO
    f = files(cid)
    return {"old": f["old"], "now": f["now"], "author": (WHO.identity()[0] if WHO.user() else PF.get()["name"]) or "Editor",
            "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def pair(root: Path, cid: str, stem: str) -> list[str]:
    f, d = files(cid), root / "build" / "send" / cid
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for k, tail in (("old", "earlier version"), ("now", "this version")):
        q = d / f"{stem}, {tail}.docx"
        shutil.copy2(root / f[k], q)
        out.append(q.relative_to(root).as_posix())
    return out


# ---- the compared file ---------------------------------------------------------------------------------------------

def _tidy(xml: bytes) -> bytes:
    """A deletion before the insertion that replaces it, as Word writes them; bookmarks (which hold no text, and which
    page references point to) not counted as changes."""
    from lxml import etree
    root = etree.fromstring(xml)
    marks = (W + "bookmarkStart", W + "bookmarkEnd")
    for e in list(root.iter(W + "ins", W + "del")):
        if len(e) and all(c.tag in marks for c in e):
            for c in list(e):
                e.addprevious(c)
            e.getparent().remove(e)
    for p in root.iter(W + "p", W + "hyperlink"):
        kids, i = list(p), 0
        while i < len(kids):
            j = i
            while j < len(kids) and kids[j].tag == W + "ins":
                j += 1
            k = j
            while j > i and k < len(kids) and kids[k].tag == W + "del":
                k += 1
            for d in kids[j:k]:
                kids[i].addprevious(d)
            i = max(k, i + 1)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _texts(docx: bytes, accept: bool) -> tuple[list[str], list[str]]:
    """The paragraphs and the notes (in the order they are cited) once every change is accepted, or rejected."""
    from lxml import etree
    z = zipfile.ZipFile(io.BytesIO(docx))
    body = etree.fromstring(z.read("word/document.xml"))
    notes = {n.get(W + "id"): n for n in etree.fromstring(z.read("word/footnotes.xml"))} if "word/footnotes.xml" in z.namelist() else {}
    gone = ("del", "moveFrom") if accept else ("ins", "moveTo")
    drop, order = {W + g for g in gone}, []

    def text(e) -> str:
        s = ""
        for c in e:
            if c.tag in drop or c.tag in (W + "p", W + "pPr", W + "rPr"):
                continue
            if c.tag in (W + "t", W + "delText"):
                s += c.text or ""
            elif c.tag == W + "footnoteReference":
                order.append(c.get(W + "id"))
                s += "[*]"
            else:
                s += text(c)
        return s

    def paras(part) -> list[str]:
        out, open_ = [], ""
        for p in part.iter(W + "p"):
            row = next(p.iterancestors(W + "tr"), None)
            if row is not None and any(row.find(f"{W}trPr/{W}{g}") is not None for g in gone):
                continue
            open_ += text(p)
            if not any(p.find(f"{W}pPr/{W}rPr/{W}{g}") is not None for g in gone):   # a removed paragraph mark joins two
                out.append(open_)
                open_ = ""
        return [s for s in out + [open_] if s.strip()]

    return paras(body), ["\n".join(paras(notes[i])) for i in list(order) if i in notes]


def finish(root: Path, cid: str, data: bytes, stem: str = "") -> dict:
    """Save the compared file; its copy in exports/ is called `stem`, when given. `exact`: accepting everything gives the text now, rejecting everything the earlier one."""
    f = files(cid)
    try:
        zin = zipfile.ZipFile(io.BytesIO(data))
        if "word/document.xml" not in zin.namelist():
            raise ValueError("no text in it")
    except (zipfile.BadZipFile, ValueError) as ex:
        return {"ok": False, "error": f"the comparison did not give a Word file ({ex})"}
    exact = True
    try:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
            for n in zin.namelist():
                b = zin.read(n)
                zout.writestr(n, _tidy(b) if n in ("word/document.xml", "word/footnotes.xml") else b)
        data = buf.getvalue()
        exact = (_texts(data, True) == _texts((root / f["now"]).read_bytes(), True)
                 and _texts(data, False) == _texts((root / f["old"]).read_bytes(), False))
    except ImportError:                                    # no lxml: the file is still right, only not tidied or checked
        pass
    out = root / f["out"]
    out.write_bytes(data)
    n = len(re.findall(rb"<w:(?:ins|del|moveFrom|moveTo) ", b"".join(zipfile.ZipFile(out).read(p) for p in
            ("word/document.xml", "word/footnotes.xml") if p in zipfile.ZipFile(out).namelist())))
    import exports as X
    copy = X.to_exports(root, f["out"], stem + ".docx" if stem else "")
    return {"ok": True, "output": f["out"], "export": copy, "exact": exact, "changes": n}


def static(name: str) -> tuple[bytes, str, dict] | None:
    """(body, type, headers) of a file of the comparison, from engine/docxodus/."""
    if name == "compare.js":
        return (FRAMEWORK / name).read_bytes(), "text/javascript; charset=utf-8", {}
    m = re.fullmatch(r"_framework/([A-Za-z0-9.]+\.(js|wasm|dat|json))", name)
    p = FRAMEWORK / "_framework" / (m.group(1) + ".gz") if m else None
    if not p or not p.is_file():
        return None
    kind = {"js": "text/javascript; charset=utf-8", "wasm": "application/wasm", "json": "application/json"}.get(m.group(2), "application/octet-stream")
    return p.read_bytes(), kind, {"Content-Encoding": "gzip"}
