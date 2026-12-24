"""Shared helpers for the tests: a small throw-away volume in a temp folder (never the real one)."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
import os
# The volume (the editorial folder with scripts/, Makefile, style/) the app is tested against: set VOLUME_REPO, or
# keep the app folder next to a volume checkout. Without one, the tests that need the volume's scripts are skipped.
REPO = Path(os.environ.get("VOLUME_REPO") or APP.parent)
sys.path.insert(0, str(APP))

CH1 = """---
title: 'First chapter'
authors:
  - name: A. Author
status: in-progress
---

# Introduction

The first paragraph says something about Plato and the Academy.[^n1] It has two sentences.

<!-- REVIEW anchored to: "something about Plato"
- **Anna** (2026-01-01T10:00:00Z): Which dialogue do you mean?
-->

The second paragraph is longer. It speaks of Aristotle, of the Lyceum, and of what came after the Lyceum closed.

[^n1]: A note on the Academy [@plato2000].
"""

CH2 = """---
title: 'Second chapter'
authors:
  - name: B. Author
status: stub
---

A single paragraph with a ==highlighted phrase== inside it.

TODO: check the dates.
"""

TOC = """volume:
  title: "Test volume"
  subtitle: "A throw-away volume"
  editors: ["Ed Itor"]
  word_target_per_chapter: [100, 9000]
  word_target_frontmatter: 100
contents:
  - 01-first
  - 02-second
"""

PROJECT = """name: Test volume
short-name: Test
chapters: chapters
bibliography: bib/volume.bib
sent: sent
build: build
style: style
"""

BIB = "@book{plato2000,\n  author = {Plato},\n  title = {Republic},\n  year = {2000}\n}\n"


def make_volume(git: bool = False) -> Path:
    root = Path(tempfile.mkdtemp(prefix="volapp-test-"))
    (root / "chapters").mkdir()
    (root / "bib").mkdir()
    (root / "chapters" / "01-first.md").write_text(CH1, encoding="utf-8")
    (root / "chapters" / "02-second.md").write_text(CH2, encoding="utf-8")
    (root / "chapters" / "_toc.yaml").write_text(TOC, encoding="utf-8")
    (root / "project.yaml").write_text(PROJECT, encoding="utf-8")
    (root / "bib" / "volume.bib").write_text(BIB, encoding="utf-8")
    for d in ("scripts", "style"):
        if (REPO / d).exists():
            (root / d).symlink_to(REPO / d, target_is_directory=True)
    if git:
        g = lambda *a: subprocess.run(["git", *a], cwd=root, check=True, capture_output=True, text=True)  # noqa: E731
        g("init", "-q", "-b", "main")
        g("config", "user.name", "Tester")
        g("config", "user.email", "t@example.org")
        (root / ".gitignore").write_text("/build/\nscripts\nstyle\n", encoding="utf-8")
        g("add", "-A")
        g("commit", "-q", "-m", "start")
    return root


def _pandoc3() -> bool:
    try:
        out = subprocess.run(["pandoc", "--version"], capture_output=True, text=True, timeout=20).stdout.split()
        return int(out[1].split(".")[0]) >= 3          # the Read view uses the `mark` extension (Pandoc 3)
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return False


needs_pandoc3 = unittest.skipUnless(_pandoc3(), "needs Pandoc 3")


class VolumeCase(unittest.TestCase):
    git = False

    def setUp(self):
        self.root = make_volume(self.git)
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def ch(self, cid: str = "01-first") -> Path:
        return self.root / "chapters" / f"{cid}.md"

    def text(self, cid: str = "01-first") -> str:
        return self.ch(cid).read_bytes().decode("utf-8")


class FakeS:
    """Just enough of server.py for the page/action functions."""
    import re as _re
    ID_RE = _re.compile(r"^[A-Za-z0-9][\w.-]*$")
    TOKEN = "tok"

    @staticmethod
    def tool_env(root):
        return None

    @staticmethod
    def e(s):
        import html
        return html.escape(str(s if s is not None else ""))
