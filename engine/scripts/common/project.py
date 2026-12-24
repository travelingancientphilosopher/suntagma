#!/usr/bin/env python3
"""
project.py --- where the volume's folders are.

Every script gets its paths from here instead of working them out itself, so the scripts can be reused for another
volume: that volume has its own `project.yaml` (see the one at the top of this repo) and nothing in scripts/ changes.

The volume's folder is found, in this order:
  1. the environment variable VOLUME_ROOT (a folder containing project.yaml);
  2. the nearest folder, from the current one upward, that contains project.yaml;
  3. the folder this repo's scripts/ sits in (how the scripts have always worked).

Import what you need:   from project import ROOT, CHAPTERS, BIB
"""
from __future__ import annotations

import os
from pathlib import Path

DEFAULTS = {
    "type": "volume",               # volume (chapters/ with _toc.yaml), paper (one file, paper.md, at the top), or facing
                                    # (a facing translation: text/<part>.<lang>.md pairs, chapters/, contents.yaml)
    "name": "Untitled volume",
    "short-name": "volume",
    "chapters": "chapters",
    "bibliography": "bib/volume.bib",
    "sent": "sent",
    "build": "build",
    "style": "style",
}


def find_root() -> Path:
    env = os.environ.get("VOLUME_ROOT")
    if env and (Path(env) / "project.yaml").is_file():
        return Path(env).resolve()
    for d in [Path.cwd(), *Path.cwd().parents]:
        if (d / "project.yaml").is_file():
            return d
    return Path(__file__).resolve().parents[2]


def _simple(text: str) -> dict:
    """project.yaml is flat `key: value` lines; read them without PyYAML when it is missing."""
    import json
    import re
    out = {}
    for m in re.finditer(r"""^([A-Za-z][\w-]*):[ \t]*("(?:[^"\\]|\\.)*"|'[^']*'|[^#\n]*?)[ \t]*(?:#.*)?$""", text, re.M):
        v = m.group(2)
        if v.startswith('"'):
            v = json.loads(v)
        elif v.startswith("'"):
            v = v[1:-1]
        out[m.group(1)] = v
    return out


def load(root: Path) -> dict:
    cfg = dict(DEFAULTS)
    data: dict = {}
    f = root / "project.yaml"
    if f.is_file():
        text = f.read_text(encoding="utf-8")
        try:
            import yaml
            data = yaml.safe_load(text) or {}
        except ImportError:
            data = _simple(text)
        except Exception as e:  # a broken project.yaml must not stop every script with a traceback
            print(f"warning: could not read {f}: {e}; using the defaults")
        cfg.update({k: v for k, v in data.items() if v not in (None, "")})
    if cfg.get("type") == "paper":                   # a paper keeps paper.md and its .bib at the top of its folder
        if "chapters" not in data:
            cfg["chapters"] = "."
        if "bibliography" not in data:
            cfg["bibliography"] = "paper-library.bib"
    if cfg.get("type") == "facing" and "bibliography" not in data:
        cfg["bibliography"] = "library.bib"
    return cfg


ROOT = find_root()
CONFIG = load(ROOT)
NAME = str(CONFIG["name"])
SHORT_NAME = str(CONFIG["short-name"])
CHAPTERS = ROOT / CONFIG["chapters"]
BIB = ROOT / CONFIG["bibliography"]
SENT = ROOT / CONFIG["sent"]
BUILD = ROOT / CONFIG["build"]
STYLE = ROOT / CONFIG["style"]
IS_PAPER = CONFIG.get("type") == "paper"
IS_FACING = CONFIG.get("type") == "facing"   # a facing translation (scripts/facing/)
PAPER_ID = "paper"                 # a paper is a one-chapter volume whose chapter is paper.md


def chapter_path(cid: str) -> Path:
    return CHAPTERS / f"{cid}.md"


def chapter_rel(cid: str) -> str:
    """The chapter's path relative to the project folder, as Git names it."""
    return chapter_path(cid).resolve().relative_to(ROOT.resolve()).as_posix()


def chapter_files(pattern: str = "*.md") -> list[Path]:
    """The chapter files (a volume: CHAPTERS/<pattern>; a paper: paper.md and its importer copy, never README.md)."""
    if IS_PAPER:
        return sorted(p for p in (CHAPTERS / f"{PAPER_ID}.md", CHAPTERS / f"{PAPER_ID}_reviewed.md") if p.exists())
    return sorted(CHAPTERS.glob(pattern))


def make_target(target: str, cid: str = "") -> str:
    """How to name a make target in a message: a paper's short name with no CHAPTER= (chapter-pdf -> pdf), else as is."""
    if IS_PAPER and cid in ("", PAPER_ID):
        return target[len("chapter-"):] if target.startswith("chapter-") else target
    return f"{target} CHAPTER={cid}" if cid else target


BASELINES = CHAPTERS / ".baselines"
MEDIA = CHAPTERS / "media"

if __name__ == "__main__":
    print(f"volume:        {NAME} ({SHORT_NAME})")
    import sys
    if sys.argv[1:] == ["--chapters-dir"]:    # for the Makefile: where the chapter files are, relative to the project
        print(os.path.relpath(CHAPTERS, ROOT))
        raise SystemExit(0)
    if sys.argv[1:] == ["--type"]:            # for the Makefile: volume, paper or facing
        print(CONFIG.get("type") or "volume")
        raise SystemExit(0)
    print(f"volume:        {NAME} ({SHORT_NAME})")
    for k in ("ROOT", "CHAPTERS", "BIB", "SENT", "BUILD", "STYLE"):
        print(f"{k.lower():<14} {globals()[k]}")
