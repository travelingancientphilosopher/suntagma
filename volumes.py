"""volumes.py --- several volumes (or papers) in one app.

A "volume" is a folder with chapters/, bib/, project.yaml and its own style/ (its layout); a paper is a volume with one
chapter. The scripts that build them ship with the app (engine.py), unless a project has a frozen copy of its own. This
module lets the app:
    open     any folder on this computer as a volume (a Git checkout or not)
    create   a new, empty volume or paper with the basic files, a README and the default layout
    repair   a folder that lacks style/ or a Makefile, from the app's defaults
    freeze   copy the app's scripts into a project, so it builds without the app
    forget   a volume in the list (never deletes any files)
and draws the Volumes page. The list itself is the same file the command line uses (~/.config/volume-editor/config.json).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import engine as E
import volume as V

import wording as WD

NEEDED = ["style"]          # scripts/ and the Makefile logic come from the app (engine.py) unless the project has its own
SKIP_NAMES = {"__pycache__", ".DS_Store"}
PRIVATE = {"style/vale/styles/config/vocabularies", "style/languagetool/ignored-findings.jsonl", "style/languagetool/disabled-rules.txt"}


def slug(s: str) -> str:
    import unicodedata
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).replace("ß", "ss").replace("ł", "l").replace("Ł", "L").replace("ø", "o").replace("Ø", "O")
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s.strip()).strip("-") or "volume"


def missing_tooling(root: Path) -> list[str]:
    return [n for n in NEEDED if not (root / n).exists()]


def short_name_of(root: Path) -> str:
    p = root / "project.yaml"
    if p.exists():
        m = re.search(r"^short-name:\s*['\"]?([^#'\"\n]+?)['\"]?\s*(?:#.*)?$", p.read_text(encoding="utf-8"), re.M)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return root.name


def _unique(cfg: dict, name: str, path: str) -> str:
    taken = {v["name"]: v["path"] for v in cfg["volumes"]}
    if name not in taken or taken[name] == path:
        return name
    i = 2
    while f"{name}-{i}" in taken:
        i += 1
    return f"{name}-{i}"


def adopt(folder: str, make_default: bool = True) -> dict:
    """Register an existing folder. A Git checkout is described as `volume init` would; a plain folder is accepted too."""
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"{root} is not a folder")
    cfg = V.load_cfg()
    found = V.detect(root) if (root / ".git").exists() else None          # only when the folder itself is the checkout
    entry = found or {"name": short_name_of(root), "path": str(root), "remote": "", "branch": "", "is_volume": (root / "project.yaml").exists()}
    entry = {k: entry.get(k, "") for k in ("name", "path", "remote", "branch", "is_volume")}
    for v in cfg["volumes"]:
        if Path(v["path"]).resolve() == Path(entry["path"]).resolve():           # already listed: just make it current
            if make_default:
                cfg["default"] = v["name"]
                V.save_cfg(cfg)
            return v
    entry["name"] = _unique(cfg, entry["name"], entry["path"])
    cfg["volumes"].append(entry)
    if make_default or not cfg.get("default"):
        cfg["default"] = entry["name"]
    V.save_cfg(cfg)
    return entry


def forget(name: str) -> bool:
    cfg = V.load_cfg()
    keep = [v for v in cfg["volumes"] if v["name"] != name]
    if len(keep) == len(cfg["volumes"]):
        return False
    cfg["volumes"] = keep
    if cfg.get("default") == name:
        cfg["default"] = keep[0]["name"] if keep else None
    V.save_cfg(cfg)
    return True


def set_default(name: str) -> bool:
    cfg = V.load_cfg()
    if not any(v["name"] == name for v in cfg["volumes"]):
        return False
    cfg["default"] = name
    V.save_cfg(cfg)
    return True


def _copy_tree(src: Path, dst: Path, private_root: Path, rel0: str) -> None:
    for p in sorted(src.iterdir()):
        if p.name in SKIP_NAMES or p.suffix == ".pyc":
            continue
        rel = f"{rel0}/{p.name}" if rel0 else p.name
        if rel in PRIVATE:                                  # this volume's own word list and ignored findings stay behind
            if rel.endswith("vocabularies"):
                for d in p.iterdir():
                    if d.is_dir():
                        (dst / p.name / d.name).mkdir(parents=True, exist_ok=True)
                        (dst / p.name / d.name / "accept.txt").write_text("", encoding="utf-8")
            continue
        if p.is_dir():
            (dst / p.name).mkdir(parents=True, exist_ok=True)
            _copy_tree(p, dst / p.name, private_root, rel)
        elif not (dst / p.name).exists():
            shutil.copy2(p, dst / p.name)


PROJECT_YAML = """# project.yaml --- the few settings that belong to THIS {kind}. The build tools come from the Suntagma app.
# Paths are relative to this file.

type: {kind}                    # volume (many chapters) or paper (one)
name: {title}
short-name: {short}            # used in file names and the spelling word list

chapters: {chapters:<22} # {chapters_note}
bibliography: {bib:<18} # {bib_note}
sent: sent                     # snapshots of what was sent out (tracked in git; made when first needed)
build: build                   # generated files (not tracked)
style: style                   # Word template, PDF preamble, Lua filters, citation style: this {kind}'s layout
csl: style/harvard-cite-them-right.csl

# Page and type for the PDF and the Word file (also in Layout > Page and type). Take away the # to use a line.
# page:
#   paper: a4                  # a4, letter, a5, b5, royal, demy, crown, or a size such as 6x9in
#   font: Times New Roman
#   size: 12pt
#   footnote-size: 10pt
#   line-spacing: 1.5          # single, 1.5, double
#   margins: 2.5cm
#   pdf:                       # only for the PDF
#     font: Libertinus Serif
#   word:                      # only for the Word file
#     line-spacing: double
"""

TOC = """# The volume's STRUCTURE: which chapters there are, their order and their parts.
volume:
  title: "{title}"
  subtitle: ""
  editors: []
  publisher: ""

contents: {contents}
"""

PAPER_MD = """---
title: {title}
author:
{author}
bibliography: paper-library.bib
status: in-progress
---

Write the paper here.

# Bibliography {{.unnumbered}}
"""

GITIGNORE = """# generated output (rebuilt by the app or `make`)
/build/
# machine-specific
/local.mk
.venv/
__pycache__/
.DS_Store
*.log
~$*
# the importer's working copies
{reviewed}
"""

README = """# {title}

A {kind} made with Suntagma. The text is plain Markdown, the bibliography one BibLaTeX file, and the layout
(Word template, PDF preamble, citation style, pandoc filters) is in `style/`, so everything here can be read, edited and
built without the app.

## What is where

{layout}
## Building without the app

The app builds through `make`: {make_line} (`make` alone lists every target for this {kind}); its scripts come with
the app. If you have only
[pandoc](https://pandoc.org) (version 3 or later), these commands, run in this folder, give the same Word and PDF output
apart from a few touches the scripts add afterwards (table cell styles, running heads):

```bash
mkdir -p build
pandoc {main} --defaults style/defaults/docx.yaml -M commentmode=author -o build/{stem}.docx
pandoc {main} --defaults style/defaults/pdf.yaml -o build/{stem}.pdf
```

A citation is `[@key]` or `[@key, 12--14]`, with the key of an entry in the `.bib` file; the list of works cited is filled
in under the Bibliography heading. `commentmode=author` leaves out the editors' internal comments; use `internal` to keep them all, or `clean` for none.
The PDF needs a TeX installation (MacTeX or TinyTeX) and the fonts named in `style/preamble.tex`.
{volume_extra}
## Building without the app at all, for good

"Include build tools" in the app (the list of projects) copies the scripts and the full Makefile into this folder, so `make` keeps
working even where the app is not installed. That computer then needs pandoc, Python 3 and two Python packages
(`python3 -m pip install lxml pyyaml`).
"""

LAYOUT_VOLUME = """- `chapters/` --- one `.md` file per chapter; `chapters/_toc.yaml` gives their order and parts
- `bib/volume.bib` --- the one bibliography all chapters cite from
- `style/` --- the layout: `defaults/` (pandoc settings), `filters/`, `reference.docx` (Word styles), `preamble.tex` (PDF), the `.csl` citation style
- `sent/` --- snapshots of what was sent to authors (made when first needed)
- `build/` --- generated files, not kept in Git
- `project.yaml` --- this volume's few settings
"""

LAYOUT_PAPER = """- `paper.md` --- the paper
- `paper-library.bib` --- its bibliography (BibLaTeX), the works it cites
- `style/` --- the layout: `defaults/` (pandoc settings), `filters/`, `reference.docx` (Word styles), `preamble.tex` (PDF), the `.csl` citation style
- `build/` --- generated files, not kept in Git
- `project.yaml` --- this paper's few settings
"""

MAKE_LINE = {
    "paper": "`make pdf`, `make docx-author`, `make docx-tracked` and so on, with no chapter name",
    "volume": "`make chapter-pdf CHAPTER=<id>`, `make chapter-docx-author CHAPTER=<id>`, `make volume-pdf` and so on",
    "facing translation": "`make facing-pdf`, `make facing-docx PART=text/<name>`, `make chapter-pdf CHAPTER=<id>` and so on",
}

VOLUME_EXTRA = """
One chapter at a time works the same way: replace the file name with `chapters/<id>.md`. The whole volume is first
assembled into one file by a script (`make volume-docx-author`), which plain pandoc cannot do on its own.
"""


def add_style(root: Path) -> None:
    """The app's default layout into style/ (nothing already there is overwritten; word lists start empty)."""
    (root / "style").mkdir(parents=True, exist_ok=True)
    _copy_tree(E.STYLE_DEFAULT, root / "style", root, "style")


def add_tools(folder: str) -> list[str]:
    """What a folder needs to build with the app: a style/ and a two-line Makefile that uses the app's engine."""
    root = Path(folder).expanduser().resolve()
    done = []
    if not (root / "style").exists():
        add_style(root)
        done.append("style")
    if not (root / "Makefile").exists():
        (root / "Makefile").write_text(E.STUB_MAKEFILE, encoding="utf-8")
        done.append("Makefile")
    E.ensure_link()
    return done


def _git_author() -> str:
    r = subprocess.run(["git", "config", "--global", "user.name"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def create(parent: str, title: str, kind: str = "volume", make_git: bool = True, facing: dict | None = None) -> dict:
    """A new, empty volume, paper or facing translation: its own folder, settings, bibliography, layout and Git history.
    Scripts come from the app. `facing` holds a facing translation's choices (see scaffold_facing)."""
    title = title.strip()
    if kind not in ("volume", "paper", "facing"):
        raise ValueError("choose a volume, a paper or a facing translation")
    if not title:
        raise ValueError(f"give the {kind} a title")
    dest = Path(parent).expanduser().resolve() / slug(title)[:60]
    if dest.exists() and any(dest.iterdir()):
        raise ValueError(f"{dest} already exists and is not empty")
    if kind == "facing":
        scaffold_facing(dest, title, facing or {})
    else:
        scaffold(dest, title, kind)
    E.ensure_link()
    if make_git:
        if subprocess.run(["git", "init", "-q", "-b", "main"], cwd=dest, capture_output=True).returncode:
            subprocess.run(["git", "init", "-q"], cwd=dest, capture_output=True)
        subprocess.run(["git", "add", "-A"], cwd=dest, capture_output=True)
        subprocess.run(["git", "-c", f"user.name={WD.APP}", "-c", "user.email=" + WD.APP_EMAILS[0], "commit", "-q", "-m", f"New {kind}"],
                       cwd=dest, capture_output=True)
    return adopt(str(dest), True)


def scaffold(dest: Path, title: str, kind: str, text: bool = True) -> list[str]:
    """The basic files of a volume or paper in `dest`, leaving every file that is already there as it is.
    text=False: no empty paper.md (the folder set-up brings in the person's own text instead). -> the paths written."""
    dest = Path(dest)
    made: list[str] = []

    def put(rel: str, body: str) -> None:
        f = dest / rel
        if f.exists():
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
        made.append(rel)

    short = slug(title.split(":")[0])[:24]
    paper = kind == "paper"
    (dest / "build").mkdir(parents=True, exist_ok=True)
    if not (dest / "style").exists():
        add_style(dest)
        made.append("style/")
    put("Makefile", E.STUB_MAKEFILE)
    put("project.yaml", PROJECT_YAML.format(
        kind=kind, title=_q(title), short=short,
        chapters="." if paper else "chapters", bib="paper-library.bib" if paper else "bib/volume.bib",
        chapters_note="the paper is paper.md, here at the top" if paper else "one .md file per chapter, plus _toc.yaml",
        bib_note="the paper's BibLaTeX file" if paper else "the volume's single shared BibLaTeX file"))
    if "project.yaml" in made:
        E.set_engine_line(dest, E.version())
    if paper:                                                  # a paper: two files at the top, no chapter list
        if text:
            import prefs as PF
            put("paper.md", PAPER_MD.format(title=_q(title), author=PF.author_yaml()))
        put("paper-library.bib", "")
    else:
        import prefs as PF
        me = PF.get()["name"]
        toc = TOC.format(title=title.replace('"', "'"), contents="[]")
        if me:
            toc = toc.replace("  editors: []", "  editors:\n    - " + json.dumps(me, ensure_ascii=False), 1)
        put("chapters/_toc.yaml", toc)
        put("bib/volume.bib", "")
        put("sent/.gitkeep", "")
    put(".gitignore", GITIGNORE.format(reviewed="/paper_reviewed.md" if paper else "chapters/*_reviewed.md"))
    put("README.md", README.format(
        title=title, kind=kind, make_line=MAKE_LINE[kind], layout=LAYOUT_PAPER if paper else LAYOUT_VOLUME,
        main="paper.md" if paper else "chapters/<id>.md", stem="paper" if paper else "<id>",
        volume_extra="" if paper else VOLUME_EXTRA))
    return made


# ------------------------------------------------------------------ a facing translation
FACING_YAML = """# project.yaml --- the few settings that belong to THIS facing translation. The build tools come from the Suntagma app.
# Paths are relative to this file.

type: facing                   # a facing translation: original on the left page, translation on the right
name: {title}
short-name: {short}            # used in file names and the spelling word list

left: {left:<23}# the original: its language code (grc, la, ar ...) and name
left-name: {left_name}
left-editor: {left_editor}
right: {right:<22}# the translation
right-name: {right_name}
right-editor: {right_editor}
align: paragraph               # the two sides pair up by paragraph ids (::: {{#1.1a}} ... :::)
{people}
text: text                     # the facing parts: text/<NN-name>.<left>.md + .<right>.md
chapters: chapters             # the one-language chapters (introduction, commentary, appendices)
bibliography: library.bib      # the book's BibLaTeX file
sent: sent
build: build
style: style                   # Word template, PDF layout (facing-preamble.tex), filters, citation style
csl: style/harvard-cite-them-right.csl

facing-pages: facing           # facing (left and right pages) | columns (two columns on one page)
facing-linenumbers: left       # left (original only) | both | none
facing-ids: margin             # paragraph numbers: margin | inline | hidden
facing-lock-left: true         # Word: only the translation column can be edited (comments anywhere)
"""

CHAPTER_MD = """---
title: {title}
status: in-progress
---

{body}
"""

# the example note in a new Commentary chapter; commentary.problems leaves it alone until it is worked on
LEMMA_SAMPLE = ("The first words of the lemma", "The note on it.")
FACING_EXTRAS = {          # key -> (file stem, title, front or back, body)
    "intro": ("introduction", "Introduction", "front", "Write the introduction here."),
    "abbr": ("abbreviations", "Abbreviations", "front", "Abbreviations used in the apparatus and the commentary."),
    "comm": ("commentary", "Commentary", "back",
             "A lemma is a heading that links to a paragraph of the text by its number; in the PDF the number gets a "
             "page and line, and the index locorum lists it.\n\n### [1](#1) " + LEMMA_SAMPLE[0] + " {.lemma}\n\n" + LEMMA_SAMPLE[1]),
    "app": ("appendix", "Appendix", "back", "Write the appendix here."),
}

LAYOUT_FACING = """- `contents.yaml` --- the book in order: one-language chapters, facing parts, and what is generated (bibliography, index)
- `text/` --- the facing parts, each a pair of files that share paragraph ids: `01-name.{left}.md` (left page) and `01-name.{right}.md` (right page)
- `chapters/` --- the one-language chapters (introduction, commentary, appendices)
- `library.bib` --- the bibliography (BibLaTeX)
- `style/` --- the layout: `facing-preamble.tex` (the facing-page PDF, LaTeX reledmac/reledpar), `reference.docx` (Word styles), filters, the `.csl` citation style
- `build/` --- generated files, not kept in Git
- `project.yaml` --- languages, who edits which side, layout choices
"""

FACING_README_EXTRA = """
## A facing translation

Each paragraph of the text is a fenced div with an id, in both files of a part, and the ids pair them:

```markdown
::: {{#1.1a}}
The paragraph.
:::
```

`make facing-pdf` builds the whole book (LaTeX: reledmac and reledpar, run by latexmk with XeLaTeX);
`make facing-docx PART=text/01-name` writes one part as a Word table (§ | {left_name} | {right_name}) to send to a
co-translator, and `make facing-import PART=text/01-name DOCX=<file>` brings that table back, each row into its own
file by its id. In the commentary, `[1.3a](#1.3a)` links to a paragraph; in the PDF it prints with its page and line.
"""


def split_plain(text: str, first: int = 1) -> list[tuple[str, str]]:
    """A plain text as sections. When its paragraphs carry section numbers (`1. …`, `**1. Title**`, `§ 1`), those
    numbers are the ids, bold words after a number become the section's title, and unnumbered paragraphs join the
    section before. Otherwise one section per blank-line-separated paragraph, numbered 1, 2, 3 ... (from `first`)."""
    import facing as F
    secs = F.FM.sections_from_markdown(text or "")
    if secs:
        return [(x["id"], F.FM.join_title(x["title"], x["body"])) for x in secs]
    paras = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n"))]
    return [(str(first + i), p) for i, p in enumerate(x for x in paras if x)]


def side_md(title: str, part: str, lang: str, pair: str, blocks: list[tuple[str, str]], who: tuple[str, str] = ("", "")) -> str:
    """One side's file. who = (editor|translator, names): written only when someone works on this side alone."""
    head = f"---\ntitle: {_q(title)}\npart: {_q(part)}\nlang: {lang}\npair: {pair}\n" + (f"{who[0]}: {_q(who[1])}\n" if who[1] else "") + "---\n"
    return head + "".join(f"\n::: {{#{i}}}\n{t}\n:::\n" for i, t in blocks)


def scaffold_facing(dest: Path, title: str, opts: dict) -> list[str]:
    """The files of a new facing translation. opts: left, right, left-name, right-name, left-editor, right-editor,
    extras (intro, abbr, comm, app, bib, idx), part (the first part's name, e.g. 01-prologue), text (a plain text of
    the original: one paragraph per block), text-right (the same for the translation)."""
    import facing as F
    FM = F.FM
    dest = Path(dest)
    made: list[str] = []

    def put(rel: str, body: str) -> None:
        f = dest / rel
        if f.exists():
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
        made.append(rel)

    left = re.sub(r"[^a-z-]", "", (opts.get("left") or "grc").lower()) or "grc"
    right = re.sub(r"[^a-z-]", "", (opts.get("right") or "en").lower()) or "en"
    if left == right:
        raise ValueError("the two sides need different language codes")
    lname = opts.get("left-name") or FM.LANGS.get(left, left)
    rname = opts.get("right-name") or FM.LANGS.get(right, right)
    extras = opts.get("extras")
    extras = ["intro", "comm", "bib", "idx"] if extras is None else extras
    short = slug(title.split(":")[0].split(",")[0])[:24].strip("-")
    (dest / "build").mkdir(parents=True, exist_ok=True)
    if not (dest / "style").exists():
        add_style(dest)
        made.append("style/")
    put("Makefile", E.STUB_MAKEFILE)
    # who works on it: [{name, side: left|right|both}], one person or several; left-/right-editor name each side's people
    people = [{"name": str(x.get("name") or "").strip(), "side": x.get("side") if x.get("side") in ("left", "right", "both") else "both"}
              for x in (opts.get("people") or []) if str(x.get("name") or "").strip()]
    led = opts.get("left-editor") or ", ".join(x["name"] for x in people if x["side"] in ("left", "both"))
    red = opts.get("right-editor") or ", ".join(x["name"] for x in people if x["side"] in ("right", "both"))
    pblock = ("people:                        # who works on it, and on which side (left, right or both)\n"
              + "".join(f"  - name: {_q(x['name'])}\n    side: {x['side']}\n" for x in people)) if people else ""
    put("project.yaml", FACING_YAML.format(title=_q(title), short=short, left=left, right=right, left_name=_q(lname),
                                           right_name=_q(rname), left_editor=_q(led), right_editor=_q(red), people=pblock))
    if "project.yaml" in made:
        E.set_engine_line(dest, E.version())
    import prefs as PF
    me = PF.get()["name"]
    toc = TOC.format(title=title.replace('"', "'"), contents="[]   # a facing translation keeps its order in ../contents.yaml")
    if me:
        toc = toc.replace("  editors: []", "  editors:\n    - " + json.dumps(me, ensure_ascii=False), 1)
    put("chapters/_toc.yaml", toc)
    entries = []
    for k in ("intro", "abbr"):
        if k in extras:
            stem, t, _, body = FACING_EXTRAS[k]
            put(f"chapters/{stem}.md", CHAPTER_MD.format(title=_q(t), body=body))
            entries.append(FM.Entry("chapter", f"chapters/{stem}.md"))
    part = slug(opts.get("part") or "01-text").lower()
    ptitle = opts.get("part-title") or re.sub(r"^\d+-", "", part).replace("-", " ").capitalize()
    rt = split_plain(opts.get("text-right") or "")
    lt = split_plain(opts.get("text") or "") or [(i, "") for i, _ in rt] or [("1", "")]   # no original yet: empty paragraphs to fill, one per translated one
    lwho = ", ".join(x["name"] for x in people if x["side"] == "left") or (opts.get("left-editor") or "")
    rwho = ", ".join(x["name"] for x in people if x["side"] == "right") or (opts.get("right-editor") or "")
    put(f"text/{part}.{left}.md", side_md(ptitle, "", left, f"{part}.{right}.md", lt, ("editor", lwho)))
    put(f"text/{part}.{right}.md", side_md(ptitle, "", right, f"{part}.{left}.md", rt, ("translator", rwho)))
    entries.append(FM.Entry("facing", f"text/{part}"))
    for k in ("comm", "app"):
        if k in extras:
            stem, t, _, body = FACING_EXTRAS[k]
            put(f"chapters/{stem}.md", CHAPTER_MD.format(title=_q(t), body=body))
            entries.append(FM.Entry("chapter", f"chapters/{stem}.md"))
    if "bib" in extras:
        entries.append(FM.Entry("generate", "bibliography"))
    if "idx" in extras:
        entries.append(FM.Entry("generate", "index-locorum"))
    put("contents.yaml", FM.dump_contents(entries))
    put("library.bib", "")
    put("sent/.gitkeep", "")
    put(".gitignore", GITIGNORE.format(reviewed="chapters/*_reviewed.md\ntext/*_reviewed.md"))
    put("README.md", README.format(
        title=title, kind="facing translation", make_line=MAKE_LINE["facing translation"], layout=LAYOUT_FACING.format(left=left, right=right),
        main="chapters/<id>.md", stem="<id>",
        volume_extra=FACING_README_EXTRA.format(left_name=lname, right_name=rname)))
    return made


def freeze(folder: str) -> list[str]:
    return E.freeze(Path(folder).expanduser().resolve())


# ------------------------------------------------------------------ page
def page(S, v, msg: str = "", err: str = "") -> bytes:
    import setup_pages as SP
    e = S.e
    cfg = V.load_cfg()
    cur = v["name"] if v else ""
    rows = []
    for x in cfg["volumes"]:
        p = Path(x["path"])
        miss = missing_tooling(p) if p.exists() else ["folder not found"]
        flags = []
        if not p.exists():
            flags.append("<span class='tag red'>folder not found</span>")
        elif miss:
            flags.append("<span class='tag'>no layout (style/) --- use Add tools</span>")
        elif E.own_tools(p):
            flags.append("<span class='tag' title='This folder has its own scripts/, so it does not get the app&#39;s fixes to the tools'>own copy of the tools</span>")
        if not (p / ".git").exists() and p.exists():
            flags.append("<span class='tag'>not a Git folder: no sharing</span>")
        fix = ""
        if p.exists() and miss:
            fix = (f"<form method=post action='/volumes/repair' style='display:inline'><input type=hidden name=token value='{S.TOKEN}'>"
                   f"<input type=hidden name=folder value='{e(x['path'])}'><button class=alt title='Adds the default layout (style/) and a Makefile that uses the app'>Add tools</button></form> ")
        elif p.exists() and not E.own_tools(p) and (p / "project.yaml").exists():
            fix = (f"<form method=post action='/volumes/freeze' style='display:inline' onsubmit=\"return ask2(this,'Copy the app\\'s scripts and full Makefile into this folder? It then builds without the app, but no longer gets the app\\'s fixes to the tools.')\"><input type=hidden name=token value='{S.TOKEN}'>"
                   f"<input type=hidden name=folder value='{e(x['path'])}'><button class=alt title='Copies the build scripts into this folder, so it builds without the app'>Include build tools</button></form> ")
        if p.exists() and (p / "project.yaml").exists():
            import paths as P
            if P.is_paper(p):
                flags.insert(0, "<span class='tag'>paper</span>")
                fix += (f"<form method=post action='/volumes/to-volume' target=_top style='display:inline' onsubmit=\"return ask2(this,'Turn this paper into a volume, with the paper as its first chapter?')\"><input type=hidden name=token value='{S.TOKEN}'>"
                        f"<input type=hidden name=folder value='{e(x['path'])}'><button class=alt title='The paper becomes the first chapter of a new volume in the same folder'>Turn into a volume</button></form> ")
            else:
                flags.insert(0, "<span class='tag'>volume</span>")
        rows.append(
            f"<tr><td><b>{e(x['name'])}</b>{' <span class=tag>current</span>' if x['name'] == cur else ''}<br><span class='by mono'>{e(x['path'])}</span> {' '.join(flags)}</td>"
            f"<td style='white-space:nowrap'><a class=btn href='/workspace?v={e(x['name'])}' target=_top>Open</a> {fix}"
            f"<form method=post action='/volumes/forget' style='display:inline'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=name value='{e(x['name'])}'>"
            f"<button class=alt title='Takes it off this list. Your files stay where they are.'>Remove from list</button></form></td></tr>")
    create = ("<h2>Start a new academic project</h2><p><a class=btn href='/new'>New academic project…</a> "
              "<span class=by>a few steps: start empty or from Word files, version history, and sharing with your co-editors.</span></p>"
              "<details><summary class=by style='cursor:pointer'>Or the quick form</summary><p class=by style='max-width:760px'>Makes a new folder with the basic files: settings, an empty bibliography, "
              "the default layout in <span class=mono>style/</span> (yours to change), a README that explains how to build it with plain pandoc, and its own Git history. "
              "A <b>paper</b> is one text, <span class=mono>paper.md</span>, with its bibliography <span class=mono>paper-library.bib</span> beside it; a <b>volume</b> holds many chapters, in the order of its chapter list. "
              "The build scripts come with the app, so a fix to them reaches every project.</p>"
              f"<form class=card method=post action='/volumes/create' target=_top><input type=hidden name=token value='{S.TOKEN}'>"
              "<div class=f><label>Kind</label><span><label style='font-weight:400;margin-right:18px'><input type=radio name=kind value=paper checked> Paper (one text)</label>"
              "<label style='font-weight:400'><input type=radio name=kind value=volume> Volume (many chapters)</label></span></div>"
              "<div class=f><label>Title</label><input type=text name=title required></div>"
              "<div class=f><label>Put it in this folder</label><input type=text name=parent id=cparent value='~/Documents/Volumes'><button type=button class='alt pick' data-t=cparent style='display:none'>Choose…</button></div>"
              "<button>Create</button></form></details>")
    body = (f"<h1>Academic projects</h1>{('<p class=ok>' + e(msg) + '</p>') if msg else ''}{('<p class=bad>' + e(err) + '</p>') if err else ''}"
            "<p class=by style='max-width:760px'>Each project, a single paper or an edited volume, is one folder with its own text, bibliography, settings and history. "
            "The app can hold as many as you like and opens whichever you choose; nothing is shared between them.</p>"
            "<table class=t style='max-width:900px'>" + "".join(rows) + "</table>"
            "<h2>Open a folder</h2><p class=by style='max-width:760px'>Any folder on this computer: a paper or volume you already have, a copy you received, or a folder of chapters. "
            "A folder that is a Git checkout also gets sharing and history; others work for editing and checking only.</p>"
            f"<form class=card method=post action='/volumes/open' target=_top><input type=hidden name=token value='{S.TOKEN}'>"
            "<div class=f><label>Folder</label><input type=text name=folder id=ofolder placeholder='~/Documents/Volumes/another-volume' required>"
            "<button type=button class='alt pick' data-t=ofolder style='display:none'>Choose…</button></div><button>Open</button></form>" + create +
            "<script>(function(){const bs=[...document.querySelectorAll('.pick')];if(!bs.length)return;document.addEventListener('DOMContentLoaded',async()=>{if(await pickFolderAvailable())bs.forEach(b=>b.style.display='')});"
            "bs.forEach(b=>b.onclick=async()=>{const p=await pickFolder(b.dataset.t==='ofolder'?'Choose the folder to open':'Choose where the new folder goes'," + __import__('json').dumps(S.TOKEN) +
            ");if(p)document.getElementById(b.dataset.t).value=p})})()</script>")
    css = ("<style>.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:9px;background:#EEE9DC;color:#5B636B;margin-right:4px}.tag.red{background:#F6D9D5;color:#8A2A1F}"
           ".btn{display:inline-block;padding:5px 12px;border-radius:7px;background:#1F5C73;color:#fff;text-decoration:none;font-size:13px}"
           ".bad{background:#F6D9D5;color:#8A2A1F;padding:8px 12px;border-radius:8px}table.t td{padding:8px 10px;border-bottom:1px solid #E4DFD5;vertical-align:top}</style>")
    return SP.page(S, v, "Academic projects", css + body, "volumes")


# ------------------------------------------------------------------ a paper becomes a volume
def to_volume(folder) -> dict:
    """Turns a paper project into a volume whose first chapter is the paper: paper.md -> chapters/01-<title>.md,
    paper-library.bib -> bib/volume.bib, project.yaml says `type: volume`, and a chapter list (_toc.yaml) is made.
    Files move with `git mv` in a Git folder, so their history follows them. Nothing is committed."""
    import paths as P
    import prefs as PF
    root = Path(folder).expanduser().resolve()
    if not P.is_paper(root):
        raise ValueError("this project is already a volume")
    src = P.chapter_file(root, P.PAPER_ID)
    if not src.exists():
        raise ValueError("paper.md is not in the folder")
    text = src.read_text(encoding="utf-8")
    m = re.search(r"^title:[ \t]*(.+)$", text.split("\n---", 1)[0], re.M)
    title = m.group(1).strip().strip("'\"") if m else root.name
    import unicodedata
    words = re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", title.lower()).encode("ascii", "ignore").decode())
    cid = "01-" + ("-".join(words[:4]) or "paper")
    chap = root / "chapters"
    if (chap / f"{cid}.md").exists() or (chap / "_toc.yaml").exists():
        raise ValueError("there is already a chapters/ folder with a chapter list here")
    git = (root / ".git").exists()
    moved = []

    def mv(a: Path, b: Path):
        if not a.exists():
            return
        b.parent.mkdir(parents=True, exist_ok=True)
        tracked = git and subprocess.run(["git", "ls-files", "--error-unmatch", str(a.relative_to(root))], cwd=root,
                                         capture_output=True).returncode == 0
        if tracked and subprocess.run(["git", "mv", str(a.relative_to(root)), str(b.relative_to(root))], cwd=root,
                                      capture_output=True).returncode == 0:
            pass
        else:
            a.rename(b)
        moved.append(f"{a.relative_to(root)} → {b.relative_to(root)}")

    old_bib = P.bib_rel(root)
    mv(src, chap / f"{cid}.md")
    mv(root / f"{P.PAPER_ID}_reviewed.md", chap / f"{cid}_reviewed.md")
    new_bib = "bib/volume.bib"
    if (root / old_bib).exists() and not (root / new_bib).exists():
        mv(root / old_bib, root / new_bib)
    elif not (root / new_bib).exists():
        (root / "bib").mkdir(exist_ok=True)
        (root / new_bib).write_text("", encoding="utf-8")
    f = chap / f"{cid}.md"
    t = f.read_text(encoding="utf-8")
    t = re.sub(r"^(bibliography:[ \t]*)" + re.escape(old_bib) + r"[ \t]*$", r"\g<1>" + new_bib, t, count=1, flags=re.M)
    f.write_text(t, encoding="utf-8")
    y = root / "project.yaml"
    c = y.read_text(encoding="utf-8")

    def setkey(c: str, k: str, val: str, note: str) -> str:
        line = f"{k}: {val:<22} # {note}" if note else f"{k}: {val}"
        if re.search(rf"^{k}:", c, re.M):
            return re.sub(rf"^{k}:.*$", line.replace("\\", "\\\\"), c, count=1, flags=re.M)
        return c.rstrip("\n") + "\n" + line + "\n"
    c = setkey(c, "type", "volume", "volume (many chapters) or paper (one)")
    c = setkey(c, "chapters", "chapters", "one .md file per chapter, plus _toc.yaml")
    c = setkey(c, "bibliography", new_bib, "the volume's single shared BibLaTeX file")
    c = c.replace("THIS paper", "THIS volume").replace("this paper's layout", "this volume's layout")
    y.write_text(c, encoding="utf-8")
    me = PF.get().get("name") or ""
    toc = TOC.format(title=title.replace('"', "'"), contents="\n  - " + cid)
    if me:
        toc = toc.replace("  editors: []", "  editors:\n    - " + json.dumps(me, ensure_ascii=False), 1)
    (chap / "_toc.yaml").write_text(toc, encoding="utf-8")
    (root / "sent").mkdir(exist_ok=True)
    if not any((root / "sent").iterdir()):
        (root / "sent" / ".gitkeep").write_text("", encoding="utf-8")
    gi = root / ".gitignore"
    if gi.exists():
        g = gi.read_text(encoding="utf-8").replace("/paper_reviewed.md", "chapters/*_reviewed.md")
        gi.write_text(g, encoding="utf-8")
    P._CACHE.clear()
    return {"ok": True, "chapter": cid, "title": title, "moved": moved}
