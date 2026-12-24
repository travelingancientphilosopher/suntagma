"""imports.py --- the Import tab of the app: bring a returned Word file back into a chapter, safely.

The merge itself is the volume's own scripts/roundtrip/extract_comments.py (what `make import` runs): Word comment
threads become <!-- REVIEW --> blocks, tracked changes are applied, edits made without tracking are reported, and the
chapter you sent (sent/ snapshots, git history) is used so your own later edits are not mistaken for the editor's.
Here it is wrapped in a guided flow, and nothing in chapters/ changes until you press Apply:

    1 choose the file (upload it, or pick it from your returns folder)
    2 preflight: what is in it, which chapter, options
    3 run: the merge is written to build/imports/<run>/reviewed.md, with a live log
    4 review: the side-by-side changes view (your chapter -> the merged one), the comments, anything left to do by hand
    5 apply: the chapter is backed up first; Undo puts it back while the chapter is still as the import left it

Author-return files stay outside Git: uploads and copies live in build/imports/ (ignored by Git), the returns folder is
wherever you keep them.
"""
from __future__ import annotations

import hashlib
import html as htmllib
import json
import re
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path

import paths as P

import exports as X
import undo as UN
import reviewunits as RU

CSS = """
.drop{border:2px dashed #CFC8B8;border-radius:12px;padding:26px;text-align:center;background:#fff;color:#5B636B;max-width:820px}
.drop.on{border-color:#1F5C73;background:#EAF2F5}
.two{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin:14px 0}.card2{background:#FBFAF6;border:1px solid #E4DFD5;border-radius:12px;padding:14px 18px}.card2 .drop{max-width:none;padding:18px}
@media(max-width:900px){.two{grid-template-columns:1fr}}
a.btn{display:inline-block;background:#1F5C73;color:#fff;border-radius:7px;padding:6px 14px;text-decoration:none}
table.ret td{font-size:14px}
.kv{display:grid;grid-template-columns:200px 1fr;gap:6px 14px;max-width:820px;background:#fff;border:1px solid #E4DFD5;border-radius:10px;padding:12px 16px}
.kv b{font-weight:600;color:#5B636B}
iframe.chg{width:100%;height:68vh;border:1px solid #E4DFD5;border-radius:10px;background:#fff}
.stats{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}
details.log pre{max-height:240px}
"""


PAPER_WORDS = [("A new paper — Word or PDF", "The paper from Word or PDF"), ("An author’s paper, a", "Your paper, a"),
               ("turned into the chapter’s Markdown", "turned into the paper’s Markdown"), ("The old chapter text", "The old text"),
               ("brought back into its chapter", "brought back into the paper"), ("Which chapter?", "Into the paper"),
               ("— choose the chapter —", "— choose —"), ("Last version of this chapter sent out", "Last version of the paper sent out"),
               ("this chapter", "the paper"), ("This chapter", "The paper"), ("the chapter’s", "the paper’s"), ("The chapter’s", "The paper’s"),
               ("the chapter", "the paper"), ("The chapter", "The paper"), ("its chapter", "the paper"), ("a chapter", "the paper"),
               ("<label for=ch>Chapter</label>", "<label for=ch>Text</label>")]


def page(S, v, title, body):
    try:
        if v and P.is_paper(Path(v["path"])):                 # a paper has no chapters: say "the paper"
            for a, b in PAPER_WORDS:
                body = body.replace(a, b)
    except OSError:
        pass
    return S.page(title, f"<style>{X.CSS}{CSS}</style>" + S.nav(v, "import") + body)


# ------------------------------------------------------------------------------------------------ state ---

def base(root: Path) -> Path:
    d = root / "build" / "imports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_log(root: Path) -> list[dict]:
    f = base(root) / "log.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_log(root: Path, log: list[dict]) -> None:
    (base(root) / "log.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")


def entry(root: Path, eid: str) -> dict | None:
    return next((e for e in load_log(root) if e["id"] == eid), None)


def update(root: Path, eid: str, **kw) -> None:
    log = load_log(root)
    for e in log:
        if e["id"] == eid:
            e.update(kw)
    save_log(root, log)


def settings(root: Path) -> dict:
    try:
        return json.loads((base(root) / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def returns_dir(root: Path) -> Path | None:
    s = settings(root).get("returns_dir")
    if s:
        cand = Path(s).expanduser()
    else:
        # a folder named "Author-Returns" or "<anything>_Author-Returns", in _reference/ or at the top
        hits = [d for top in (root / "_reference", root) if top.is_dir()
                for d in sorted(top.iterdir()) if d.is_dir() and (d.name == "Author-Returns" or d.name.endswith("_Author-Returns"))]
        cand = hits[0] if hits else root / "Author-Returns"
    return cand if cand.is_dir() else None


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


# ----------------------------------------------------------------------------------------------- sources ---

SAFE = re.compile(r"[^\w.\-\[\] ,()+&']+")


# a returned file in another format is turned into a .docx first, then brought in like any other
OTHER = (".odt", ".doc", ".rtf", ".md", ".markdown", ".txt", ".tex", ".latex")


def safe_name(name: str) -> str:
    n = SAFE.sub("_", Path(name).name).strip(". ") or "returned.docx"
    return n if n.lower().endswith((".docx", ".pdf") + OTHER) else n + ".docx"


def _soffice() -> str:
    for c in (shutil.which("soffice"), shutil.which("libreoffice"), "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if c and Path(c).exists():
            return c
    return ""


def to_docx(root: Path, src: Path, env: dict | None = None) -> tuple[Path | None, str]:
    """A returned LibreOffice, older Word, RTF, Markdown or LaTeX file as a .docx beside it: (path, how), or (None, why).

    LibreOffice converts .odt/.doc/.rtf with their tracked changes and comments. Markdown and LaTeX go through pandoc with
    the volume's own Word settings (style/defaults/docx.yaml), as a chapter sent out as Word would be, so the comparison
    with what was sent finds only the author's edits; REVIEW comments in a Markdown file come in as comments."""
    ext = src.suffix.lower()
    out = src.with_suffix(".docx")
    if ext in (".odt", ".doc", ".rtf"):
        so = _soffice()
        if so:
            r = subprocess.run([so, "--headless", "--convert-to", "docx", "--outdir", str(src.parent), str(src)],
                               capture_output=True, text=True, timeout=180)
            if r.returncode == 0 and out.exists():
                return out, "converted by LibreOffice, with its tracked changes and comments"
        if ext != ".odt":
            return None, "a .doc or .rtf file needs LibreOffice to be read (it is free: libreoffice.org)"
    if ext in (".odt", ".md", ".markdown", ".txt", ".tex", ".latex"):
        frm = {".odt": "odt", ".tex": "latex", ".latex": "latex"}.get(ext)
        defaults = root / "style" / "defaults" / "docx.yaml"
        cmd = ["pandoc", str(src)] + (["--defaults", str(defaults)] if defaults.exists() else []) + (["-f", frm] if frm else []) + ["-M", "commentmode=internal", "-o", str(out)]
        try:
            r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=180, env=env)
        except (OSError, subprocess.TimeoutExpired) as ex:
            return None, f"pandoc could not read it ({ex})"
        if r.returncode == 0 and out.exists():
            how = {"odt": "read by pandoc (LibreOffice is not installed, so its tracked changes come in as plain edits)",
                   "latex": "read from LaTeX by pandoc"}.get(frm or "", "read from Markdown by pandoc")
            return out, how
        return None, "pandoc could not read it: " + (r.stderr or r.stdout).strip()[-300:]
    return None, "that kind of file cannot be brought in yet"


def resolve_src(root: Path, src: str, exts: tuple = (".docx",)) -> Path | None:
    kind, _, name = src.partition("/")
    if not name or "/" in name or name.startswith((".", "~$")) or not name.lower().endswith(exts):
        return None
    if kind == "inbox":
        p = base(root) / "_inbox" / name
    elif kind == "ret":
        d = returns_dir(root)
        p = (d / name) if d else None
    else:
        return None
    return p if p and p.is_file() else None


def save_upload(root: Path, name: str, stream, length: int) -> str:
    inbox = base(root) / "_inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    fn = f"{time.strftime('%Y%m%d-%H%M%S')}-{safe_name(name)}"
    left = length
    with open(inbox / fn, "wb") as out:
        while left > 0:
            chunk = stream.read(min(1 << 20, left))
            if not chunk:
                break
            out.write(chunk)
            left -= len(chunk)
    return "inbox/" + fn


def guess_chapter(root: Path, filename: str, ids: list[str]) -> list[str]:
    """Chapter ids a returned file's name may belong to: the id itself, else a surname/slug word of the id in the name."""
    if len(ids) == 1:                      # a paper: there is only one text it can be
        return list(ids)
    low = filename.lower()
    exact = [i for i in ids if i in low]
    if exact:
        return exact
    import send as SD                      # sent from Send out under its title ("Damascius, round 1.docx")
    flat = lambda s: re.sub(r"\W+", " ", s.lower()).strip()  # noqa: E731
    titled = [i for i in ids if (t := flat(SD.file_stem(root, i, "press", 1, "{title}"))) and t != flat(i) and re.search(rf"\b{re.escape(t)}\b", flat(filename))]
    if titled:
        return [max(titled, key=lambda i: len(SD.file_stem(root, i, "press", 1, "{title}")))]
    out = []
    for i in ids:
        words = [w for w in re.split(r"[-_]", i)[1:] if len(w) > 3 and not w.isdigit()]
        if words and re.search(r"\b" + re.escape(words[0]) + r"\b", low):      # the first word after the number is the author's surname
            out.append(i)
    return out


def docx_stats(path: Path) -> dict:
    """What a returned .docx holds, read from its XML: comment threads, tracked insertions/deletions (by author)."""
    out = {"comments": {}, "ins": {}, "del": {}, "paragraphs": 0, "error": None}
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            doc = z.read("word/document.xml").decode("utf-8", "replace")
            fn = z.read("word/footnotes.xml").decode("utf-8", "replace") if "word/footnotes.xml" in names else ""
            cm = z.read("word/comments.xml").decode("utf-8", "replace") if "word/comments.xml" in names else ""
    except (zipfile.BadZipFile, KeyError, OSError) as e:
        out["error"] = f"cannot read this as a Word file ({e})"
        return out
    for key, tag, text in (("ins", "w:ins", doc + fn), ("del", "w:del", doc + fn), ("comments", "w:comment", cm)):
        for a in re.findall(r"<" + tag + r"\b[^>]*?w:author=\"([^\"]*)\"", text):
            a = htmllib.unescape(a)
            if a in (("link-citations", "Comment") if key == "comments" else ("Suggestion",)):   # the text's own, which the importer skips
                continue
            out[key][a] = out[key].get(a, 0) + 1
    out["paragraphs"] = len(re.findall(r"<w:p[ >]", doc))
    return out


# ----------------------------------------------------------------------------------------------- pages ---

def chapters_of(S, root: Path) -> list[dict]:
    r = S.run_script(root, ["scripts/checks/status_report.py", "--json"])
    try:
        return [c for c in json.loads(r.stdout)["chapters"] if c.get("status") != "missing"]
    except (ValueError, KeyError):
        return []


def chname(c: dict) -> str:
    from texchars import dashes
    t = dashes(re.sub(r"[*_]|\s*//\s*", " ", c.get("short_title") or c.get("title") or c["id"]))
    return (f"{c['number']}. " if c.get("number") else "") + t


def import_page(S, v) -> bytes:
    root = Path(v["path"])
    q = "?v=" + S.e(v["name"])
    chs = chapters_of(S, root)
    ids = [c["id"] for c in chs]
    rd = returns_dir(root)
    rows = []
    done = {(e.get("file"), e.get("size")) for e in load_log(root) if e.get("state") == "applied"}
    if rd:
        files = sorted((p for p in rd.glob("*.docx") if not p.name.startswith(("~$", "."))), key=lambda p: -p.stat().st_mtime)[:25]
        for p in files:
            g = guess_chapter(root, p.name, ids)
            when = time.strftime("%d %b %Y", time.localtime(p.stat().st_mtime))
            mark = "<span class=b>imported</span>" if (p.name, p.stat().st_size) in done else ""
            rows.append(f"<tr><td>{S.e(p.name)} {mark}<div class=by>{when} · {p.stat().st_size // 1024} KB"
                        f"{' · looks like ' + S.e(g[0]) if len(g) == 1 else ''}</div></td>"
                        f"<td><a href='/import/prepare?src=ret/{S.e(p.name)}&v={S.e(v['name'])}'>Import…</a></td></tr>")
    log = sorted(load_log(root), key=lambda e: -e["ts"])[:10]
    lrows = "".join(
        f"<tr><td><a href='/import/review/{e['id']}?v={S.e(v['name'])}'>{S.e(e['chapter'])}</a><div class=by>{S.e(e['file'])}</div></td>"
        f"<td>{S.e(e['state'])}</td><td class=by>{time.strftime('%d %b %H:%M', time.localtime(e['ts']))}</td></tr>" for e in log)
    body = (f"<h1>Import</h1>"
            "<div class=two><div class=card2><h2 style='margin-top:0'>A new paper — Word or PDF</h2><p class=by>An author’s paper, a <b>.docx</b> or a <b>.pdf</b>, turned into the chapter’s Markdown for the first time: paragraphs, footnotes, headings and (for Word) comments. "
            "A PDF has no real structure, so it is a starting point to check by eye. The old chapter text is kept and the step can be undone.</p>"
            "<div class=drop id=drop2>Drop a <b>.pdf</b> or <b>.docx</b> here, or <label style='color:#1F5C73;text-decoration:underline;cursor:pointer'>choose a file<input type=file id=pick2 accept='.pdf,.docx' hidden></label>"
            "<div class=by id=upmsg2 style='margin-top:6px'></div></div></div>"
            "<div class=card2><h2 style='margin-top:0'>A returned Word file — comments and changes</h2><p class=by>An editor’s or author’s returned <b>.docx</b>, brought back into its chapter. Nothing in the chapter changes until you have reviewed the result and pressed Apply.</p>"
            "<div class=drop id=drop>Drop a returned file here (Word, LibreOffice, RTF, Markdown or LaTeX), or <label style='color:#1F5C73;text-decoration:underline;cursor:pointer'>choose a file<input type=file id=pick accept='.docx,.odt,.doc,.rtf,.md,.markdown,.txt,.tex,.latex' hidden></label>"
            "<div class=by id=upmsg style='margin-top:6px'></div></div></div></div>"
            f"<h2>From your returns folder</h2>"
            f"<form method=post action='/import/folder{q}' class=row><input type=hidden name=token value='{S.TOKEN}'>"
            f"<input type=text name=dir value='{S.e(str(rd) if rd else settings(root).get('returns_dir', ''))}' placeholder='/path/to/returns folder' style='min-width:420px'>"
            "<button class=alt>Use this folder</button></form>"
            + (f"<table class=ret><tbody>{''.join(rows)}</tbody></table>" if rows else ("<p class=by>No .docx files there.</p>" if rd else "<p class=by>Give the folder where returned files are kept.</p>"))
            + (f"<h2>Recent imports</h2><table class=ret><tbody>{lrows}</tbody></table>" if lrows else "")
            + f"<script>const T={json.dumps(S.TOKEN)},V={json.dumps(v['name'])};const $=i=>document.getElementById(i);"
              "async function up(f){if(!f)return;if(!/[.](docx|odt|doc|rtf|md|markdown|txt|tex|latex)$/i.test(f.name)){$('upmsg').textContent='That kind of file cannot be brought in: Word, LibreOffice, RTF, Markdown or LaTeX can.';return}"
              "$('upmsg').textContent='Uploading '+f.name+' …';"
              "const r=await fetch('/import/upload?v='+encodeURIComponent(V)+'&name='+encodeURIComponent(f.name),{method:'POST',headers:{'X-Token':T,'Content-Type':'application/octet-stream'},body:f});"
              "const j=await r.json();if(j.ok)location='/import/prepare?src='+encodeURIComponent(j.src)+'&v='+encodeURIComponent(V);else $('upmsg').textContent=j.error||'Upload failed'}"
              "$('pick').onchange=e=>up(e.target.files[0]);"
              "async function up2(f){if(!f)return;const n=f.name.toLowerCase();if(!(n.endsWith('.pdf')||n.endsWith('.docx'))){$('upmsg2').textContent='That is not a .pdf or .docx file.';return}"
              "$('upmsg2').textContent='Uploading '+f.name+' …';"
              "const r=await fetch('/import/upload?kind=paper&v='+encodeURIComponent(V)+'&name='+encodeURIComponent(f.name),{method:'POST',headers:{'X-Token':T,'Content-Type':'application/octet-stream'},body:f});"
              "const j=await r.json();if(j.ok)location='/import/paper?src='+encodeURIComponent(j.src)+'&v='+encodeURIComponent(V);else $('upmsg2').textContent=j.error||'Upload failed'}"
              "$('pick2').onchange=e=>up2(e.target.files[0]);"
              "const d2=$('drop2');d2.ondragover=e=>{e.preventDefault();d2.classList.add('on')};d2.ondragleave=()=>d2.classList.remove('on');d2.ondrop=e=>{e.preventDefault();d2.classList.remove('on');up2(e.dataTransfer.files[0])};"
              "const d=$('drop');d.ondragover=e=>{e.preventDefault();d.classList.add('on')};d.ondragleave=()=>d.classList.remove('on');"
              "d.ondrop=e=>{e.preventDefault();d.classList.remove('on');up(e.dataTransfer.files[0])};</script>")
    return page(S, v, "Import", body)


def _words_in_chapter(root: Path, cid: str) -> int:
    p = P.chapter_file(root, cid)
    if not p.exists():
        return 0
    t = p.read_text(encoding="utf-8", errors="replace")
    t = re.sub(r"\A---.*?\n---\s*\n", "", t, flags=re.S)
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    return len(t.split())


def paper_page(S, v, q: dict) -> tuple[int, bytes]:
    """Choose the chapter a new paper (Word or PDF) becomes the text of."""
    root = Path(v["path"])
    src = (q.get("src") or [""])[0]
    p = resolve_src(root, src, (".docx", ".pdf"))
    back = f"<p><a href='/import?v={S.e(v['name'])}'>← back to Import</a></p>"
    if not p:
        return 404, page(S, v, "Import", f"<h1>That file is not available</h1>{back}")
    chs = chapters_of(S, root)
    kind = "PDF" if p.suffix.lower() == ".pdf" else "Word file"
    opts = "".join(f"<option value='{S.e(c['id'])}' data-w='{_words_in_chapter(root, c['id'])}'>{S.e(chname(c))} — {S.e(c['id'])}"
                   f"{' (has ' + str(_words_in_chapter(root, c['id'])) + ' words of text)' if _words_in_chapter(root, c['id']) > 150 else ''}</option>" for c in chs)
    guess = guess_chapter(root, p.name, [c["id"] for c in chs])
    sel = f"<script>const g={json.dumps(guess[0] if len(guess) == 1 else '')};if(g)document.getElementById('ch').value=g;</script>"
    note = ("<p class=by>A PDF is read from fonts and positions only, so headings, footnotes and italics are inferred. Check the result against the PDF. "
            "It needs the Python package <span class=mono>pymupdf</span> (<span class=mono>pip install pymupdf</span>); the app says so if it is missing. Scanned (image-only) PDFs cannot be read.</p>") if kind == "PDF" else ""
    body = (f"<h1>Take in a {kind}</h1><p class=sub>{S.e(re.sub(r'^[0-9]{8}-[0-9]{6}-', '', p.name))}</p>{note}"
            f"<form method=post action='/import/paper-run?v={S.e(v['name'])}' onsubmit=\"var w=+this.ch.selectedOptions[0].dataset.w;return w<150||ask2(this,'This chapter already has '+w+' words of text. Replace it with the new paper? The old text is kept and you can undo it from Saved versions.')\">"
            f"<input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=src value='{S.e(src)}'>"
            "<label for=ch>Becomes the text of</label><br><select name=ch id=ch>" + opts + "</select>"
            "<p class=by>The chapter’s front matter (title, authors, status) is kept. Footnotes, comments and highlights in the paper are carried over where the converter can read them.</p>"
            "<div class=row><button>Take it in</button> <a href='/import?v=" + S.e(v['name']) + "'>cancel</a></div></form>" + sel)
    return 200, page(S, v, "Import", body)


def paper_run(S, v, form) -> tuple[int, bytes]:
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid, src = g("ch"), g("src")
    p = resolve_src(root, src, (".docx", ".pdf"))
    path = P.chapter_file(root, cid)
    back = f"<p><a href='/import?v={S.e(v['name'])}'>← back to Import</a></p>"
    if not p or not S.ID_RE.match(cid):
        return 404, page(S, v, "Import", f"<h1>Not available</h1>{back}")
    old = path.read_bytes() if path.exists() else None
    r = S.run_script(root, ["scripts/ingest/ingest_docx.py", "--docx", str(p), "--id", cid], timeout=900)
    new = path.read_bytes() if path.exists() else None
    def restore():
        if old is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(old)
    log = ((r.stdout or "") + ("\n" + r.stderr if (r.stderr or "").strip() else "")).strip()
    if r.returncode != 0 or new is None:
        restore()
        hint = ("<p class=warn>Reading a PDF needs the Python package <b>pymupdf</b>. In Terminal: <span class=mono>pip3 install pymupdf</span>, then try again.</p>"
                if "fitz" in log or "pymupdf" in log.lower() else "")
        return 200, page(S, v, "Import", f"<h1>Could not take it in</h1>{hint}<p class=by>The chapter was left as it was.</p><pre class=log>{S.e(log[-3000:])}</pre>{back}")
    restore()
    uid = UN.write(root, path, new, f"took in {p.suffix.lower().lstrip('.')} paper as {cid}", cid)
    try:
        import reader as RD
        RD._CACHE.clear()
    except Exception:
        pass
    q = "?v=" + S.e(v["name"])
    body = (f"<h1>Taken in</h1><p class=ok>The paper is now the text of <b>{S.e(cid)}</b>. Read it through against the original: "
            f"{'a PDF is converted from positions and fonts, so check headings, footnote numbers, italics and paragraph breaks.' if p.suffix.lower() == '.pdf' else 'check the footnotes and any comments that came with the file.'}</p>"
            f"<div class=row><a class=btn href='/read/{S.e(cid)}{q}'>Read it</a> <a href='/history{q}'>Saved versions</a></div>"
            f"<details><summary>What the converter said</summary><pre class=log>{S.e(log[-4000:])}</pre></details>{back}")
    return 200, page(S, v, "Import", body)


def set_folder(S, v, form) -> bytes:
    root = Path(v["path"])
    d = Path((form.get("dir") or [""])[0].strip()).expanduser()
    s = settings(root)
    if d.is_dir():
        s["returns_dir"] = str(d)
        (base(root) / "settings.json").write_text(json.dumps(s), encoding="utf-8")
    return page(S, v, "Import", f"<h1>{'Folder saved' if d.is_dir() else 'Not a folder'}</h1><p><a href='/import?v={S.e(v['name'])}'>← back to Import</a></p>")


def prepare_page(S, v, q: dict) -> tuple[int, bytes]:
    root = Path(v["path"])
    src = (q.get("src") or [""])[0]
    p = resolve_src(root, src)
    if not p:
        return 404, page(S, v, "Import", f"<h1>That file is not available</h1><p><a href='/import?v={S.e(v['name'])}'>← back to Import</a></p>")
    chs = chapters_of(S, root)
    ids = [c["id"] for c in chs]
    st = docx_stats(p)
    pick = (q.get("chapter") or [""])[0] or ""
    guess = guess_chapter(root, p.name, ids)
    sel = pick or (guess[0] if len(guess) == 1 else "") or (P.PAPER_ID if P.is_paper(root) else "")
    opts = "<option value=''>— choose the chapter —</option>" + "".join(
        f"<option value='{S.e(c['id'])}'{' selected' if c['id'] == sel else ''}>{S.e(chname(c))}</option>" for c in chs)
    def who(d):
        return ", ".join(f"{S.e(a)} ({n})" for a, n in d.items()) or "none"
    snaps = sorted((root / "sent" / sel).glob("*.md")) if sel and (root / "sent" / sel).exists() else []
    hint = ""
    if sel:
        cur = (P.chapter_file(root, sel))
        if snaps and cur.exists():
            same = re.sub(r"\s+", " ", snaps[-1].read_text(encoding="utf-8")).strip() == re.sub(r"\s+", " ", cur.read_text(encoding="utf-8")).strip()
            d = snaps[-1].name[:8]
            hint = (f"<p class=by>Last version of this chapter sent out: {d[:4]}-{d[4:6]}-{d[6:]}. " +
                    ("The chapter has not changed since." if same else "The chapter <b>has been edited since</b>; the importer compares with the version that was sent, so your own edits are not mistaken for the editor's.") + "</p>")
        elif not snaps:
            hint = "<p class=warn>No sent-version snapshot is recorded for this chapter, so edits made without Track Changes can only be compared with the chapter as it is now.</p>"
    err = f"<p class=warn>{S.e(st['error'])}</p>" if st["error"] else ""
    body = (f"<h1>Import: {S.e(p.name)}</h1>{err}"
            f"<div class=kv><b>Comments</b><span>{sum(st['comments'].values())}"
            f"{' — ' + who(st['comments']) if st['comments'] else ''}</span>"
            f"<b>Tracked insertions</b><span>{who(st['ins'])}</span><b>Tracked deletions</b><span>{who(st['del'])}</span>"
            f"<b>Size</b><span>{p.stat().st_size // 1024} KB · {st['paragraphs']} paragraphs</span></div>"
            f"<form method=post action='/import/run?v={S.e(v['name'])}'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=src value='{S.e(src)}'>"
            f"<h2>Which chapter?</h2><div class=opt><label for=ch>Chapter</label>"
            f"<select name=chapter id=ch required onchange=\"location='/import/prepare?src={S.e(src)}&v={S.e(v['name'])}&chapter='+encodeURIComponent(this.value)\">{opts}</select></div>"
            f"{hint}"
            "<details class=adv><summary>Advanced options</summary><div class=opt style='margin-top:12px'>"
            "<label for=un>Edits made without Track Changes</label><select name=untracked id=un><option value=apply>show them as changes to accept or reject (recommended)</option><option value=report>only list them as notes</option><option value=off>ignore</option></select>"
            "<label for=nc>Tracked changes</label><select name=changes id=nc><option value=apply>apply them to the text</option><option value=off>comments only, leave the changes</option></select>"
            "<label for=own>Already-accepted author</label><input type=text name=own id=own placeholder='a name whose tracked changes are already in the chapter'>"
            "<label for=kr>Resolved comments</label><select name=resolved id=kr><option value=skip>skip those already dealt with</option><option value=keep>bring them back too</option></select>"
            "</div></details>"
            "<div class=row><button>Run the import (changes nothing yet)</button>"
            f"<a href='/import?v={S.e(v['name'])}'>cancel</a></div></form>")
    return 200, page(S, v, "Import", body)


def run_import(S, v, form) -> tuple[int, bytes]:
    root = Path(v["path"])
    g = lambda k, d="": (form.get(k) or [d])[0].strip()  # noqa: E731
    src = resolve_src(root, g("src"))
    cid = g("chapter")
    if not src or not S.ID_RE.match(cid) or not (P.chapter_file(root, cid)).exists():
        return 400, page(S, v, "Import", "<h1>Choose a file and a chapter first</h1>")
    eid = uuid.uuid4().hex[:10]
    run_dir = base(root) / cid / eid
    run_dir.mkdir(parents=True, exist_ok=True)
    copy = run_dir / safe_name(src.name)
    copy.write_bytes(src.read_bytes())
    chapter = P.chapter_file(root, cid)
    mode = g("untracked", "apply")
    mode = mode if mode in ("report", "apply", "off") else "apply"
    extra = []
    if g("changes") == "off":
        extra.append("--no-apply-changes")
    if g("own"):
        extra += ["--own-revisions", g("own")]
    if g("resolved") == "keep":
        extra.append("--keep-resolved")

    def cmd_for(out: Path, um: str) -> list[str]:
        import engine as E                 # here, not in start_job: the two passes below run inside one `sh -c` line
        return E.fix_cmd(root, [sys.executable, "scripts/roundtrip/extract_comments.py", "--docx", str(copy), "--md", P.chapter_rel(root, cid),
                                "--out", str(out), "--untracked", um, "--sent", "auto"] + extra)

    cmd = cmd_for(run_dir / "reviewed.md", mode)
    if mode == "apply":
        # a second pass with only the tracked changes applied tells which edits were tracked in Word and which were not
        import shlex
        second = cmd_for(run_dir / "reviewed_tracked.md", "report")
        cmd = [shutil.which("sh") or "/bin/sh", "-c", shlex.join(cmd) + " && { " + shlex.join(second) + " >/dev/null 2>&1 || true; }"]
    jid = X.start_job(f"Import {src.name} → {cid}", cmd, root, S.tool_env(root), back=(f"/import?v={v['name']}", "Import"))
    log = load_log(root)
    log.append({"id": eid, "chapter": cid, "file": src.name, "size": src.stat().st_size, "ts": time.time(), "state": "running",
                "job": jid, "dir": str(run_dir.relative_to(root)), "base_md5": md5(chapter)})
    save_log(root, log)
    return 303, f"/import/review/{eid}?v={v['name']}".encode()


def _counts(reviewed: str, current: str) -> dict:
    def n(rx, t):
        return len(re.findall(rx, t, re.M))
    return {"comments": n(r"^<!--\s*REVIEW\b", reviewed) - n(r"^<!--\s*REVIEW\b", current),
            "notes": n(r"^<!--\s*CHANGE\b", reviewed) - n(r"^<!--\s*CHANGE\b", current),
            "conflicts": n(r"^<<<<<<<", reviewed),
            "unplaced": bool(re.search(r"^## Unplaced review comments", reviewed, re.M)) and not re.search(r"^## Unplaced review comments", current, re.M)}


def _read(p: Path) -> str:
    return p.read_bytes().decode("utf-8")


def _write(p: Path, text: str) -> None:
    p.write_bytes(text.encode("utf-8"))


def _plan(root: Path, e: dict, before: str, after: str):
    P = RU.plan(before, after)
    tp = root / e["dir"] / "reviewed_tracked.md"
    T = RU.plan(before, _read(tp)) if tp.exists() else None
    return RU.annotate(P, T)


def _can_join(P) -> dict:
    full = RU.compose(P, {u.id: True for u in P.units})
    return {u.id: RU.find_join(full, RU.join_ctx(u.new)) is not None for u in P.units if u.sub == "join"}


UCSS = """
.rvbar{position:sticky;top:0;z-index:10;display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;background:rgba(250,248,243,.97);border:1px solid #E4DFD5;border-radius:10px;padding:10px 14px;margin:12px 0;max-width:900px;box-shadow:0 2px 8px rgba(0,0,0,.06)}
.rvbar .sp{flex:1}.rvbar b#cnt{font-size:16px}
.usec{display:flex;gap:10px;align-items:center;margin:26px 0 6px;max-width:900px}.usec h2{margin:0}.usec .sp{flex:1}
.usec button,.rvbar button.alt{font-size:13px;padding:3px 10px}
.upara{margin:16px 0 2px;color:#5B636B;font-size:13px;max-width:900px}
.u{background:#fff;border:1px solid #E4DFD5;border-radius:10px;padding:10px 14px;margin:6px 0;max-width:900px;display:grid;grid-template-columns:1fr auto;gap:6px 16px;align-items:start}
.u.rej{opacity:.6;background:#F6F2EA}
.u .snip{font:16px/1.55 Georgia,'Times New Roman',serif;overflow-wrap:anywhere}.u .ctx{color:#5B636B}
.u del{background:#FBE3E0;color:#8A2A1B;text-decoration:line-through}.u ins{background:#DDF2E1;color:#1B5E2E;text-decoration:none}
.u .meta{font:13px system-ui;color:#5B636B;margin-bottom:3px}.u .meta b{color:#1F2328}
.u details summary{cursor:pointer;color:#1F5C73;font:13px system-ui}
.seg{display:flex;border:1px solid #CFC8B8;border-radius:8px;overflow:hidden;white-space:nowrap}.seg label{cursor:pointer}
.seg input{position:absolute;opacity:0;pointer-events:none}.seg span{display:block;padding:4px 12px;font:13px system-ui;background:#fff;color:#5B636B}
.seg input:checked+span.a{background:#1B6B30;color:#fff}.seg input:checked+span.r{background:#A33B0E;color:#fff}
.tag{display:inline-block;font:11px system-ui;border-radius:9px;padding:1px 8px;margin-right:6px;vertical-align:1px}
.tag.t{background:#E3EEF2;color:#1F5C73}.tag.ut{background:#FBEFD2;color:#7A5200}
.u .note{font:13px system-ui;color:#5B636B;margin-top:4px}
.pil{background:#FBEFD2;color:#7A5200;border-radius:4px;padding:0 5px;font-weight:700}
.u details.ed{margin-top:6px}.u details.ed textarea,.u .hw textarea{width:100%;box-sizing:border-box;min-height:90px;font:15px/1.5 Georgia,serif;border:1px solid #CFC8B8;border-radius:6px;padding:6px 8px}
.u .hw{margin-top:8px}.u .hw label{display:block;font:13px system-ui;color:#5B636B;margin:6px 0 2px}.u .hw select{max-width:100%;font:13px system-ui}
.seg3 span.k{}.seg input:checked+span.k{background:#1F5C73;color:#fff}
.warnbox{background:#FBEFD2;border:1px solid #E7CF8E;border-radius:8px;padding:6px 10px;font:13px system-ui;margin:6px 0;color:#5A4200}
@media(max-width:700px){.u{grid-template-columns:1fr}}
"""


def _esc(S, s: str) -> str:
    return S.e(s)


def _clip(s: str, n: int) -> tuple[str, str]:
    return (s[:n], s[n:]) if len(s) > n else (s, "")


def _review_block(S, body: str) -> str:
    m = re.match(r"<!--\s*REVIEW anchored (?:to:\s*\"(.*?)\"|(at top))", body, re.S)
    anchor = (m.group(1) or "at the top of the chapter") if m else ""
    ents = re.findall(r"^\s*-\s+\*\*(.+?)\*\*\s*\(([^)]*)\):\s?(.*)$", body, re.M)
    out = []
    for who, when, txt in ents[:3]:
        out.append(f"<div class=meta><b>{_esc(S, who)}</b> · {_esc(S, when.replace('T', ' ').rstrip('Z')[:16])}</div><div class=snip>{_esc(S, txt)}</div>")
    if len(ents) > 3:
        out.append(f"<div class=meta>… and {len(ents) - 3} more in the thread</div>")
    return f"<div class=meta>on “{_esc(S, anchor)}”</div>" + "".join(out)


def _tag(u) -> str:
    return ("<span class='tag t'>tracked in Word</span>" if u.prov == "tracked" else
            "<span class='tag ut'>no Track Changes</span>" if u.prov == "untracked" else "")


def _place_select(S, P, u, blank: str) -> str:
    opts = f"<option value=''>{_esc(S, blank)}</option><option value='0'>before the first paragraph</option>" + "".join(
        f"<option value='{n}'>after {n}: {_esc(S, w)}</option>" for n, w in P.paras if not w.startswith("(removed)"))
    return f"<select name='at_{u.id}'>{opts}</select>"


def _unit_card(S, P, u, can_join: bool = False, ctx_join: str = "") -> str:
    seg = (f"<div class=seg><label><input type=radio name='d_{u.id}' value=acc checked><span class=a>Accept</span></label>"
           f"<label><input type=radio name='d_{u.id}' value=rej><span class=r>Reject</span></label></div>")
    extra = ""
    if u.kind == "edit" and u.cls not in ("comment", "flag"):
        old = f"<del>{_esc(S, u.old)}</del>" if u.old.strip() else ""
        new = f"<ins>{_esc(S, u.new)}</ins>" if u.new.strip() else ""
        body = f"<div class=snip>{_tag(u)}<span class=ctx>{_esc(S, u.ctx_l)}</span> {old}{new} <span class=ctx>{_esc(S, u.ctx_r)}</span></div>"
        extra = (f"<div class=note>{_esc(S, u.note)}</div>" if u.note else "") + (f"<details class=ed><summary>change the new wording</summary><textarea name='t_{u.id}' rows=2>{_esc(S, u.new)}</textarea></details>")
    elif u.kind == "edit":
        body = (f"<div class=meta>{'Comment thread' if u.cls == 'comment' else 'Note to deal with by hand'} edited</div>"
                f"<div class=snip><span class=ctx>{_esc(S, u.ctx_l)}</span> <del>{_esc(S, u.old)}</del><ins>{_esc(S, u.new)}</ins> <span class=ctx>{_esc(S, u.ctx_r)}</span></div>")
    elif u.cls == "comment":
        body = _review_block(S, u.new)
    elif u.cls == "flag" and u.sub == "join":
        ctx = ml_ctx = RU.join_ctx(u.new)
        who = re.search(r"\)\s*--\s*(.*?)\s+(\d{4}-\d\d-\d\d)T([\d:]{5})", u.new)
        by = f"{who.group(1)}, {who.group(2)} {who.group(3)}" if who else "the editor"
        shown = (f"<span class=ctx>… {_esc(S, ctx[-90:])}</span><span class=pil>¶</span>" if ctx else "<span class=ctx>(the importer could not say which paragraph; look for the editor's marker in the Word file)</span>")
        body = f"<div class=meta>{_tag(u)}<b>Paragraph break deleted</b> by {_esc(S, by)}; the paragraph should run on into the next one.</div><div class=snip>{shown}</div>"
        seg = (f"<div class=seg>" + (f"<label><input type=radio name='d_{u.id}' value=txt><span class=k>Join them now</span></label>" if can_join else "")
               + f"<label><input type=radio name='d_{u.id}' value=acc checked><span class=a>Keep note</span></label>"
               f"<label><input type=radio name='d_{u.id}' value=rej><span class=r>Dismiss</span></label></div>")
        if not can_join and ctx:
            extra = "<div class=note>The importer cannot find the spot with certainty, so this one needs doing by hand in the chapter.</div>"
    elif u.cls == "flag" and u.sub == "nomatch":
        who = re.match(r"\s*<!--\s*CHANGE not applied \(no matching paragraph\)\s*--\s*(.*?)\s+(\d{4}-\d\d-\d\d)T([\d:]{5})", u.new)
        by = f"{who.group(1)}, {who.group(2)} {who.group(3)}" if who else "the editor"
        body = (f"<div class=meta>{_tag(u)}<b>Tracked insertion</b> by {_esc(S, by)} that could not be placed. Write it in where it belongs, or leave the note.</div>"
                f"<div class=hw><textarea name='t_{u.id}' rows=5>{_esc(S, u.text)}</textarea>"
                f"<label>Put it here:</label>{_place_select(S, P, u, '— in place of this note —')}</div>")
        seg = (f"<div class=seg><label><input type=radio name='d_{u.id}' value=txt><span class=k>Insert this text</span></label>"
               f"<label><input type=radio name='d_{u.id}' value=acc checked><span class=a>Keep note</span></label>"
               f"<label><input type=radio name='d_{u.id}' value=rej><span class=r>Dismiss</span></label></div>")
    elif u.cls == "flag":
        head, rest = _clip(re.sub(r"\s+", " ", re.sub(r"^<!--\s*|\s*-->\s*$", "", u.new)), 260)
        body = f"<div class=snip>{_esc(S, head)}{'…' if rest else ''}</div>" + (
            f"<details><summary>whole note</summary><div class=snip style='white-space:pre-wrap'>{_esc(S, u.new)}</div></details>" if rest else "")
    elif u.kind == "insert":
        head, rest = _clip(u.new, 700)
        label = "New footnote" if u.cls == "footnote" else "New paragraph"
        body = (f"<div class=meta>{_tag(u)}{label}</div><div class=snip><ins>{_esc(S, head)}</ins>"
                + (f"<details><summary>rest of the paragraph</summary><ins>{_esc(S, rest)}</ins></details>" if rest else "") + "</div>")
        if u.note:
            body += f"<div class=note>{_esc(S, u.note)}</div>"
        if u.misplaced:
            extra = (f"<div class=warnbox>The importer could not tell where this paragraph belongs and put it at the end. Choose its place.</div>"
                     f"<div class=hw>{_place_select(S, P, u, '— choose where it goes —')}</div>")
        if u.cls == "para":
            extra += f"<details class=ed><summary>edit the paragraph</summary><textarea name='t_{u.id}' rows=6>{_esc(S, u.new)}</textarea></details>"
    else:
        head, rest = _clip(u.old, 700)
        body = (f"<div class=meta>{_tag(u)}Paragraph removed</div><div class=snip><del>{_esc(S, head)}</del>"
                + (f"<details><summary>rest</summary><del>{_esc(S, rest)}</del></details>" if rest else "") + "</div>")
    return f"<div class=u id='{u.id}'><div>{body}{extra}</div>{seg}</div>"


def _units_html(S, P, can_join: dict | None = None) -> str:
    can_join = can_join or {}
    vis = [u for u in P.units if not u.drop]
    texty = lambda u: u.kind == "edit" and u.cls in ("text", "footnote", "heading")  # noqa: E731
    secs = [("trk", "Tracked changes", lambda u: texty(u) and u.prov != "untracked", True),
            ("unt", "Edits made without Track Changes", lambda u: texty(u) and u.prov == "untracked", True),
            ("para", "Paragraphs added or removed", lambda u: u.kind in ("insert", "delete") and u.cls in ("para", "footnote", "heading", "text"), False),
            ("comment", "Comments", lambda u: u.cls == "comment", False),
            ("flag", "Left for you to do by hand", lambda u: u.cls == "flag", False)]
    out = []
    for key, title, pick, grouped in secs:
        us = [u for u in vis if pick(u)]
        if not us:
            continue
        sub = {"unt": "<p class=by style='max-width:900px;margin:2px 0 0'>These were typed into the Word file without Track Changes, so they carry no author or date. They start accepted; look them over.</p>"}.get(key, "")
        out.append(f"<div class=usec data-sec='{key}'><h2>{title} ({len(us)})</h2><span class=sp></span>"
                   f"<button type=button class=alt data-all=acc>Accept all</button><button type=button class=alt data-all=rej>Reject all</button></div>{sub}"
                   f"<div data-sec-body='{key}'>")
        last = None
        for u in us:
            if grouped and u.block != last:
                out.append(f"<div class=upara>{_esc(S, u.where)}</div>")
                last = u.block
            out.append(_unit_card(S, P, u, can_join.get(u.id, False)))
        out.append("</div>")
    return "".join(out)


REVIEW_JS = """<script>(function(){const f=document.getElementById('rv'),cards=[...f.querySelectorAll('.u')];
const cnt=document.getElementById('cnt'),tot=document.getElementById('tot'),btn=document.getElementById('applybtn');
function upd(){let a=0;cards.forEach(c=>{const r=c.querySelector('input[value=rej]').checked;c.classList.toggle('rej',r);if(!r)a++});
cnt.textContent=a;tot.textContent=cards.length;btn.textContent='Apply '+a+' of '+cards.length;f.dataset.acc=a}
f.addEventListener('change',upd);
function setAll(scope,v){scope.querySelectorAll('.u input[value='+v+']').forEach(i=>i.checked=true);upd()}
document.querySelectorAll('[data-all]').forEach(b=>b.onclick=()=>{const sec=b.closest('.usec').dataset.sec;setAll(f.querySelector('[data-sec-body='+sec+']'),b.dataset.all)});
document.getElementById('allacc').onclick=()=>setAll(f,'acc');document.getElementById('allrej').onclick=()=>setAll(f,'rej');
f.addEventListener('submit',e=>{const a=+f.dataset.acc;e.preventDefault();ask2(f,'Apply '+a+' accepted change'+(a==1?'':'s')+' and leave '+(cards.length-a)+' out? The old text is saved first.')});
upd()})();</script>"""


def can_later(u) -> bool:
    """An edit inside one paragraph or note can be left for later: it goes into the chapter as a suggestion."""
    import critic as CR
    return u.kind == "edit" and u.cls in ("text", "footnote", "heading") and not u.drop and CR.can_markup(u.old, u.new)


def returned_by(root: Path, e: dict) -> str:
    """Whose file came back: the name given at import, else the chapter's authors."""
    if e.get("who"):
        return e["who"]
    try:
        import volmeta as VM
        au = [a["name"] for a in VM.read_chapter(root, e["chapter"]).get("authors") or [] if a.get("name")]
    except Exception:
        au = []
    return " & ".join(au) if au else "Author"


def _inline_review(S, v, root, e, P, before_t, after_t, chips, warn, conflict_box, stale, git_on, tail) -> bytes:
    """The review page in the Changes layout: every change is marked in the text with its own Accept / Reject."""
    import reader as RD
    q = "?v=" + S.e(v["name"])
    eid = e["id"]
    cid = e["chapter"]
    inline = ("text", "footnote", "heading", "para", "comment")
    units = {u.id: {"prov": u.prov, "note": u.note, "kind": u.kind, "later": can_later(u),
                    "new": u.new if (u.kind in ("edit", "insert") and u.cls in ("text", "footnote", "heading", "para")) else ""}
             for u in P.units if not u.drop and u.cls in inline}
    hand = [u for u in P.units if not u.drop and u.cls == "flag"]
    cj = _can_join(P)
    cards = "".join(_unit_card(S, P, u, cj.get(u.id, False)) for u in hand)
    panel = (f"<h1 style='font-size:22px;margin:10px 0 2px'>{S.e(e['file'])} → {S.e(cid)}</h1><div class=stats>{chips}</div>{warn}{conflict_box}"
             "<p style='font:14px system-ui;color:#5B636B;margin:4px 0'>Each change is marked in the text where it stands: green is what is added, struck-through red what goes. "
             "<b>Accept</b> takes it, <b>Reject</b> keeps your text; nothing is written until you press Apply, and the old text is saved first.</p>"
             + (f"<details open><summary>Left for you to do by hand ({len(hand)})</summary>{cards}</details>" if hand else "")
             + f"<details><summary>What the importer reported</summary><pre style='white-space:pre-wrap;font:12px ui-monospace,monospace'>{S.e(tail)}</pre></details>"
             f"<p style='font:14px system-ui'><a href='/import/review/{eid}{q}&view=cards'>Show the changes as a list of cards instead</a> · "
             f"<a href='/import{q}'>← Import</a></p>"
             f"<p style='font:14px system-ui'><button type=submit formaction='/import/discard{q}' formnovalidate style='font:14px system-ui'>Discard this import</button></p>")
    cfg = {"token": S.TOKEN, "v": v["name"],
           "review": {"eid": eid, "n": len(P.units), "git": git_on, "stale": stale, "units": units, "panel": panel, "css": UCSS,
                      "action": f"/import/apply{q}"}}
    h = RD.render_changes(root, cid, before_t, after_t, label="Import review", env=S.tool_env(root),
                          back=(f"/import{q}", "Import"), cfg=cfg, plan=P)
    return h.encode("utf-8")


def review_page(S, v, eid: str, view: str = "") -> tuple[int, bytes]:
    root = Path(v["path"])
    e = entry(root, eid)
    if not e:
        return 404, page(S, v, "Import", "<h1>No such import</h1>")
    q = "?v=" + S.e(v["name"])
    cid = e["chapter"]
    chapter = P.chapter_file(root, cid)
    reviewed = root / e["dir"] / "reviewed.md"
    job = X.JOBS.get(e.get("job", ""))
    head = f"<h1>{S.e(e['file'])} → {S.e(cid)}</h1>"
    back = f"<p><a href='/import{q}'>← Import</a></p>"
    if e["state"] == "running":
        if job and job["status"] == "running":
            return 200, page(S, v, "Import", head + "<meta http-equiv=refresh content=2>" + "<p class=sub>Merging the returned file… <a href='/job/" + e["job"] + q + "'>live log</a></p>" + back)
        ok = bool(job) and job["status"] == "done" and reviewed.exists()
        if not job and reviewed.exists():
            ok = True                                    # the app was restarted after the run finished
        e["state"] = "ready" if ok else "failed"
        update(root, eid, state=e["state"])
        if not ok and job:
            update(root, eid, tail="\n".join(job["lines"][-25:]))
    if e["state"] == "failed":
        tail = e.get("tail") or (("\n".join(job["lines"][-25:])) if job else "(no log)")
        return 200, page(S, v, "Import", head + f"<p class=warn>The import stopped before it finished. Nothing was changed.</p><pre class=log>{S.e(tail)}</pre>{back}")
    if e["state"] in ("discarded",):
        return 200, page(S, v, "Import", head + "<p>This import was discarded; the chapter was not changed.</p>" + back)
    cur_hash = md5(chapter) if chapter.exists() else ""
    tail = "\n".join((job["lines"] if job else [])[-30:]) or e.get("tail", "")
    if e["state"] == "applied":
        can_undo = cur_hash == e.get("applied_md5")
        git_line = (f"<p class=ok>Committed to Git ({S.e(e['commit'])}): <span class=mono>{S.e(e.get('commit_msg', ''))}</span></p>" if e.get("commit")
                    else (f"<p class=by>Not committed to Git: {S.e(e['commit_note'])}</p>" if e.get("commit_note") else ""))
        counts = (f"{e['accepted']} change(s) accepted, {e['rejected']} left out. " if "accepted" in e else "")
        if e.get("later"):
            counts += (f"{e['later']} kept in the chapter as suggestions from {S.e(returned_by(root, e))}: decide them in the Text view "
                       f"(<a href='/read/{S.e(cid)}{q}'>open the chapter</a>). ")
        nxt = (f"<p class=ok>Applied. {counts}The chapter before the import is saved as <span class=mono>{S.e(e['dir'])}/before.md</span>.</p>{git_line}"
               "<h2>Next</h2><div class=row>"
               f"<form method=post action='/bib/relink{q}' style='margin:0'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=chapter value='{S.e(cid)}'><button class=alt name=mode value=dry>Check citations (dry run)</button></form>"
               f"<form method=post action='/import/baseline{q}' style='margin:0'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=chapter value='{S.e(cid)}'><button class=alt>Record the chapter as it is now</button></form>"
               f"<a href='/read/{S.e(cid)}{q}' target=_blank>Read the chapter</a>"
               f"<a href='/changes/{S.e(cid)}?since=baseline&v={S.e(v['name'])}'>chapter changes since the last recorded version</a>"
               f"<a href='/bib{q}'>Bibliography</a><a href='/{q}'>Dashboard (to sync)</a></div>"
               + (f"<form method=post action='/import/undo{q}' onsubmit=\"return ask2(this,'Put the chapter back as it was before this import?')\" style='margin-top:18px'>"
                  f"<input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=id value='{eid}'><button class=alt>Undo this import</button></form>"
                  if can_undo else "<p class=by>Undo is no longer offered: the chapter has been edited since. Git has its history.</p>"))
        return 200, page(S, v, "Import", head + nxt + back)
    # ready for review
    before_t, after_t = _read(chapter), _read(reviewed)
    PL = _plan(root, e, before_t, after_t)
    cnt = _counts(after_t, before_t)
    stale = cur_hash != e["base_md5"]
    n_notes = sum(1 for u in PL.units if u.cls == "flag" and u.kind == "insert" and not u.drop and u.new.lstrip().startswith("<!-- CHANGE"))
    n_unt = sum(1 for u in PL.units if u.prov == "untracked" and not u.drop)
    chips = (f"<span class=b>{cnt['comments']} comment thread(s) added</span>"
             + (f"<span class='b'>{n_unt} made without Track Changes</span>" if n_unt else "") +
             f"<span class='b{' hot' if n_notes else ''}'>{n_notes} note(s) to deal with by hand</span>"
             f"<span class='b{' hot' if cnt['conflicts'] else ''}'>{cnt['conflicts']} conflict(s)</span>"
             + ("<span class='b hot'>unplaced comments section added</span>" if cnt["unplaced"] else ""))
    warn = ("<p class=warn>The chapter was edited after this import was run, so applying it could overwrite those edits. "
            f"<a href='/import{q}'>Run the import again</a> from the Import page.</p>") if stale else ""
    conflict_box = ("<label style='display:block;margin:8px 0'><input type=checkbox name=ack value=1> I know the result still holds <span class=mono>&lt;&lt;&lt;&lt;&lt;&lt;&lt;</span> conflict markers to resolve by hand</label>" if cnt["conflicts"] else "")
    if not PL.units:
        return 200, page(S, v, "Import", head + f"<div class=stats>{chips}</div><p>The merged file does not differ from the chapter, so there is nothing to apply.</p>"
                         f"<form method=post action='/import/discard{q}'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=id value='{eid}'><button class=alt>Close this import</button></form>" + back)
    git_on = (root / ".git").exists()
    if view != "cards":
        try:
            return 200, _inline_review(S, v, root, e, PL, before_t, after_t, chips, warn, conflict_box, stale, git_on, tail)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as ex:       # fall back to the list of cards
            warn += f"<p class=by>The in-text view could not be drawn ({S.e(str(ex)[-200:])}); here is the list of cards.</p>"
    body = (head + f"<style>{UCSS}</style><div class=stats>{chips}</div>{warn}"
            "<p class=by style='max-width:900px'>Each card is one change. <b>Accept</b> puts it into the chapter, <b>Reject</b> leaves your text as it is; nothing is written until you press Apply, "
            "and the old text is saved first. Struck-through text is in your chapter now, green text is what it becomes.</p>"
            f"<form id=rv method=post action='/import/apply{q}'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=id value='{eid}'><input type=hidden name=n value='{len(PL.units)}'>"
            f"<div class=rvbar><span><b id=cnt>0</b> of <span id=tot>0</span> accepted</span>"
            "<button type=button class=alt id=allacc>Accept all</button><button type=button class=alt id=allrej>Reject all</button><span class=sp></span>"
            + (f"<label style='font-size:14px'><input type=checkbox name=commit value=1 checked> commit to Git</label>" if git_on else "")
            + f"<button id=applybtn{' disabled' if stale else ''}>Apply</button></div>"
            f"{conflict_box}{_units_html(S, PL, _can_join(PL))}</form>{REVIEW_JS}"
            f"<p style='margin-top:22px'><a href='/import/changes/{eid}{q}' target=_blank>Open the whole file side by side (read-only)</a> · "
            f"<a href='/read/{S.e(cid)}{q}' target=_blank>Read the current chapter</a></p>"
            f"<details class=log><summary>What the importer reported</summary><pre class=log>{S.e(tail)}</pre></details>"
            f"<form method=post action='/import/discard{q}' style='margin-top:6px'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=id value='{eid}'><button class=alt>Discard this import</button></form>"
            + back)
    return 200, page(S, v, "Import", body)


def changes_view(S, v, eid: str) -> tuple[int, bytes]:
    import reader as RD
    root = Path(v["path"])
    e = entry(root, eid)
    if not e or not (root / e["dir"] / "reviewed.md").exists():
        return 404, S.page("Not found", "<h1>No such import</h1>")
    q = "?v=" + S.e(v["name"])
    try:
        h = RD.render_changes(root, e["chapter"], _read(P.chapter_file(root, e['chapter'])), _read(root / e["dir"] / "reviewed.md"),
                              label="What the import would change", env=S.tool_env(root), back=(f"/import/review/{eid}{q}", "Review"),
                              cfg={"token": S.TOKEN, "v": v["name"]})
    except (RuntimeError, OSError) as ex:
        return 200, S.page("Changes", f"<h1>No comparison available</h1><p class=err>{S.e(str(ex)[-400:])}</p>")
    return 200, h.encode("utf-8")


def _commit(root: Path, paths: list[str], msg: str) -> tuple[str, str]:
    """Commit just these paths. Returns (short sha, "") or ("", why not)."""
    import volume as V
    if not (root / ".git").exists():
        return "", "this folder is not a Git repository"
    r = V.git(["add", "--"] + paths, root)
    if r.returncode:
        return "", (r.stderr or r.stdout).strip()[-300:]
    r = V.git(["commit", "-m", msg, "--"] + paths, root)
    if r.returncode:
        out = (r.stderr or r.stdout).strip()
        return "", "nothing to commit" if "nothing to commit" in out or "no changes" in out else out[-300:]
    return V.git(["rev-parse", "--short", "HEAD"], root).stdout.strip(), ""


def apply_import(S, v, form) -> bytes:
    root = Path(v["path"])
    eid = (form.get("id") or [""])[0]
    e = entry(root, eid)
    if not e or e["state"] != "ready":
        return page(S, v, "Import", "<h1>This import cannot be applied</h1>")
    chapter = P.chapter_file(root, e['chapter'])
    reviewed = root / e["dir"] / "reviewed.md"
    if md5(chapter) != e["base_md5"]:
        return page(S, v, "Import", "<h1>Not applied</h1><p class=warn>The chapter was edited after the import ran. Run the import again.</p>")
    before_t, after_t = _read(chapter), _read(reviewed)
    plan = _plan(root, e, before_t, after_t)
    if str(len(plan.units)) != (form.get("n") or [""])[0]:
        return page(S, v, "Import", "<h1>Not applied</h1><p class=warn>The list of changes no longer matches this page. Reload the review page and try again.</p>")
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    accept, override, at, joins = {}, {}, {}, []
    import critic as CR
    who, day, n_later = returned_by(root, e), time.strftime("%Y-%m-%d", time.localtime(e.get("ts") or time.time())), 0
    for u in plan.units:
        d = g(f"d_{u.id}") or "acc"
        if d == "later" and can_later(u):          # left for later: in the chapter as a suggestion, signed by the author
            t = g(f"t_{u.id}").replace("\r\n", "\n").strip("\n")
            override[u.id] = CR.markup(u.old, t if t.strip() else u.new, who, day)
            accept[u.id] = True
            n_later += 1
            continue
        accept[u.id] = d != "rej" and not u.drop
        t = g(f"t_{u.id}").replace("\r\n", "\n").strip("\n")
        if u.cls == "flag" and u.sub == "nomatch":
            if d == "txt" and t.strip():
                override[u.id] = t
                accept[u.id] = True
            elif d == "txt":
                accept[u.id] = True                      # nothing typed: keep the note
        elif u.cls == "flag" and u.sub == "join" and d == "txt":
            accept[u.id] = False
            joins.append(RU.join_ctx(u.new))
        elif u.kind in ("edit", "insert") and u.cls in ("text", "footnote", "heading", "para") and t.strip() and t != u.new.strip("\n"):
            override[u.id] = t
        a_ = g(f"at_{u.id}")
        if a_.isdigit() and u.kind == "insert" and u.cls in ("para", "flag"):
            if u.cls == "para" or (u.sub == "nomatch" and u.id in override):
                at[u.id] = int(a_)
    text = RU.compose(plan, accept, override, at)
    n_joined = 0
    for ctx in joins:
        text, ok = RU.join_after(text, ctx)
        n_joined += ok
    shown = [u for u in plan.units if not u.drop]
    n_acc = sum(1 for u in shown if accept[u.id]) + n_joined
    n_rej = sum(1 for u in shown if not accept[u.id] and not (u.sub == "join" and g(f"d_{u.id}") == "txt"))
    n_edit = len(override) - n_later
    n_acc -= n_later
    (root / e["dir"] / "before.md").write_bytes(chapter.read_bytes())
    UN.write(root, chapter, text.encode("utf-8"), f"took in the returned Word file {e['file']}", e["chapter"])
    kw = dict(state="applied", applied_md5=md5(chapter), applied_ts=time.time(), accepted=n_acc, rejected=n_rej, later=n_later)
    if form.get("commit"):
        n_unt = sum(1 for u in shown if u.prov == "untracked" and accept[u.id])
        msg = f"Import {e['file']}: {e['chapter']} ({n_acc} accepted, {n_rej} left out" + (f", {n_later} kept as suggestions" if n_later else "") + ")"
        if n_unt or n_edit:
            msg += f"\n\n{n_unt} edit(s) made without Track Changes accepted; {n_edit} proposed text(s) changed by hand during review."
        left = [u.where or u.cls for u in shown if not accept[u.id] and not (u.sub == "join" and g(f"d_{u.id}") == "txt")][:15]
        full = msg + ("\n\nLeft out:\n" + "\n".join("- " + w for w in left) if left else "")
        sha, why = _commit(root, [P.chapter_rel(root, e['chapter'])], full)
        kw.update(commit=sha, commit_msg=msg.split("\n")[0]) if sha else kw.update(commit_note=why)
    update(root, eid, **kw)
    return review_page(S, v, eid)[1]


def discard_import(S, v, form) -> bytes:
    root = Path(v["path"])
    eid = (form.get("id") or [""])[0]
    if entry(root, eid):
        update(root, eid, state="discarded")
    return page(S, v, "Import", f"<h1>Discarded</h1><p>The chapter was not changed.</p><p><a href='/import?v={S.e(v['name'])}'>← Import</a></p>")


def dismiss(S, v, form) -> dict:
    """The Overview's "No longer needed": set aside the returned files of a chapter still waiting to be brought in
    (marked discarded, the files are kept); with undo=1 the same ids come back as ready."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    if g("undo") == "1":
        ids = [i for i in g("ids").split(",") if i]
        for i in ids:
            e = entry(root, i)
            if e and e["state"] == "discarded":
                update(root, i, state="ready")
        return {"ok": True}
    ids = [e["id"] for e in load_log(root) if e.get("chapter") == g("chapter") and e.get("state") == "ready"]
    for i in ids:
        update(root, i, state="discarded")
    return {"ok": True, "ids": ids}


def undo_import(S, v, form) -> bytes:
    root = Path(v["path"])
    eid = (form.get("id") or [""])[0]
    e = entry(root, eid)
    if not e or e["state"] != "applied":
        return page(S, v, "Import", "<h1>Nothing to undo</h1>")
    chapter = P.chapter_file(root, e['chapter'])
    before = root / e["dir"] / "before.md"
    if md5(chapter) != e.get("applied_md5") or not before.exists():
        return page(S, v, "Import", "<h1>Not undone</h1><p class=warn>The chapter was edited after the import, so it is not put back automatically. Git has its history.</p>")
    UN.write(root, chapter, before.read_bytes(), f"undo: took in the returned Word file {e['file']}", e["chapter"])
    update(root, eid, state="undone")
    note = ""
    if e.get("commit"):
        sha, why = _commit(root, [P.chapter_rel(root, e['chapter'])], f"Undo import {e['file']}: {e['chapter']}")
        note = f"<p class=ok>The undo is committed to Git too ({S.e(sha)}).</p>" if sha else f"<p class=by>Not committed to Git: {S.e(why)}</p>"
    return page(S, v, "Import", f"<h1>Undone</h1><p class=ok>{S.e(e['chapter'])} is back as it was before the import.</p>{note}<p><a href='/import?v={S.e(v['name'])}'>← Import</a></p>")


def reset_baseline(S, v, form) -> tuple[int, bytes]:
    root = Path(v["path"])
    cid = (form.get("chapter") or [""])[0]
    if not S.ID_RE.match(cid) or not (P.chapter_file(root, cid)).exists():
        return 400, page(S, v, "Import", "<h1>Unknown chapter</h1>")
    jid = X.start_job(f"Record the chapter as it is now — {cid}", [sys.executable, "scripts/roundtrip/set_baseline.py", "--id", cid], root, S.tool_env(root),
                      back=(f"/import?v={v['name']}", "Import"))
    return 303, f"/job/{jid}?v={v['name']}".encode()
