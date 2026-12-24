#!/usr/bin/env python3
"""The whole volume as one Word file without any comments, for the press: build/docx/volume-clean.docx.

The same steps as `make volume-docx-author`, with commentmode=clean. Run from the project's folder:

    python3 volume_clean.py --defaults style/defaults [--csl style/x.csl] [--no-abstract] [--out build/docx/volume-clean.docx]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--defaults", default="style/defaults")
    ap.add_argument("--csl", default="")
    ap.add_argument("--no-abstract", action="store_true")
    ap.add_argument("--out", default="build/docx/volume-clean.docx")
    a = ap.parse_args()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    fix = Path(__file__).resolve().parent / "fix_table_cell_styles.py"
    for cmd in (["make", "build/_volume.md"],
                ["pandoc", "build/_volume.md", "--defaults", a.defaults + "/docx.yaml", "-M", "commentmode=clean",
                 *(["--csl", a.csl] if a.csl else []), *(["-M", "noabstract=true"] if a.no_abstract else []), "-o", a.out],
                [sys.executable, str(fix), a.out]):
        rc = subprocess.run(cmd).returncode
        if rc:
            sys.exit(rc)
        if cmd[0] == "make":                              # {>>comment<<}: criticmarkup.lua makes a Word comment of it in any mode
            md = Path("build/_volume.md")
            md.write_text(re.sub(r"\{>>(?!@).*?<<\}", "", md.read_text(encoding="utf-8"), flags=re.S), encoding="utf-8")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
