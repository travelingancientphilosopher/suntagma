"""layout.py --- Layout mode: how a chapter comes out as a PDF or a Word file, with the PDF beside the settings.

Left: the output (PDF or Word), who it is for, the citation style and a few switches, and the Export buttons. Right:
the chapter's last PDF (a fresh one is one click away; any PDF export refreshes it). The builds are the project's own
make targets, run as jobs (exports.py), so the app and the command line always give the same files:

  PDF                         make chapter-pdf
  Word, for the press         pandoc with commentmode=clean (no comments at all) -> build/docx/<id>-clean.docx
  Word, for the author        make chapter-docx-author      (comments marked REVIEW-AUTHOR become Word comments)
  Word, for co-editors        make chapter-docx-internal    (every comment)
  Word, author, with changes  make chapter-docx-tracked     (your edits since the baseline as tracked changes)

A PDF can also be set on another page size, at another text size, or with the reference list as one list or left
out: then the app writes a copy of the house style's PDF settings with those changes (build/layout/) and runs pandoc
itself, as the Makefile would. The house style in style/ is not changed.

Routes (server.py):  GET /layout/<id>   GET /layout/state?chapter=   POST /layout/run   POST /layout/open
"""
from __future__ import annotations

import json
import time
import re
from pathlib import Path

import exports as X
import paths as P

WORD = {
    "press": ("The press", "Clean text, no comments"),
    "author": ("The author", "Your comments to the author, as Word comments"),
    "editors": ("Co-editors", "All comments, editors’ notes included"),
}
# Only an edited volume tells comments for the author from the editors' own: a paper's are yours, and a translated
# volume's are the translators' (so "with comments" is all of them, the internal build)
WORD_PAPER = {"press": WORD["press"], "editors": ("Yourself (the author)", "The text with your comments, as Word comments")}
WORD_FACING = {"press": WORD["press"], "editors": ("With comments", "Every comment, as Word comments")}


def _out(cid: str, fmt: str, aud: str, tracked: bool) -> str:
    if fmt == "pdf":
        return f"build/pdf/{cid}.pdf"
    if aud == "press":
        return f"build/docx/{cid}-clean.docx"
    if aud == "author" and tracked:
        return f"build/docx/{cid}-tracked.docx"
    return f"build/docx/{cid}-{'internal' if aud == 'editors' else 'author'}.docx"


# page sizes: (label, LaTeX geometry; None = the house style's own)
PAPER = {
    "": ("As the house style", None),
    "a4": ("A4 (210 × 297 mm)", "paperwidth=210mm,paperheight=297mm,top=2.7cm,bottom=2.7cm,left=3.5cm,right=3.5cm"),
    "letter": ("US Letter (8.5 × 11 in)", "paperwidth=8.5in,paperheight=11in,top=2.6cm,bottom=2.6cm,left=3.4cm,right=3.4cm"),
    "royal": ("Royal octavo (156 × 234 mm)", "paperwidth=156mm,paperheight=234mm,top=2.2cm,bottom=2.4cm,inner=2.2cm,outer=1.9cm"),
    "demy": ("Demy octavo (138 × 216 mm)", "paperwidth=138mm,paperheight=216mm,top=2cm,bottom=2.2cm,inner=2cm,outer=1.7cm"),
    "b5": ("B5 (176 × 250 mm)", "paperwidth=176mm,paperheight=250mm,top=2.3cm,bottom=2.5cm,inner=2.4cm,outer=2cm"),
}
SIZES = {"": "As the house style", "10pt": "10 pt", "11pt": "11 pt", "12pt": "12 pt"}
BIBS = {"": "Grouped as in the chapter", "one": "One combined list", "none": "No bibliography"}
BIB_SAY = {"one": "references in one list", "none": "no bibliography"}      # in the name of an export and on the closed Text group


BIB_HELP = ("<p><b>Grouped as in the {0}</b>: the reference list as you set it up, with its sections if it has them (Primary Sources, Secondary Literature…).</p>"
            "<p><b>One combined list</b>: those sections are put together in one alphabetical list.</p>"
            "<p><b>No bibliography</b>: the list is left out; the citations in the text stay.</p>"
            "<p>Only this PDF changes, not the {0}. With a single list, the first two give the same.</p>")


def _bib_options(S, paper: bool) -> str:
    names = {**BIBS, **({"": "Grouped as in the paper"} if paper else {})}
    say = {k: f' data-say="{x[0].upper() + x[1:]}"' for k, x in BIB_SAY.items()}
    return "".join(f"<option value='{k}'{say.get(k, '')}>{S.e(x)}</option>" for k, x in names.items())


def bib_mode(text: str, mode: str) -> str:
    """The chapter's reference list as one list (the keyword sections of the house style merged), or left out."""
    import re
    if mode not in ("one", "none"):
        return text
    lines = text.split("\n")
    head = re.compile(r"^#{1,6}\s")
    main = re.compile(r"^#{1,6}\s+(bibliography|references|works cited|literature)\b", re.I)
    out, i, placed = [], 0, False
    while i < len(lines):
        m = re.match(r"^(:{3,})\s*\{#refs([_-][\w-]+)?\b", lines[i])
        if not m:
            out.append(lines[i]); i += 1
            continue
        while out and (not out[-1].strip() or (head.match(out[-1]) and not main.match(out[-1]))):
            out.pop()                                   # the section's own heading ("Primary sources") and blank lines
        i += 1
        while i < len(lines) and not re.match("^" + m.group(1) + r"\s*$", lines[i]):
            i += 1
        i += 1
        if mode == "one" and not placed:
            out += ["", "::: {#refs}", ":::", ""]
        placed = True
    if mode == "none":                                  # the main heading, now with nothing under it
        k = 0
        while k < len(out):
            if main.match(out[k]):
                j = k + 1
                while j < len(out) and not out[j].strip():
                    j += 1
                if j >= len(out) or head.match(out[j]):
                    del out[k:j]
                    continue
            k += 1
    return "\n".join(out)


def _custom_pdf(root: Path, cid: str, csl: str, noabstract: bool, paper: str, size: str, bib: str) -> list[str]:
    """pandoc with a copy of the house style's PDF settings, changed (build/layout/)."""
    import re
    d = root / "build" / "layout"
    d.mkdir(parents=True, exist_ok=True)
    import templates as TP
    tpl = TP.with_page(root, TP.defaults_dir(root, cid) or "style/defaults")
    src = (root / tpl / "pdf.yaml").read_text(encoding="utf-8")
    if size:
        src = re.sub(r"(?m)^(\s+)fontsize:.*$", lambda m: m.group(1) + "fontsize: " + size, src) if re.search(r"(?m)^\s+fontsize:", src) else src.replace("variables:\n", "variables:\n  fontsize: " + size + "\n", 1)
    if csl:
        src = re.sub(r"(?m)^csl:.*$", "csl: " + csl, src)
    (d / f"{cid}-pdf.yaml").write_text(src, encoding="utf-8")
    cmd = ["pandoc"]
    if bib:
        (d / f"{cid}.md").write_text(bib_mode(P.chapter_file(root, cid).read_text(encoding="utf-8"), bib), encoding="utf-8")
        cmd += [f"build/layout/{cid}.md", "--resource-path", ".:" + P.chapters_rel(root)]
    else:
        cmd += [P.chapter_rel(root, cid)]
    cmd += ["--defaults", f"build/layout/{cid}-pdf.yaml"]
    geo = PAPER.get(paper, ("", None))[1]
    if geo:
        (d / f"{cid}-page.tex").write_text("\\geometry{" + geo + "}\n", encoding="utf-8")
        cmd += ["-H", f"build/layout/{cid}-page.tex"]
    if bib == "none":                                   # without this, citeproc puts the list at the end of a text that has no place for it
        cmd += ["-M", "suppress-bibliography=true"]
    if noabstract:
        cmd += ["-M", "noabstract=true"]
    (root / "build" / "pdf").mkdir(parents=True, exist_ok=True)
    return cmd + ["-o", f"build/pdf/{cid}.pdf"]


def command(root: Path, cid: str, fmt: str, aud: str, tracked: bool, csl: str, noabstract: bool,
            paper: str = "", size: str = "", bib: str = "") -> tuple[list[str], str, str]:
    """(command, output path, title) for one export. Raises ValueError for a combination that does not exist."""
    if fmt not in ("pdf", "docx") or aud not in WORD or paper not in PAPER or size not in SIZES or bib not in BIBS:
        raise ValueError("unknown export")
    out = _out(cid, fmt, aud, tracked)
    if fmt == "pdf" and (paper or size or bib) and (root / "style" / "defaults" / "pdf.yaml").exists():
        bits = [PAPER[paper][0].split(" (")[0] if paper else "", SIZES[size] if size else "", BIB_SAY.get(bib, "")]
        return _custom_pdf(root, cid, csl, noabstract, paper, size, bib), out, "PDF (" + ", ".join(b for b in bits if b) + f") — {cid}"
    import templates as TP
    tpl = TP.defaults_dir(root, cid, csl)                     # a PDF or Word template chosen for the volume or the chapter
    if fmt == "docx" and aud == "press":                      # no make target: the same pandoc call the others make
        import critic as C
        defaults = TP.with_page(root, tpl or "style/defaults") + "/docx.yaml"
        src, text = [P.chapter_rel(root, cid)], P.chapter_file(root, cid).read_text(encoding="utf-8")
        if C.NOTE.search(text):                               # {>>comment<<}: a project's own filters make a Word comment of it, in any mode
            (root / "build" / "layout").mkdir(parents=True, exist_ok=True)
            (root / "build" / "layout" / f"{cid}-clean.md").write_text(C.NOTE.sub("", text), encoding="utf-8")
            src = [f"build/layout/{cid}-clean.md", "--resource-path", ".:" + P.chapters_rel(root)]
        cmd = ["pandoc", *src, "--defaults", defaults, "-M", "commentmode=clean"]
        if csl:
            cmd += ["--csl", csl]
        if noabstract:
            cmd += ["-M", "noabstract=true"]
        (root / "build" / "docx").mkdir(parents=True, exist_ok=True)
        return cmd + ["-o", out], out, f"Word file for the press — {cid}"
    target = "chapter-pdf" if fmt == "pdf" else ("chapter-docx-tracked" if aud == "author" and tracked else
                                                  "chapter-docx-author" if aud == "author" else "chapter-docx-internal")
    cmd = ["make", target, f"CHAPTER={cid}"] + ([f"CSLFILE={csl}"] if csl else []) + (["NOABSTRACT=1"] if noabstract else [])
    if tpl:
        cmd.append(f"DEFAULTS_DIR={tpl}")
    title = ("PDF" if fmt == "pdf" else f"Word file for {WORD[aud][0].lower()}" if aud != "editors" or not (P.is_paper(root) or P.is_facing(root)) else "Word file with comments" + (" with tracked changes" if aud == "author" and tracked else "")) + f" — {cid}"
    return cmd, out, title


def volume_clean(root: Path, csl: str = "", noabstract: bool = False) -> tuple[list[str], str]:
    """(command, output) for the whole volume as a Word file for the press: no comments of any kind."""
    import engine as E
    import templates as TP
    out = "build/docx/volume-clean.docx"
    defaults = TP.with_page(root, TP.defaults_dir(root, "", csl) or "style/defaults")
    # always the app's own script, also for a project with its own scripts/ (which may be older than this one)
    return (["python3", str(E.ENGINE / "scripts" / "export" / "volume_clean.py"), "--defaults", defaults, "--out", out]
            + (["--csl", csl] if csl else []) + (["--no-abstract"] if noabstract else [])), out


def plan(S, root: Path, cid: str, fmt: str, aud: str, form: dict, since: str = "") -> tuple[list[str], str, str, dict | None]:
    """(command, output, title, compare) for one chapter with the screen's options (form), for Save and for the Send panel.
    With `since`, a Word file with tracked changes: the command makes two files, and `compare` is what the page needs to
    make the output from them (tracked.compare). ValueError or LookupError when it cannot be made."""
    import exportfmt as EF
    import templates as TP
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    csl, noabs = g("csl"), g("noabstract") == "1"
    if csl and csl not in {c["file"] for c in X._styles(S, root)["styles"] if c["class"] == "in-text"}:
        raise ValueError("unknown citation style")
    if fmt in EF.FORMATS:                                         # .odt, EPUB, web page, LaTeX, JATS, Markdown
        try:
            o = json.loads(g("opts") or "{}")
        except ValueError:
            o = {}
        return (*EF.command(root, cid, fmt, o if isinstance(o, dict) else {}, csl, noabs, TP.defaults_dir(root, cid, csl)), None)
    if fmt == "docx" and since:
        import tracked as TK
        mode = {"editors": "internal", "author": "author"}.get(aud, "clean")
        return TK.prepare(root, cid, since, mode, csl, noabs), TK.files(cid)["out"], f"Word file with tracked changes — {cid}", TK.compare(cid)
    one = fmt == "pdf"                                            # these three are the PDF's own
    return (*command(root, cid, fmt, aud, False, csl, noabs, g("paper") if one else "", g("size") if one else "", g("bib") if one else ""), None)


def state(S, v: dict, q: dict) -> dict:
    root = Path(v["path"])
    cid = (q.get("chapter") or [""])[0]
    if cid == "@book":                                        # a facing translation: the book, a part, or some sections
        import facinglayout as FL
        return FL.state(S, v, q)
    if not S.ID_RE.match(cid) or not P.chapter_file(root, cid).exists():
        return {"ok": False, "error": "no such chapter"}
    src = P.chapter_file(root, cid).stat().st_mtime
    files = {}
    import exportfmt as EF
    for key, rel in (("pdf", f"build/pdf/{cid}.pdf"), ("press", f"build/docx/{cid}-clean.docx"), ("author", f"build/docx/{cid}-author.docx"),
                     ("tracked", f"build/docx/{cid}-tracked.docx"), ("editors", f"build/docx/{cid}-internal.docx"),
                     *((k, EF.output(k, cid)) for k in EF.FORMATS)):
        p = root / rel
        if p.exists():
            m = p.stat().st_mtime
            files[key] = {"path": rel, "when": time.strftime("%-d %b, %H:%M", time.localtime(m)), "stale": m < src, "t": int(m * 1000)}
            ex = root / "exports" / p.name                     # the copy to open and show in Finder
            if ex.exists() and ex.stat().st_mtime >= m - 2:
                files[key]["export"] = f"exports/{p.name}"
            if ex.exists():                                    # as it was last saved: a preview since does not change it
                t = ex.stat().st_mtime
                files[key]["saved"] = {"path": f"exports/{p.name}", "when": time.strftime("%-d %b, %H:%M", time.localtime(t)), "stale": t < src}
    jobs = [{"id": j["id"], "title": j["title"], "status": j["status"], "output": j["output"]}
            for j in X.jobs_of(root) if cid in j["title"] and j["status"] == "running"]
    return {"ok": True, "files": files, "jobs": jobs, "src": int(src), "soffice": bool(_soffice()), "recent": X.recent(root)}


def landing(S, v: dict, q: dict) -> str:
    """Where /layout (no chapter said; also the old /export) goes: the paper, the translation's book, or the chapter asked
    for, else the first one. volume=1 asks there about making the whole volume."""
    import urllib.parse as U
    root = Path(v["path"])
    keep = {k: q[k][0] for k in ("v", "volume") if q.get(k)}
    if P.is_facing(root):
        keep.pop("volume", None)
        to = "/facing-layout"
    else:
        cid = P.PAPER_ID if P.is_paper(root) else (q.get("chapter") or [""])[0]
        if not S.ID_RE.match(cid or "") or not P.chapter_file(root, cid).exists():
            import todo as TD
            cid = next((c["id"] for c in TD.report(S, root, False).get("chapters") or [] if c.get("status") != "missing"), "")
        to = f"/layout/{U.quote(cid)}" if cid else "/overview"
    return to + ("?" + U.urlencode(keep) if keep else "")


def run(S, v: dict, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    root = Path(v["path"])
    cid = g("chapter")
    if cid == "@book":
        import facinglayout as FL
        return FL.run(S, v, form)
    if g("scope") == "volume":
        if g("fmt") != "pdf" and g("aud") == "press":           # no make target: the volume without any comments
            cmd, outp = volume_clean(root, g("csl"), g("noabstract") == "1")
            return {"ok": True, "job": X.start_job("Whole volume, Word (press, no comments)", cmd, root, S.tool_env(root), output=outp, back=(f"/layout/{cid}", "Layout")), "output": outp}
        kind = {"pdf": "v-pdf", "author": "v-author", "editors": "v-internal"}[g("fmt") == "pdf" and "pdf" or g("aud") or "author"]
        label, target, _s, outp = X.KINDS[kind]
        cmd = ["make", target] + ([f"CSLFILE={g('csl')}"] if g("csl") else []) + (["NOABSTRACT=1"] if g("noabstract") else [])
        import templates as TP
        tpl = TP.defaults_dir(root, "", g("csl"))
        if tpl:
            cmd.append(f"DEFAULTS_DIR={tpl}")
        jid = X.start_job(label, cmd, root, S.tool_env(root), output=outp, back=(f"/layout/{cid}", "Layout"))
        return {"ok": True, "job": jid, "output": outp}
    if not S.ID_RE.match(cid) or not P.chapter_file(root, cid).exists():
        return {"ok": False, "error": "no such chapter"}
    since = g("since") if g("tracked") == "1" else ""
    try:
        cmd, out, title, cmp = plan(S, root, cid, g("fmt"), g("aud") or "press", form, since)
    except (ValueError, LookupError) as ex:
        return {"ok": False, "error": str(ex)}
    jid = X.start_job(title, cmd, root, S.tool_env(root), output=None if cmp else out, back=(f"/layout/{cid}", "Layout"),
                      keep=g("preview") != "1")
    return dict({"ok": True, "job": jid, "output": out}, **({"compare": cmp} if cmp else {}))


def open_file(S, v: dict, form: dict) -> dict:
    p = X.safe_build_path(Path(v["path"]), (form.get("p") or [""])[0])
    if not p:
        return {"ok": False, "error": "that file is not there (build it first)"}
    if X.open_file(p):
        return {"ok": True}
    return {"ok": False, "error": "this system has no program set up to open files (xdg-open)"}


def _soffice() -> str:
    """LibreOffice's command, where it is installed: it can turn a Word or .odt file into PDF pages to preview."""
    import shutil
    for c in ("soffice", "libreoffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        w = shutil.which(c) or (c if c.startswith("/") and Path(c).exists() else "")
        if w:
            return w
    return ""


def pages_pdf(S, v: dict, q: dict) -> dict:
    """The pages of a built Word or .odt file as a PDF (made once by LibreOffice, kept beside the build), for the preview."""
    import subprocess
    root = Path(v["path"])
    p = X.safe_build_path(root, (q.get("p") or [""])[0])
    if p and p.suffix.lower() == ".pdf" and P.is_facing(root):
        import facinglayout as FL
        return FL.spread(S, root, p)
    if not p or p.suffix.lower() not in (".docx", ".odt"):
        return {"ok": False, "error": "no such file"}
    so = _soffice()
    if not so:
        return {"ok": False, "error": "no LibreOffice"}
    out = root / "build" / "_preview"
    pdf = out / (p.stem + ".pdf")
    if not pdf.exists() or pdf.stat().st_mtime < p.stat().st_mtime:
        out.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run([so, "--headless", "--convert-to", "pdf", "--outdir", str(out), str(p)],
                           capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            pass
    if not pdf.exists():
        return {"ok": False, "error": "LibreOffice could not read it"}
    return {"ok": True, "pdf": str(pdf.relative_to(root)), "when": int(pdf.stat().st_mtime)}


def _house(root: Path) -> str:
    """A one-line summary of the house style: paper, text size, citation style."""
    import re
    try:
        P.sync_csl(root)                                      # the style project.yaml names, as the builds use it
    except Exception:
        pass
    try:
        y = (root / "style" / "defaults" / "pdf.yaml").read_text(encoding="utf-8")
    except OSError:
        return "the project’s own"
    g = lambda k: (re.search(r"(?m)^\s*" + k + r":\s*([^#\n]+)", y) or [None, ""])[1].strip()  # noqa: E731
    bits = [g("papersize").upper() if g("papersize") else "", g("fontsize"), Path(g("csl")).stem.replace("-", " ").title() if g("csl") else ""]
    return ", ".join(b for b in bits if b) or "the project’s own"


# ------------------------------------------------------------------ page and type (project.yaml `page:`)
PAGE_KEYS = ("paper", "font", "original-font", "size", "original-size", "footnote-size", "line-spacing", "margins", "numbered-headings",
             "running-head", "running-head-text", "running-head-place", "engine")
PAGE_HEAD = "page:                        # paper, font and sizes for the PDF and the Word file; pdf: or word: for one of them only"


def page_state(S, v: dict, q: dict | None = None) -> dict:
    import templates as TP
    PS = TP.page_setup()
    root = Path(v["path"])
    try:
        text = (root / "project.yaml").read_text(encoding="utf-8")
    except OSError:
        text = ""
    cfg = PS.parse_block(text)
    block = PS.block_text(text) or (PAGE_HEAD + "\n  # paper: a4\n  # font: Times New Roman\n  # size: 12pt\n  # footnote-size: 10pt\n"
                                    "  # line-spacing: 1.5\n  # margins: 2.5cm\n  # pdf:\n  #   font: Libertinus Serif\n  # word:\n  #   line-spacing: double\n")
    return {"ok": True, "page": {k: cfg.get(k, "") for k in PAGE_KEYS}, "pdf": cfg.get("pdf") or {}, "word": cfg.get("word") or {},
            "text": block, "problems": PS.problems(cfg), "house": _house(root), "usual": _usual(S, root, q)}


def _usual(S, root: Path, q: dict | None) -> dict:
    """What an option left on Default gives, for the screen's chapter (or @book): pagedefaults.usual."""
    import pagedefaults as PD
    try:
        return PD.usual(root, ((q or {}).get("chapter") or [""])[0], (S.tool_env(root) or {}).get("PATH"))
    except Exception:                                  # noqa: BLE001  the options work without it: plain “Default”
        return {}


def _page_text(cfg: dict) -> str:
    out = [PAGE_HEAD]
    q = lambda x: "'" + x.replace("'", "''") + "'" if re.search(r"""[^\w .\-+]|^\W|^(?:yes|no|on|off|true|false|null)$|^\s|\s$""", x) and not re.fullmatch(r"(?i)yes|no", x) else x  # noqa: E731
    out += [f"  {k}: {q(cfg[k])}" for k in PAGE_KEYS if cfg.get(k)]
    for w in ("pdf", "word"):
        sub = {k: x for k, x in (cfg.get(w) or {}).items() if k in PAGE_KEYS and x}
        if sub:
            out.append(f"  {w}:")
            out += [f"    {k}: {q(sub[k])}" for k in PAGE_KEYS if sub.get(k)]
    return "\n".join(out) + "\n" if len(out) > 1 else ""


def page_save(S, v: dict, form: dict) -> dict:
    """Saves the `page:` block of project.yaml: from the fields (data = {page, pdf, word}) or as typed (text)."""
    import json as _json
    import templates as TP
    import undo as UN
    PS = TP.page_setup()
    root = Path(v["path"])
    yml = root / "project.yaml"
    try:
        cur = yml.read_text(encoding="utf-8")
    except OSError:
        return {"ok": False, "error": "this project has no project.yaml"}
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    if g("text").strip() or g("mode") == "text":
        new_block = g("text").replace("\r\n", "\n").rstrip() + "\n"
        if new_block.strip() and not re.match(r"page:", new_block):
            return {"ok": False, "error": "the text starts with page: (the settings indented under it)"}
        if re.search(r"(?m)^(?!page:)\S", new_block):
            return {"ok": False, "error": "every line after page: is indented (two spaces; four under pdf: or word:)"}
        cfg = PS.parse_block(new_block)
    else:
        try:
            d = _json.loads(g("data") or "{}")
        except ValueError:
            return {"ok": False, "error": "unreadable settings"}
        cfg = {k: str(d.get("page", {}).get(k, "")).strip() for k in PAGE_KEYS}
        for w in ("pdf", "word"):
            cfg[w] = {k: str((d.get(w) or {}).get(k, "")).strip() for k in PAGE_KEYS}
        new_block = _page_text(cfg)
    bad = PS.problems(cfg)
    if bad:
        return {"ok": False, "error": "; ".join(bad)}
    old_block = PS.block_text(cur)
    if old_block:
        text = cur.replace(old_block, new_block, 1)
    else:
        text = cur.rstrip("\n") + "\n\n" + new_block if new_block.strip() else cur
    if text != cur:
        UN.write(root, yml, text.encode("utf-8"), "page and type settings")
    st = page_state(S, v, form)
    st["saved"] = text != cur
    return st


def page(S, v: dict, cid: str) -> tuple[int, bytes]:
    root = Path(v["path"])
    if not S.ID_RE.match(cid) or not P.chapter_file(root, cid).exists():
        return 404, S.page("Not found", "<h1>No such chapter</h1>")
    styles = X._styles(S, root)
    cur = styles["current"]
    copts = "".join(f"<option value='{S.e(c['file'])}'>{S.e(c['title'])}</option>"
                    for c in styles["styles"] if c["class"] == "in-text" and not c["dependent"] and c["file"] != cur)
    import send as SD
    offered = SD.offer(root, cid)
    cfg = {"chapter": cid, "v": "" if S.ROOT_OVERRIDE else v["name"], "token": S.TOKEN, "paper": P.is_paper(root), "offer": offered,
           "kind": "paper" if P.is_paper(root) else "facing" if P.is_facing(root) else "volume"}
    import looks as LKS
    paper = P.is_paper(root)
    lk = LKS.current(root, cid)
    look_now = LKS.BY_ID[lk]["title"] if lk in LKS.BY_ID else "Your own template files"
    import tracked as TK
    aud = _opt([("press", "None"), ("editors", "Yours, all of them" if paper else "All of them")] if paper or P.is_facing(root) else
               [("press", "None"), ("author", "Those for the author"), ("editors", "All, the editors’ too")])
    whole = ("" if paper else "<a href='/facing-layout'>Export the whole book…</a>" if P.is_facing(root) else "<button type=button class=alt id=vol>Export the whole volume…</button>")
    body = (f"<style>{CSS}{SD.CSS}</style><div id=lay><aside id=set><div id=opts>" + FMT_HTML(fmt_button, True) +
            "<div id=fnote role=status hidden></div><div id=fopts></div>"
            "<div id=odtnote class=by style='display:none'>An .odt file is the clean text, in LibreOffice’s own page set-up (or <span class=mono>style/reference.odt</span>, if the project has one). "
            "For comments, export a Word file: LibreOffice opens it with its comments.</div>"
            "<div id=groups>"
            + grp("cm", "Comments and changes", f"<div id=cmbox class=any><div id=cmset><label class=fld><span>Comments</span><select id=caud>{aud}</select></label>"
                  "<label class=fld title='What changed since an earlier version, as tracked changes in Word'><span>Changes</span><select id=ctr><option value=''>Not marked</option></select></label></div>"
                  "<div id=cmnote class=by>Set by who it goes to: see What they get, on the right.</div></div>")
            + grp("page", "Page", f"<div class=pgs>{PG['paper']}{PG['margins']}{PG['headings']}{PG['running']}</div>")
            + grp("type", "Type", f"<div class=pgs>{PG['font']}{PG['size']}{PG['footnotes']}{PG['line']}{FONT_NOTE}</div>")
            + READ_HTML
            + grp("text", "Text", f"<label class=fld><span>Citations</span><select id=csl><option value=''>The {'paper' if paper else 'volume'}’s style ({S.e(Path(cur).stem)})</option>{copts}</select></label>"
                  f"<div id=pdfopts><label class=fld><span>References</span><select id=bibm>{_bib_options(S, paper)}</select>"
                  "<button type=button id=bibi class=ib aria-expanded=false aria-controls=bibnote aria-label='What the choices for References mean' title='What these mean'>i</button></label>"
                  f"<div id=bibnote class=by hidden>{BIB_HELP.format('paper' if paper else 'chapter')}</div></div>"
                  "<label class=chk><input type=checkbox id=noabs> Leave out the abstract and keywords</label>")
            + grp("look", "Look and templates", f"<div id=look class=any><div class=by style='margin-bottom:4px'>Look: {S.e(look_now)}</div><a href='/looks?chapter={S.e(cid)}'>Choose a look, with previews…</a></div>"
                  "<div id=tpl><div id=tplrows class=by>…</div><p id=tplnote class=by></p></div>")
            + grp("more", "More", f"{PG_SCOPE}<div class=pgs>{PG['engine']}</div>"
                  f"<div class='by any'>The defaults (fonts, headings, margins and the Word styles) come from <span class=mono>style/</span> "
                  "(<span class=mono>preamble.tex</span> for the PDF, <span class=mono>reference.docx</span> for Word). Page and Type are applied on top of them, "
                  f"in every export; those files are not changed. <a href='/settings'>Citation style and {'the paper' if paper else 'volume'} details…</a></div>")
            + "</div></div>" + GO_HTML.replace("{more}", whole).replace(EXP, f"<div class=r>{EXP}<button type=button class=alt id=sendto>Send to…</button></div>") + "</aside>" + PV_HTML + SD.html(paper, offered) +
            f"</div><script>const CFG={json.dumps(cfg)};{TK.JS}{SD.STATE}{JS}{SD.JS}</script>")
    return 200, S.page("Layout", body)


_opt = lambda pairs: "".join(f"<option value='{k}'>{t}</option>" for k, t in pairs)  # noqa: E731
# EPUB and the web page: how the text reads on a screen (exportfmt.READING), kept with the other Layout choices
READ_HTML = (
    "<div id=rdset style='display:none'><details class=grp id=g-read open><summary><span class=gt>Reading</span><span class=gs></span></summary><div class=gb>"
    "<label class=fld><span>Font</span><select data-r=font>" + _opt([("serif", "Serif"), ("sans", "Sans serif")]) + "</select></label>"
    "<label class=fld><span>Text size</span><select data-r=size>" + _opt([("s", "Small"), ("m", "Medium"), ("l", "Large")]) + "</select></label>"
    "<label class=fld><span>Line length</span><select data-r=width>" + _opt([("n", "Narrow"), ("m", "Medium"), ("w", "Wide")]) + "</select></label>"
    "<label class=fld><span>Footnotes</span><select data-r=notes>" + _opt([("section", "End of each chapter"), ("document", "End of the book")]) + "</select></label>"
    "<label class=chk><input type=checkbox data-r=toc> A contents list at the start</label></div></details></div>")


# The options are in groups that open and close; a closed one says what is not as usual in it (JS: groups()).
def grp(gid: str, title: str, inner: str) -> str:
    return f"<details class=grp id=g-{gid}><summary><span class=gt>{title}</span><span class=gs></span></summary><div class=gb>{inner}</div></details>"


def _sel(k: str, label: str, opts: list, attrs: str = "", tip: str = "") -> str:
    return f"<label class=fld{attrs}{f' title={chr(34)}{tip}{chr(34)}' if tip else ''}><span>{label}</span><select id=pg-{k} data-k={k}>{_opt([('', ''), *opts])}</select></label>"


_pts = lambda *xs: [(f"{x}pt", f"{x} pt") for x in xs]  # noqa: E731
# project.yaml `page:`, field by field (data-k = its key)
PG = {
    "paper": _sel("paper", "Paper", [("a4", "A4"), ("letter", "US Letter"), ("a5", "A5"), ("b5", "B5"), ("royal", "Royal octavo (156 × 234 mm)"),
                                     ("demy", "Demy octavo (138 × 216 mm)"), ("crown", "Crown octavo (123 × 186 mm)")]),
    "margins": "<label class=fld><span>Margins</span><input id=pg-margins data-k=margins spellcheck=false placeholder='e.g. 2.5cm'></label>",
    "font": "<label class=fld><span>Font</span><input id=pg-font data-k=font list=pg-fonts spellcheck=false autocomplete=off></label><datalist id=pg-fonts></datalist>",
    "size": _sel("size", "Text size", _pts("9", "9.5", "10", "10.5", "11", "11.5", "12", "13", "14")),
    "footnotes": _sel("footnote-size", "Footnotes", _pts("8", "8.5", "9", "9.5", "10", "10.5", "11", "12")),
    "line": _sel("line-spacing", "Line spacing", [("single", "Single"), ("1.15", "1.15"), ("1.5", "1.5"), ("double", "Double")]),
    "headings": _sel("numbered-headings", "Headings", [("yes", "Numbered (1, 1.1, …)"), ("no", "Not numbered")]),
    # the line at the top of every page but the first
    "running": _sel("running-head", "Running head", [("author-title", "Author: Title"), ("title", "Title only"), ("author", "Author only"), ("own", "My own words"), ("none", "None")],
                    tip="The line at the top of every page but the first. The title is the Short title from the details, if there is one.")
    + "<label class=fld id=pg-rhtext><span>Head text</span><input id=pg-running-head-text data-k=running-head-text spellcheck=false maxlength=120></label>"
    + _sel("running-head-place", "Head position", [("left", "Left"), ("center", "Centered"), ("right", "Right")], " id=pg-rhplace"),
    "engine": _sel("engine", "PDF made with", [("latex", "LaTeX (slower)")], " id=pg-engw",
                   "Typst makes the PDF in a second or two; LaTeX takes longer. A look or press template, and a translation, always use LaTeX."),
}
FONT_NOTE = "<div id=pgfmsg class=by style='color:#8A5A00'></div>"
# which exports the page and type settings are for, and the same settings as text
PG_SCOPE = (
    "<div class=pgs><label class=chk id=pgw><input type=checkbox id=pgsame checked> <span>The same page and type for the PDF and Word</span></label></div>"
    "<div class=pgs><a href='#' id=pgtext>Edit page and type as text…</a></div>"
    "<div id=pgtbox style='display:none'><textarea id=pgta spellcheck=false rows=12></textarea>"
    "<div class=r><button type=button id=pgtsave>Save</button><button type=button class=alt id=pgtcancel>Cancel</button></div>"
    "<p class=by>The <span class=mono>page:</span> lines of <span class=mono>project.yaml</span>. Under <span class=mono>pdf:</span> or <span class=mono>word:</span>, "
    "settings for that one only. Paper: a4, letter, a5, b5, royal, demy, crown or e.g. 6x9in. Sizes in pt. Line spacing: single, 1.5, double. numbered-headings: yes or no (a chapter can say no in its details).</p></div>")
FMT_HTML = lambda b, jats: (  # noqa: E731
    "<div><div class=lab>Export as</div><div id=fmt>"
    f"<div class=fr><span>Pages</span>{b('pdf', 'PDF')}{b('docx', 'Word')}{b('odt', '.odt')}</div>"
    f"<div class=fr><span>Screen</span>{b('epub', 'EPUB')}{b('html', 'Web page')}</div>"
    f"<div class=fr><span>Source</span>{b('latex', 'LaTeX')}{b('jats', 'JATS') if jats else ''}{b('md', 'Markdown')}</div></div></div>")
fmt_button = lambda f, x: f"<button type=button data-f={f}{' class=on' if f == 'pdf' else ''}{' title=' + chr(34) + 'A PDF never shows comments: it is the text as the press will set it.' + chr(34) if f == 'pdf' else ''}>{x}</button>"  # noqa: E731
# always in view under the options: the button, and what it did
EXP = "<button type=button id=exp>Save PDF</button>"
GO_HTML = "<div class=go><div id=pgmsg class=by></div>" + EXP + "<div id=jobline class=by></div><div id=last></div><details id=recent hidden><summary>Recent files<span></span></summary><div class=rl></div></details>{more}</div>"
PV_HTML = (
    "<main id=pv><div id=pvbar><span id=pvwhat class=by></span><span class=sp></span><label class=chk title='When you save the text or change a setting, the preview is built again' style='font-size:13px;color:#4A5158'>"
    "<input type=checkbox id=auto> Keep up to date</label><button type=button class=alt id=reb>Build a fresh preview</button></div>"
    "<div id=pvbody><p class=by style='padding:40px;text-align:center'>Looking for a PDF…</p></div></main>")

CSS = """
#fmt{display:flex;flex-direction:column;gap:6px}#fmt .fr{display:flex;align-items:center;gap:6px;flex-wrap:wrap}#fmt .fr>span{width:52px;font-size:12px;color:#6A7178}
#fmt button{border:1px solid #D6CFC0;background:#fff;border-radius:99px;padding:4px 11px;font:12.5px system-ui;color:#23272B;cursor:pointer;min-height:0}#fmt button.on{background:#1F5C73;border-color:#1F5C73;color:#fff;font-weight:600}
#set .ib{flex:0 0 18px;width:18px;height:18px;min-height:0;padding:0;border:1px solid #A9B1B7;border-radius:50%;background:transparent;color:#5E656C;font:italic 600 12px/16px Georgia,serif;cursor:pointer}#set .ib:hover,#set .ib[aria-expanded=true]{border-color:#1F5C73;color:#1F5C73}#bibnote p{margin:0 0 5px}
#fopts:empty{display:none}#fopts,.gb,.pgs,#pdfopts{display:flex;flex-direction:column;gap:7px}
#pvbody pre.src{margin:0;flex:1;overflow:auto;background:#1F2428;color:#D7DADC;font:12.5px/1.55 ui-monospace,Menlo,monospace;padding:18px 20px;white-space:pre-wrap;border-radius:8px}
.grp{border-top:1px solid #E3DED3}#groups{border-bottom:1px solid #E3DED3}
.grp>summary{list-style:none;cursor:pointer;display:flex;align-items:baseline;gap:8px;padding:9px 0;font-size:13.5px}.grp>summary::-webkit-details-marker{display:none}
.grp>summary::before{content:'';flex:0 0 5px;height:5px;border:solid #7A828A;border-width:0 1.5px 1.5px 0;transform:translateY(-2px) rotate(-45deg);transition:transform .12s}.grp[open]>summary::before{transform:translateY(-3px) rotate(45deg)}
.gt{font-weight:600;color:#23272B;white-space:nowrap}.gs{flex:1;min-width:0;text-align:right;color:#1F5C73;font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.gs.std{color:#767D84}.grp[open] .gs{visibility:hidden}
.gb{padding:2px 0 14px}.gb a{font-size:13px}.gb .by{font-size:12.5px}
#set .fld{flex-direction:row;align-items:center;gap:8px;font-size:13px}#set .fld>span{flex:0 0 88px;line-height:1.25}#set .fld>select,#set .fld>input{flex:1;min-width:0;width:0;box-sizing:border-box;font-size:13px;padding:5px 7px;border:1px solid #D6CFC0;border-radius:7px;background:#fff;text-overflow:ellipsis;min-height:0}
#set .fld.set>span{color:#123E4F;font-weight:600}#set .chk{font-size:13px}#pgta{width:100%;box-sizing:border-box;font:12.5px/1.5 ui-monospace,Menlo,monospace;border:1px solid #D6CFC0;border-radius:7px;padding:8px}
#pgtbox .r{display:flex;gap:8px;margin-top:6px}#pgmsg:empty,#jobline:empty,#last:empty,#pgfmsg:empty{display:none}#pgmsg .err{color:#A33B0E}
html.emb main{max-width:none!important;padding:0!important}main{max-width:none;padding:0}
/* the page itself does not scroll: the options and the preview do, each on its own; the Export button stays */
html,body{height:100%;overflow:hidden}#lay{display:flex;height:100vh;align-items:stretch}
#set{flex:0 0 340px;min-width:0;width:340px;border-right:1px solid #E3DED3;background:#F8F6F1;display:flex;flex-direction:column;box-sizing:border-box;min-height:0}
#opts{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:16px 18px;display:flex;flex-direction:column;gap:14px}#opts>*{flex:none}
#set .lab{font:600 12px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C;margin-bottom:6px}
.seg{display:flex;background:#E7E2D6;border-radius:9px;padding:3px;gap:2px}.seg button{flex:1;border:0;border-radius:7px;padding:6px 10px;background:transparent;color:#3B434B;font-weight:400}
.seg button.on{background:#fff;color:#123E4F;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}.seg button:hover{background:#F3F0E8}.seg button.on:hover{background:#fff}
#cmset{display:flex;flex-direction:column;gap:7px}.go .r{display:flex;gap:8px}.go .r button{flex:1}
.fld{display:flex;font-family:inherit}.fld span{color:#4A5158}.fld select,.fld input{font-family:inherit}
.chk{display:flex;gap:8px;align-items:center}.chk input{width:auto}
.go{flex:none;display:flex;flex-direction:column;gap:7px;padding:12px 18px;border-top:1px solid #E3DED3;background:#F3F0E8;font-size:13px}.go button{min-height:36px}.go #last b{overflow-wrap:anywhere}
#recent>summary{cursor:pointer;font-size:13px;color:#4A5158}#recent>summary span{color:#A33B0E}#recent .rl{max-height:min(178px,28vh);overflow-y:auto;overscroll-behavior:contain;margin-top:5px}
#recent .rf{padding:6px 0;border-top:1px solid #E3DED3;font-size:13px}#recent .rf b{display:block;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#recent .rf div{display:flex;gap:8px;color:#5E656C;font-size:12.5px}#recent .rf .err{color:#A33B0E}
#last a{font-weight:600}#last .r{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:13.5px}
.doccard{margin:12vh auto auto;display:flex;flex-direction:column;align-items:center;gap:10px;padding:40px;text-align:center;max-width:360px}.doccard .by{font-size:13px}.doccard .row{display:flex;gap:8px}
#pv{flex:1;min-width:0;min-height:0;background:#E9E6DF;display:flex;flex-direction:column}
#pvbar{display:flex;align-items:center;gap:10px;padding:8px 14px;background:#F3F0E8;border-bottom:1px solid #E3DED3}#pvbar .sp{flex:1}
#pvbar button{padding:4px 12px;font-size:13px}
#pvbar{flex:none}#pvbody{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain;display:flex}#pvbody iframe{flex:1;border:0;width:100%;height:100%;background:#E9E6DF}
.stale{color:#8A4B12}
#tpl .tk{margin:0 0 10px}#tpl .tk b{display:block;font:600 13px system-ui;color:#3B434B;margin-bottom:3px}
#tpl .tr{display:flex;gap:6px;align-items:center;margin:3px 0}#tpl .tr span.w{flex:0 0 74px;font-size:12px;color:#6B7279}
#tpl input{flex:1;min-width:0;border:1px solid #D6CFC0;border-radius:6px;padding:4px 6px;font:12px ui-monospace,Menlo,monospace;background:#fff}
#tpl input.used{border-color:#1F5C73;background:#F4F9FB}#tpl button{padding:3px 8px;font-size:12px;min-height:0}#tpl .x{border:0;background:none;color:#8A9096;padding:2px 5px}#tpl .x:hover{color:#A33B0E}
#tpl .k{font-size:11.5px;color:#6B7279;margin:2px 0 0 80px}#tpl .miss{color:#A33B0E}
"""

JS = r"""
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const A=u=>u+(CFG.v?(u.includes('?')?'&':'?')+'v='+encodeURIComponent(CFG.v):'');
async function post(u,d){const r=await fetch(A(u),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:CFG.token},d))});return r.json()}
let FMT='pdf',AUD='press',ST=null,shownPdf='',BUSY=false,AUTO=localStorage.getItem('layout-auto')!=='0',autoFailed=-1;
// Word only: whose comments, and the changes since a version (TR.since) as tracked changes. While the Send panel is open
// (send.py, SEND), who it goes to decides both. SD: what /send/data said (the versions).
let TR={on:false,since:'',mine:false},SD=null;
const aud=()=>!CFG.book&&SEND.on?SEND.aud():AUD,trk=()=>!CFG.book&&FMT==='docx'&&TR.on&&!!TR.since&&!(SEND.on&&SEND.to==='press');
const trkId=()=>TR.since+'|'+aud(),trkKey='ve-trk:'+CFG.v+':'+CFG.chapter,trkMade=id=>{try{localStorage.setItem(trkKey,id)}catch(e){}};
const cur=()=>{const x=ST&&ST.files[key()];if(x&&key()==='tracked')try{if(localStorage.getItem(trkKey)!==trkId())return null}catch(e){}return x};
let PO={paper:'',size:'',bib:''},FO={},RD={font:'serif',size:'m',width:'m',notes:'section',toc:'yes'};
// the formats beyond the PDF and Word (exportfmt.py): their own few options, as [key, label, [[value, text]...]]
const FL={pdf:'PDF',docx:'Word file',odt:'.odt file',epub:'EPUB',html:'web page',latex:'LaTeX source',jats:'JATS XML',md:'Markdown'};
const FS={epub:[['split','New file at',[['1','Each chapter heading'],['2','Each section heading']]],['version','Version',[['3','EPUB 3'],['2','EPUB 2']]]],
 html:[['make','Make',[['file','One file'],['folder','A file and a folder of pictures']]],['maths','Maths',[['mathjax','MathJax'],['plain','Plain']]]],
 latex:[['make','Make',[['document','A whole document, with the house preamble'],['body','The text only']]],['cites','Citations',[['written','Written out'],['biblatex','biblatex \\cite commands']]]],
 jats:[['tags','Tag set',[['archiving','Archiving'],['publishing','Publishing'],['articleauthoring','Article authoring']]]],
 md:[['flavour','Flavour',[['pandoc','Pandoc'],['commonmark','CommonMark'],['gfm','GitHub']]],['comments','Comments',[['remove','Leave out'],['keep','Keep']]]]};
const PAGES=f=>f==='pdf'||f==='docx',SCREEN=f=>f==='epub'||f==='html';
// a facing translation's book (facinglayout.py): its own options for each format, and what to export (part, from, to)
const BK={part:'',from:'',to:''},FK=()=>(CFG.book?'b:':'')+FMT,THIS=CFG.book?'this':'this chapter';if(CFG.book){delete FS.latex;Object.assign(FS,CFG.fs);delete FL.jats}
const fo=(k)=>{const o=FO[FK()]||{},s=(FS[FMT]||[]).find(x=>x[0]===k);return s?(s[2].some(x=>x[0]===o[k])?o[k]:s[2][0][0]):''};
const bookQ=()=>({part:BK.part,from:BK.part?BK.from:'',to:BK.part?BK.to:'',fmt:FMT,opts:JSON.stringify(Object.assign({},FO[FK()]||{},SCREEN(FMT)?RD:{}))});
try{const s=JSON.parse(localStorage.getItem('layout-opts')||'{}');if(s.fmt&&FL[s.fmt])FMT=s.fmt;if(s.aud)AUD=s.aud;if(s.po)PO=Object.assign(PO,s.po);if(s.fo)FO=s.fo;if(s.rd)RD=Object.assign(RD,s.rd)}catch(e){}
{const q=new URLSearchParams(location.search);if(FL[q.get('fmt')])FMT=q.get('fmt');if(q.get('aud')&&['press','author','editors'].includes(q.get('aud')))AUD=q.get('aud')}
function save(){try{localStorage.setItem('layout-opts',JSON.stringify({fmt:FMT,aud:AUD,po:PO,fo:FO,rd:RD,open:OPEN}))}catch(e){}}
function fopts(){const B=$('#fopts');B.innerHTML='';const sp=FS[FMT];if(!sp)return;const h=document.createElement('div');h.className='lab';h.textContent=(FMT==='html'?'Web page':FL[FMT])+' options';B.append(h);
 const o=FO[FK()]=FO[FK()]||{};sp.forEach(([k,lab,vals])=>{const l=document.createElement('label');l.className='fld';l.innerHTML='<span></span><select></select>';l.firstChild.textContent=lab;const se=l.lastChild;
  vals.forEach(([v,t])=>{const op=document.createElement('option');op.value=v;op.textContent=t;se.append(op)});se.value=o[k]||vals[0][0];if(se.selectedIndex<0)se.selectedIndex=0;l.dataset.o=k;se.onchange=()=>{o[k]=se.value;save();if(CFG.book)draw()};B.append(l)})}
function draw(){$$('#fmt button').forEach(b=>b.classList.toggle('on',b.dataset.f===FMT));
 const show=(s,on)=>{const e=$(s);if(e)e.style.display=on?'':'none'};
 show('#cmbox',FMT==='docx');if(!CFG.book){show('#cmset',!SEND.on);show('#cmnote',SEND.on);$('#caud').value=AUD;$('#ctr').value=TR.on?TR.since:''}show('#pdfopts',FMT==='pdf');
 pgsShow(PAGES(FMT));show('#rdset',SCREEN(FMT));show('#odtnote',FMT==='odt');show('#look',PAGES(FMT));show('#reb',PAGES(FMT));{const au=$('#auto');if(au)au.parentNode.style.display=PAGES(FMT)?'':'none'}show('#tpl',PAGES(FMT));show('#vol',PAGES(FMT));
 fopts();$('#exp').textContent='Save '+(FMT==='docx'?'Word file':FMT==='html'?'web page':FL[FMT]);if(CFG.book){bookDraw();groups();refresh();return}groups();last();if(ST)preview()}
function key(){return CFG.book?FMT:FMT==='pdf'?'pdf':FMT!=='docx'?FMT:(trk()?'tracked':aud())}
$$('#rdset [data-r]').forEach(e=>{const k=e.dataset.r;if(e.type==='checkbox'){e.checked=RD[k]!=='no';e.onchange=()=>{RD[k]=e.checked?'yes':'no';save()}}else{e.value=RD[k];e.onchange=()=>{RD[k]=e.value;save()}}});
function last(){const f=(cur()||{}).saved;const L=$('#last');L.innerHTML='';recent();if(!f||$('#recent').open)return;
 const r=document.createElement('div');r.className='r';r.innerHTML='<span>Last: <b></b>, '+f.when+(f.stale?' <span class=stale>(older than the text)</span>':'')+'</span>';r.querySelector('b').textContent=f.path;
 r.append(...fileLinks(f.path));L.append(r)}
function fileLinks(p){return [['Open',async()=>{const j=await post('/layout/open',{p});if(!j.ok)alert(j.error)}],['Show in Finder',()=>post('/reveal',{p})]].map(([t,fn])=>{const a=document.createElement('a');a.href='#';a.textContent=t;a.onclick=e=>{e.preventDefault();fn()};return a})}
// the files saved from this project, each once, and what failed (exports.recent); previews are not in it
function recent(){const R=$('#recent'),l=(ST&&ST.recent)||[],sig=JSON.stringify(l);R.hidden=!l.length;if(!l.length)R.open=false;if(R.dataset.sig===sig)return;R.dataset.sig=sig;
 const bad=l.filter(x=>x.job).length;R.querySelector('summary span').textContent=bad?' · '+bad+' failed':'';const B=R.querySelector('.rl');B.innerHTML='';
 l.forEach(x=>{const d=document.createElement('div');d.className='rf';d.innerHTML='<b></b><div><span></span></div>';const b=d.firstChild,w=d.lastChild;b.textContent=b.title=x.name;w.firstChild.textContent=x.when;
  if(x.job){const s=document.createElement('span');s.className='err';s.textContent='Failed';const a=document.createElement('a');a.href=A('/job/'+x.job);a.textContent='See what happened';w.append(s,a)}else w.append(...fileLinks(x.path));B.append(d)})}
$('#recent').addEventListener('toggle',last);
function docCard(B){const f=cur(),what=FMT==='odt'?'.odt file':'Word file';
 if(!f){delete B.dataset.u;B.innerHTML='<p class=by style="padding:40px;text-align:center;flex:1"></p>';B.firstChild.textContent='No '+what+' for this choice yet. “Save” makes one.';$('#pvwhat').textContent='';return}
 $('#pvwhat').innerHTML='Preview: the '+what+' from '+f.when+(f.stale?' <span class=stale>· the text has changed since</span>':'');
 const id=f.path+'|'+f.t;if(B.dataset.u===id)return;B.dataset.u=id;
 const card=()=>{B.innerHTML='';const c=document.createElement('div');c.className='doccard';
  c.innerHTML='<svg viewBox="0 0 64 80" width=96 height=120 aria-hidden=true><path d="M6 2h36l16 16v58a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z" fill="#fff" stroke="#9AA3AB" stroke-width="2"/><path d="M42 2v16h16" fill="none" stroke="#9AA3AB" stroke-width="2"/><rect x="10" y="40" width="44" height="22" rx="3" fill="'+(FMT==='odt'?'#1E7A4C':'#2B579A')+'"/><text x="32" y="56" text-anchor="middle" font-size="13" font-weight="700" fill="#fff" font-family="-apple-system,Helvetica,sans-serif">'+(FMT==='odt'?'ODT':'DOCX')+'</text></svg><b></b><span class=by></span><div class=row><button type=button class=o>Open</button><button type=button class="alt s">Show in Finder</button></div>';
  c.querySelector('b').textContent=f.path.split('/').pop();c.querySelector('.by').textContent=(ST.soffice?'':'Install LibreOffice to see its pages here. ')+'Open it in '+(FMT==='odt'?'LibreOffice or Pages':'Word or Pages')+' to read it.';
  c.querySelector('.o').onclick=async()=>{const j=await post('/layout/open',{p:f.export||f.path});if(!j.ok)alert(j.error)};c.querySelector('.s').onclick=()=>post('/reveal',{p:f.export||f.path});B.append(c)};
 card();if(!ST.soffice)return;
 const s=document.createElement('p');s.className='by';s.style.textAlign='center';s.textContent='Making the pages…';B.firstChild.append(s);
 fetch(A('/layout/pages?p='+encodeURIComponent(f.path))).then(r=>r.json()).then(j=>{if(B.dataset.u!==id)return;if(!j.ok){s.remove();return}
  B.innerHTML='';const fr=document.createElement('iframe');fr.src=A('/file?p='+encodeURIComponent(j.pdf)+'&t='+j.when);fr.title=what+' pages';B.append(fr)}).catch(()=>s.remove())}
function preview(){const B=$('#pvbody');
 if(!PAGES(FMT)){const f=ST&&ST.files[FMT];shownPdf='';
  if(!f){B.innerHTML='<p class=by style="padding:40px;text-align:center;flex:1"></p>';B.firstChild.textContent='No '+FL[FMT]+' of '+THIS+' yet. “Save” makes one.';$('#pvwhat').textContent='';return}
  $('#pvwhat').innerHTML='Preview: the '+FL[FMT]+' from '+f.when+(f.stale?' <span class=stale>· the text has changed since</span>':'');
  const u=A('/file?p='+encodeURIComponent(f.path)+'&t='+f.t);if(B.dataset.u===u)return;B.dataset.u=u;B.innerHTML='';
  if(FMT==='html'){const fr=document.createElement('iframe');fr.src=u;fr.title='Web page preview';fr.style.background='#fff';B.append(fr);return}
  if(FMT==='latex'||FMT==='jats'||FMT==='md'){const pre=document.createElement('pre');pre.className='src';pre.textContent='…';B.append(pre);fetch(u).then(r=>r.text()).then(t=>{pre.textContent=t});return}
  const p=document.createElement('p');p.className='by';p.style.cssText='padding:40px;text-align:center;flex:1';p.textContent=(FMT==='epub'?'An e-book: open it in Books (or another e-reader) to see it.':'Open it in LibreOffice or Pages to see it.');B.append(p);return}
 if(FMT==='docx'||FMT==='odt'){shownPdf='';docCard(B);return}
 delete B.dataset.u;const f=ST&&ST.files.pdf;
 if(!f){shownPdf='';B.innerHTML='<p class=by style="padding:40px;text-align:center;flex:1">No PDF of '+THIS+' yet. “Build a fresh preview” makes one (it takes a little while).</p>';$('#pvwhat').textContent='';return}
 $('#pvwhat').innerHTML='Preview: the '+(CFG.book||CFG.paper?'':'chapter ')+'PDF from '+f.when+(f.stale?' <span class=stale>· the text has changed since</span>':'');
 const u=A('/file?p='+encodeURIComponent(f.path)+'&t='+f.t);if(shownPdf===u)return;shownPdf=u;if(CFG.book&&bookSpread(B,f,u))return;B.innerHTML='';const fr=document.createElement('iframe');fr.src=u;fr.title='PDF preview';B.append(fr)}
async function refresh(){const bq=CFG.book?'&'+new URLSearchParams(bookQ()):'';const r=await fetch(A('/layout/state?chapter='+encodeURIComponent(CFG.chapter)+bq)),st=await r.json();
 if(CFG.book&&bq!=='&'+new URLSearchParams(bookQ()))return;const was=ST&&ST.src;ST=st;if(!ST.ok){if(CFG.book){$('#jobline').innerHTML='<span class=err></span>';$('#jobline .err').textContent=ST.error||''}return}preview();last();
 // keep the preview up to date: once a PDF exists, a save of the chapter rebuilds it (not again after a failed build of the same text)
 const k=FMT==='docx'||FMT==='odt'?key():'pdf',f=k==='pdf'?ST.files.pdf:cur();if(!CFG.book&&SEND.made&&!SEND.done&&ST.src!==SEND.src)schanged();else if(!CFG.book&&was&&was!==ST.src)sfresh();if(AUTO&&k!=='tracked'&&f&&f.stale&&!BUSY&&!ST.jobs.length&&autoFailed!==ST.src&&!(!CFG.book&&SEND.making))go(k==='pdf'?{fmt:'pdf'}:{},'Updating the preview',true)}
async function watch(jid,out,label,auto,cmp){const L=$('#jobline'),tid=trkId();let done=false,n=0,notes=[],noTex=false;BUSY=true;const src=ST&&ST.src;L.textContent=label+'…';
 while(!done){await new Promise(r=>setTimeout(r,900));const j=await (await fetch(A('/api/job/'+jid+'?since='+n))).json();n=j.next;if((j.lines||[]).some(x=>/latexmk is not installed|'(xe|lua|pdf)latex' not found|(xelatex|latexmk): (command )?not found/.test(x)))noTex=true;notes.push(...(j.lines||[]).filter(x=>x.startsWith('NOTE: ')));
  if(j.status==='running'){L.textContent=label+'… '+j.secs+' s';continue}done=true;
  if(j.status==='done'&&cmp){L.textContent='Marking the changes…';try{const r=await trackedCompare(cmp,CFG.chapter,CFG.token,A);trkMade(tid);if(r.note)notes.push('NOTE: '+r.note)}
   catch(e){BUSY=false;L.innerHTML='<span class=err></span>';L.firstChild.textContent='The changes could not be marked ('+(e&&e.message||e)+').';return}}
  BUSY=false;if(j.status==='done'){L.innerHTML=label+' done in '+j.secs+' s.';notes.forEach(x=>{const w=document.createElement('div');w.className='stale';w.textContent=x.slice(6);L.append(w)});await refresh();if(label==='Building the volume')$('#recent').open=true}
  else{if(auto)autoFailed=src;L.innerHTML='<span class=err>'+label+(noTex?' needs LaTeX, which is not on this computer yet.':' failed.')+'</span> <a href="'+A('/job/'+jid)+'">See what happened</a>';
   if(noTex){const f=document.createElement('form');f.method='post';f.action=A('/setup/install');f.style.marginTop='8px';f.innerHTML='<input type=hidden name=token><input type=hidden name=tool value=tex><button class=alt>Install LaTeX</button> <span class=by>Once, for every project: about 300 MB, several minutes. Word files and most other PDFs do not need it.</span>';f.firstChild.value=CFG.token;L.append(f)}}}}
// templates: a PDF template and a Word template, for this chapter or the whole volume (templates.py)
async function tplLoad(){const j=await (await fetch(A('/templates?chapter='+encodeURIComponent(CFG.chapter)))).json();if(j.ok)tplDraw(j.templates)}
function tplDraw(T){const R=$('#tplrows');R.className='';R.innerHTML='';
 Object.entries(T).forEach(([k,t])=>{const d=document.createElement('div');d.className='tk';d.innerHTML='<b></b>';d.firstChild.textContent=t.label+(k==='pdf-template'?' (LaTeX)':' (.docx)');
  (CFG.paper?[['volume','This paper']]:[['chapter','This chapter'],['volume','Whole volume']]).forEach(([lv,lab])=>{const r=document.createElement('div');r.className='tr';
   r.innerHTML='<span class=w></span><input spellcheck=false placeholder="Default"><button type=button class=alt>Choose…</button><button type=button class=x title="Back to the default" aria-label="Clear">×</button>';
   r.querySelector('.w').textContent=lab;const inp=r.querySelector('input');inp.value=t[lv]||'';inp.classList.toggle('used',t.from===lv);
   inp.title=t.from===lv?'This one is used for this '+(CFG.paper?'paper':'chapter'):(t[lv]?'Not used here: the chapter has its own':'');r.querySelector('.x').style.visibility=t[lv]?'':'hidden';
   const set=async p=>{const j=await post('/templates/set',{chapter:lv==='chapter'?CFG.chapter:'',view:CFG.chapter,key:k,path:p});if(!j.ok){$('#tplnote').innerHTML='<span class=err></span>';$('#tplnote .err').textContent=j.error;return}$('#tplnote').textContent=j.note||'';tplDraw(j.templates);pgLoad()};
   inp.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();inp.blur()}};inp.onchange=()=>set(inp.value.trim());
   r.querySelector('.alt').onclick=async()=>{const p=await pickFile(t.label+(lv==='chapter'?' for this chapter':CFG.paper?' for the paper':' for the whole volume'),t.exts,CFG.token);if(p)set(p)};
   r.querySelector('.x').onclick=()=>set('');d.append(r)});
  const n=document.createElement('div');n.className='k';
  n.innerHTML=!t.used?'Now: the default':!t.exists?'<span class=miss>That file is missing: the default is used</span>':k==='pdf-template'?(t.kind==='template'?'A whole LaTeX template: it replaces the default one':'Added to the default preamble'):'Its styles, page set-up, headers and footers are used';
  d.append(n);R.append(d)})}
if(!CFG.book)tplLoad();
const spec=()=>({chapter:CFG.chapter,fmt:FMT,aud:aud(),tracked:trk()?'1':'',since:trk()?TR.since:'',csl:$('#csl').value,noabstract:$('#noabs').checked?'1':'',paper:PO.paper,size:PO.size,bib:PO.bib,
  opts:JSON.stringify(Object.assign({},FO[FK()]||{},SCREEN(FMT)?RD:{}))});
// asked for while another build runs: done after it (the last thing asked; an update of the preview does not take the place of a button)
let NEXT=null;const next=()=>{const f=NEXT;NEXT=null;if(f)f()};
async function go(extra,label,auto,made){const d=made||Object.assign(spec(),CFG.book?bookQ():{},auto?{preview:'1'}:{},extra||{}),pre=d.preview==='1';   // a preview: not a finished file (exports/)
 if(BUSY){if(!pre||!NEXT||NEXT.pre){NEXT=()=>go(extra,label,auto,auto?null:d);NEXT.pre=pre}return}BUSY=true;
 let j;try{j=await post('/layout/run',d)}catch(e){j={ok:false,error:'The app did not answer.'}}if(!j.ok){BUSY=false;NEXT=null;$('#jobline').innerHTML='<span class=err>'+(j.error||'could not start')+'</span>';return}try{await watch(j.job,j.output,label,auto,j.compare)}finally{BUSY=false;next()}}
$$('#fmt button').forEach(b=>b.onclick=()=>{FMT=b.dataset.f;save();if($('#fnote'))$('#fnote').hidden=true;draw();pgDraw.touched=0;pgDraw();schanged()});
if(!CFG.book){if(!$('#caud option[value="'+AUD+'"]'))AUD='press';   // a choice this kind of project does not offer
 $('#caud').onchange=e=>{AUD=e.target.value;save();draw()};$('#ctr').onchange=e=>{TR.on=!!e.target.value;if(TR.on){TR.since=e.target.value;TR.mine=true}draw()}}
PO.paper='';PO.size='';      // page size and text size are now the project's "Page and type", not a one-off choice
{const b=$('#bibi');if(b)b.onclick=()=>{const n=$('#bibnote');n.hidden=!n.hidden;b.setAttribute('aria-expanded',!n.hidden)}}
[['#bibm','bib']].forEach(([s,k])=>{const e=$(s);e.value=PO[k]||'';e.onchange=()=>{PO[k]=e.value;save()}});
// Page and type: project.yaml `page:` for both outputs, or for the PDF or Word only (layout.page_save)
let PG=null,PGW='page';   // 'page': both outputs; 'pdf' / 'word': the one shown in Output only
const pgLabel={paper:{a4:'A4',letter:'US Letter',a5:'A5',b5:'B5',royal:'Royal octavo',demy:'Demy octavo',crown:'Crown octavo'},'line-spacing':{single:'Single',double:'Double'},'running-head':{'author-title':'Author: Title',title:'Title only',author:'Author only',own:'My own words',none:'None'},'running-head-place':{left:'Left',center:'Centered',right:'Right'},'numbered-headings':{yes:'Numbered',no:'Not numbered',true:'Numbered',false:'Not numbered'}};
// the groups: which are open is kept (layout-opts); one with nothing to set for this format is not shown; a closed one says what is not as usual
const UP=(e,stop)=>{for(;e&&e!==stop;e=e.parentElement)if(e.style.display==='none'||e.hidden)return false;return true};
function groups(){$$('.grp').forEach(g=>{const b=g.querySelector('.gb'),said=[];if(g.id==='g-cm'&&SEND.on){if(aud()!=='press')said.push(aud()==='author'?'For the author':'All comments');if(trk())said.push('Tracked')}
  g.style.display=[...b.querySelectorAll('.fld,.chk,.any,.four,#tpl,#pgtbox')].some(e=>UP(e,b))?'':'none';
  b.querySelectorAll('.fld,.chk').forEach(f=>{if(!UP(f,b))return;const c=f.querySelector('select,input'),lab=(f.dataset.say||f.querySelector('span')&&f.querySelector('span').textContent||f.textContent).trim();if(!c||c.id==='pgsame')return;
   if(c.type==='checkbox'){if(c.dataset.r?!c.checked:c.checked)said.push(c.dataset.r?'No contents list':lab)}
   else if(c.tagName==='SELECT'){const usual=c.dataset.r?({font:'serif',size:'m',width:'m',notes:'section'})[c.dataset.r]:c.options[0]&&c.options[0].value;if(c.value!==usual&&c.selectedIndex>=0)said.push(c.selectedOptions[0].dataset.say||lab+' '+c.selectedOptions[0].textContent.replace(/ \(.*\)$/,'').replace(/^[A-Z](?=[a-z])/,x=>x.toLowerCase()))}
   else if(c.value.trim())said.push(c.dataset.k==='font'?c.value.trim():lab+' '+c.value.trim())});
  const four=b.querySelector('.four');if(four&&UP(four,b)){const v=[...four.querySelectorAll('input')];if(v.some(i=>i.value))said.push('Margins '+v.map(i=>i.value||i.placeholder||'–').join('/'))}
  const own=PG&&PGW!=='page'&&b.querySelector('.pgs')&&g.id==='g-more'?(PGW==='pdf'?'Page and type: this PDF only':'Page and type: Word only'):'';if(own)said.unshift(own);
  const s=g.querySelector('.gs');s.textContent=said.join(' · ')||(g.id==='g-cm'?'None':['g-more','g-look'].includes(g.id)?'':'Standard');s.title=said.join(' · ');s.classList.toggle('std',!said.length)})}
let OPEN={};try{OPEN=JSON.parse(localStorage.getItem('layout-opts')||'{}').open||{}}catch(e){}
$$('.grp').forEach(g=>{g.open=g.id in OPEN?OPEN[g.id]:g.open||g.id==='g-cm';g.addEventListener('toggle',()=>{OPEN[g.id]=g.open;save()})});
$('#set').addEventListener('change',()=>setTimeout(groups,0));
const pgsShow=on=>$$('.pgs').forEach(e=>e.style.display=on&&$('#pgtbox').style.display==='none'?'':'none');
// what an option left on Default gives (pagedefaults.py), in words; '' when that is not known
const usual=()=>(PG&&PG.usual&&PG.usual[FMT==='pdf'?'pdf':'word'])||{};
const mm=x=>{const m=/^(\d+(?:[.,]\d+)?)\s*(mm|cm|in|pt)?$/i.exec(String(x).trim());return m?String(+(parseFloat(m[1].replace(',','.'))*({mm:1,cm:10,in:25.4,pt:25.4/72})[(m[2]||'mm').toLowerCase()]).toFixed(1)):''};
const mm4=x=>{const b=String(x||'').split(/\s+/).filter(Boolean);return (b.length===4?b:b.length?[b[0],b[0],b[b.length-1],b[b.length-1]]:['','','','']).map(y=>mm(y)||(y==='auto'?'':y))};   // top bottom inner outer
const pgShow=(k,x)=>k==='margins'&&/\bauto\b/.test(x)?mm4(x).map((y,i)=>(y||(usual().mm||[])[i]||'?')+'mm').join(' '):(pgLabel[k]&&pgLabel[k][x])||String(x).replace(/pt$/,' pt');
async function pgLoad(){const j=await (await fetch(A('/layout/page?chapter='+encodeURIComponent(CFG.chapter)))).json();if(j.ok){PG=j;pgDraw()}
 try{const f=await (await fetch(A('/layout/fonts'))).json();if(f.ok&&f.all.length){FONTS=f;const fill=(id,l)=>{const d=$(id);if(!d)return;d.innerHTML='';l.forEach(n=>{const o=document.createElement('option');o.value=n;d.append(o)})};fill('#pg-fonts',f.all);fill('#pg-ofonts',CFG.greek&&f.greek.length?f.greek:f.all);pgDraw()}}catch(e){}}
let FONTS=null;   // what is installed here (fonts.py): the choices, and a word about a font that is not
function pgFonts(){if(!FONTS)return;const v=k=>{const e=$('#opts [data-k='+k+']');return e?e.value.trim():''},has=(l,x)=>l.some(n=>n.toLowerCase()===x.toLowerCase());
 const t=[],f=v('font'),o=v('original-font');[...new Set([f,o])].filter(x=>x&&!has(FONTS.all,x)).forEach(x=>t.push('“'+x+'” is not among the fonts installed here'+(FMT==='pdf'?', so the PDF may use another font instead.':'. Word shows another font on a computer without it.')));
 if(CFG.greek&&o&&has(FONTS.all,o)&&FONTS.greek.length&&!has(FONTS.greek,o))t.push('“'+o+'” has no polytonic Greek: accented letters would be missing.');
 $('#pgfmsg').textContent=t.join(' ')}
function pgDraw(){if(!PG||!PAGES(FMT))return;{const e=$('#pg-engw');if(e)e.style.display=FMT==='pdf'?'':'none'}const W=FMT==='pdf'?'pdf':'word',mine=PG[W]||{},has=Object.keys(mine).some(k=>mine[k]);
 if(!pgDraw.touched||pgDraw.w!==W){$('#pgsame').checked=!has&&(!CFG.book||Object.values(PG.page).some(x=>x));pgDraw.w=W}PGW=$('#pgsame').checked?'page':W;
 $('#pgw span').textContent='The same page and type for the PDF and Word'+(has&&$('#pgsame').checked?' (this clears '+(W==='pdf'?'the PDF':'Word')+'’s own settings)':'');
 const own=PGW==='page'?PG.page:(PG[PGW]||{});
 $$('#opts [data-k]').forEach(e=>{const k=e.dataset.k,v=own[k]||'',inh=PGW==='page'?'':(PG.page[k]||'');
  const us=(CFG.book&&bookFirst(k))||usual()[k]||'',first=k==='engine'?'Typst (quick)':CFG.book&&k.startsWith('original-')&&!inh?'The same as the translation':inh?'Shared setting ('+pgShow(k,inh)+')':'Default'+(us?' ('+us+')':'');
  if(e.tagName==='SELECT'){e.options[0].textContent=first;if(v&&![...e.options].some(o=>o.value===v)){const o=document.createElement('option');o.value=v;o.textContent=v;e.append(o)}e.value=v}
  else{e.value=v;e.placeholder=k==='running-head-text'&&!inh?'e.g. Draft, May 2027':first}
  if(!inh)e.removeAttribute('title');else e.title='The PDF and Word share this setting ('+pgShow(k,inh)+'). '+(v?'The one chosen here is for '+(W==='pdf'?'the PDF':'Word')+' only.':'Choose another here to change it for '+(W==='pdf'?'the PDF':'Word')+' only.');
  e.closest('.fld').classList.toggle('set',!!v)});if(CFG.book)bookMargins();
 {const t=$('#pg-rhtext'),h=own['running-head']||(PGW==='page'?'':PG.page['running-head'])||'';if(t){t.style.display=h==='own'?'':'none';$('#pg-rhplace').style.display=h==='none'?'none':''}}
 $('#pgmsg').innerHTML=PG.problems&&PG.problems.length?'<span class=err></span>':'';if(PG.problems&&PG.problems.length)$('#pgmsg .err').textContent=PG.problems.join('; ');pgFonts();groups()}
async function pgSave(d){const j=await post('/layout/page-save',Object.assign({chapter:CFG.chapter},d));if(!j.ok){$('#pgmsg').innerHTML='<span class=err></span>';$('#pgmsg .err').textContent=j.error;return false}
 PG=j;pgDraw();if(j.saved){$('#pgmsg').textContent='Saved for every export.';clearTimeout(pgSave.t);pgSave.t=setTimeout(()=>{if(!$('#pgmsg .err'))$('#pgmsg').textContent=''},4000);if(AUTO&&ST&&ST.files.pdf)go({fmt:'pdf'},'Updating the preview',true)}return true}
$('#pgsame').onchange=async()=>{pgDraw.touched=1;const W=FMT==='pdf'?'pdf':'word',mine=PG&&PG[W]||{};
 if($('#pgsame').checked&&Object.keys(mine).some(k=>mine[k])){   // back to one set for both: this output's own settings go
  if(!(await ask('Use the same page and type for the PDF and Word? '+(W==='pdf'?'The PDF':'Word')+'’s own settings ('+Object.keys(mine).filter(k=>mine[k]).map(k=>k+': '+pgShow(k,mine[k])).join(', ')+') are removed.','Use the same'))){$('#pgsame').checked=false;return}
  PG[W]={};await pgSave({data:JSON.stringify({page:PG.page,pdf:PG.pdf,word:PG.word})})}
 pgDraw()};
$$('#opts [data-k]').forEach(e=>{const ch=()=>{if(!PG)return;const own=PGW==='page'?PG.page:(PG[PGW]=PG[PGW]||{});own[e.dataset.k]=e.value.trim();pgSave({data:JSON.stringify({page:PG.page,pdf:PG.pdf,word:PG.word})})};
 e.onchange=ch;if(e.tagName==='INPUT')e.onkeydown=x=>{if(x.key==='Enter'){x.preventDefault();e.blur()}}});
$('#pgtext').onclick=e=>{e.preventDefault();if(!PG)return;$('#pgtbox').style.display='';pgsShow(true);groups();$('#pgta').value=PG.text;$('#pgta').focus()};
$('#pgtcancel').onclick=()=>{$('#pgtbox').style.display='none';pgsShow(PAGES(FMT));groups()};
$('#pgtsave').onclick=async()=>{if(await pgSave({mode:'text',text:$('#pgta').value}))$('#pgtcancel').onclick()};
pgLoad();
$('#exp').onclick=()=>go({},'Building the '+(FMT==='docx'?'Word file':FL[FMT]));
$('#reb').onclick=()=>FMT==='pdf'?go({fmt:'pdf',preview:'1'},'Building the preview'):go({preview:'1'},'Building the '+(FMT==='docx'?'Word file':FL[FMT]));
if($('#vol'))$('#vol').onclick=async()=>{if(await ask('Build the whole volume as '+(FMT==='pdf'?'a PDF':'a Word file ('+(AUD==='editors'?'all comments':AUD==='press'?'no comments':'comments to authors')+')')+'? This takes a few minutes. The format is the one chosen under Export as.','Build'))go({scope:'volume'},'Building the volume')};
$('#auto').checked=AUTO;$('#auto').onchange=e=>{AUTO=e.target.checked;try{localStorage.setItem('layout-auto',AUTO?'1':'0')}catch(x){}if(AUTO)refresh()};
if(CFG.book)bookInit();draw();refresh();
{const u=new URL(location.href);if(u.searchParams.get('volume')&&$('#vol')){u.searchParams.delete('volume');history.replaceState(null,'',u);if(!PAGES(FMT)){FMT='pdf';draw()}setTimeout(()=>$('#vol').click(),300)}}   // File ▸ Export Whole Volume…
setInterval(()=>{if(!document.hidden)refresh()},5000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
"""
