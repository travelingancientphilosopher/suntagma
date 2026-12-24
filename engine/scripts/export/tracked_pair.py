#!/usr/bin/env python3
"""
tracked_pair.py --- the two Word files a comparison needs: a chapter as it was, and as it is now.

    python3 scripts/export/tracked_pair.py --id <chapter> --old build/_since/<chapter>.md [--old-bib FILE] [--now FILE]
            [--commentmode author|internal|clean] [--defaults style/defaults]

Writes build/docx/<chapter>-old.docx and build/docx/<chapter>-now.docx. Both are made with the same pandoc settings, so
that what differs between them is what changed in the text. The new one is the file the author would get anyway; the
old one has no comments, or a comment dealt with since would come back in the compared file.

The app then compares the two (engine/docxodus/, send.py), or hands them over for Word's own Review > Compare.
Like the other Word builds it keeps a snapshot of the chapter in sent/.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import subprocess
import sys
from pathlib import Path

from project import ROOT, chapter_path
from build_tracked_md import split_frontmatter, strip_internal_only

HERE = Path(__file__).resolve().parent


def docx(md: Path, out: Path, defaults: str, mode: str, bib: str = "", more: tuple = ()) -> None:
    cmd = ["pandoc", str(md), "--defaults", f"{defaults}/docx.yaml", "-M", f"commentmode={mode}",
           # the old text lies in build/: what the chapter names relative to itself is looked for where the chapter is
           "--resource-path", f"{chapter_path('x').parent}{':' if sys.platform != 'win32' else ';'}."]
    cmd += more
    if bib:
        cmd += ["-M", f"bibliography={bib}"]
    subprocess.run(cmd + ["-o", str(out)], cwd=ROOT, check=True)
    subprocess.run([sys.executable, str(HERE / "fix_table_cell_styles.py"), str(out)], cwd=ROOT, check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--id", required=True)
    ap.add_argument("--old", required=True, help="the older text (.md)")
    ap.add_argument("--now", default="", help="the text now, when it is not the chapter file as it is (suggestions settled)")
    ap.add_argument("--old-bib", default="", help="the bibliography as it was then")
    ap.add_argument("--commentmode", choices=("author", "internal", "clean"), default="author")
    ap.add_argument("--defaults", default="style/defaults")
    ap.add_argument("--csl", default="", help="another citation style than the project's")
    ap.add_argument("--no-abstract", action="store_true")
    a = ap.parse_args()
    more = (*(("--csl", a.csl) if a.csl else ()), *(("-M", "noabstract=true") if a.no_abstract else ()))
    old, d = Path(a.old), ROOT / "build" / "docx"
    d.mkdir(parents=True, exist_ok=True)
    if a.commentmode != "clean":
        import sent_version
        print(sent_version.snapshot(a.id))
    front, body = split_frontmatter(old.read_text(encoding="utf-8"))
    old.write_text(front + strip_internal_only(body, keep_author=False), encoding="utf-8")
    print("making the Word file of the earlier version ...", flush=True)
    docx(old, d / f"{a.id}-old.docx", a.defaults, a.commentmode, a.old_bib, more)
    print("making the Word file of the text as it is now ...", flush=True)
    docx(Path(a.now) if a.now else chapter_path(a.id), d / f"{a.id}-now.docx", a.defaults, a.commentmode, more=more)


if __name__ == "__main__":
    main()
