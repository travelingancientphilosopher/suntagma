#!/usr/bin/env python3
"""
How each paragraph of a chapter reads in Word.

`make import` compares a returned docx with the markdown. Much of the markdown reads differently in the docx without
anyone having edited it: [@smith1984, 45] is "(Smith, 1984, p. 45)" (or something else, in another citation style),
H~2~O is "H2O", [n. x](#fn-a) is a number. Guessing at all that reports edits nobody made. So the chapter is built once
more, exactly as for sending, with an invisible mark at the start of every paragraph and note, and what comes out is
what an unedited paragraph looks like. Block.norm() (extract_comments.py) uses these readings, lined up with the
markdown; without them (no pandoc, a build that fails) it falls back to its own rules.

The build runs in a temporary folder made of links to the project, so nothing in the project changes.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import extract_comments as ec
from project import BUILD, CHAPTERS, IS_PAPER, ROOT, SENT

_OPEN, _CLOSE, _ZERO = "\ue100", "\ue101", 0xE110
_MARK = re.compile(f"{_OPEN}([{chr(_ZERO)}-{chr(_ZERO + 9)}]+){_CLOSE} ?")
_TOOLS = Path(__file__).resolve().parents[2]
MAX_VERSIONS = 4                 # the current text and the newest versions sent
TIMEOUT = 180

# a block that is not one plain paragraph: lists, tables, code, divs, images, definition lists
_NOT_PLAIN = re.compile(r"[-+*][ \t]|\(?(?:\d+|[A-Za-z]|#)[.)][ \t]|\(@|[|<:=`~{]|!\[|-{3}|\*{3}\s*$|\t| {4}|Table:|\\")
_RULED = re.compile(r"(?m)^(?:[ \t]*[-=+|:][-=+|: \t]{2,}|[ \t]*:[ \t]+\S.*)$")


def _mark(i: int) -> str:
    return _OPEN + "".join(chr(_ZERO + int(c)) for c in str(i)) + _CLOSE + " "


def _marked(md_text: str) -> tuple[str, dict]:
    """The markdown with a mark in every block that can carry one -> (text, {number: the block's text})."""
    blocks, known = ec.parse_blocks(md_text), {}
    out = []
    for i, b in enumerate(blocks):
        t, at = b.text, None
        if b.kind == "def":
            m = re.match(r"\[\^[^\]\s]+\]:[ \t]*(?=\S)", t)
            at = m.end() if m else None
        elif b.kind == "para":
            m = re.match(r"#{1,6}[ \t]+|>[ \t]?", t)
            at = m.end() if m else 0
            if _RULED.search(t):
                at = None
        if at is not None and not _NOT_PLAIN.match(t[at:]):
            known[i] = t
            t = t[:at] + _mark(i) + t[at:]
        out.append(t + b.sep)
    return "".join(out), known


def _shadow(tmp: Path, stem: str, text: str) -> Path:
    """A stand-in for the project: links to everything in it, but its own build folder and its own copy of the chapter."""
    skip = {BUILD.resolve(), SENT.resolve(), (ROOT / ".git").resolve(), (ROOT / "exports").resolve()}
    for f in ROOT.iterdir():
        if f.resolve() in skip or f.name.startswith(".DS"):
            continue
        (tmp / f.name).symlink_to(f.resolve(), target_is_directory=f.is_dir())
    folder = tmp / CHAPTERS.relative_to(ROOT)
    if folder != tmp:
        folder.unlink(missing_ok=True)
        folder.mkdir(parents=True)
        for f in CHAPTERS.iterdir():
            (folder / f.name).symlink_to(f.resolve(), target_is_directory=f.is_dir())
    md = folder / f"{stem}.md"
    md.unlink(missing_ok=True)
    md.write_text(text, encoding="utf-8")
    return tmp


def _build(stem: str, md_text: str) -> dict:
    """-> {a block's markdown: how it reads in the docx}, {} when it can't be built."""
    marked, known = _marked(md_text)
    if not known:
        return {}
    with tempfile.TemporaryDirectory(prefix="ve-render-") as t:
        try:
            root = _shadow(Path(t), stem, marked)
            env = {**os.environ, "VOLUME_ROOT": str(root)}
            if (_TOOLS / "Makefile").is_file():
                env["ENGINE"] = str(_TOOLS)
            for k in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS"):
                env.pop(k, None)
            subprocess.run(["make", "chapter-docx-author", f"CHAPTER={stem}"], cwd=root, env=env, capture_output=True, timeout=TIMEOUT)
            docx = root / BUILD.relative_to(ROOT) / "docx" / f"{stem}-author.docx"
            if not docx.is_file():
                return {}
            (root / "_own").mkdir()
            docx, _ = ec.keep_own_suggestions(docx, [md_text], root / "_own")
            with zipfile.ZipFile(docx) as z:
                model = ec.extract_anchors(z, {})
        except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile):
            return {}
    out: dict = {}
    now = None                       # (block, style, note) the paragraphs being read belong to
    for p in model.paras:
        text = p.old.replace(ec.FN_MARK, "")
        m = _MARK.search(text)
        if m:
            i = int("".join(str(ord(c) - _ZERO) for c in m.group(1)))
            now = (i, p.style, p.note_id) if i in known else None
            text = _MARK.sub("", text)
        elif now is None or not (p.note_id == now[2] if p.note_id else ec.is_quote_style(p.style) and ec.is_quote_style(now[1])):
            now = None
            continue
        if now:
            out[known[now[0]]] = (out[known[now[0]]] + " " if not m and known[now[0]] in out else "") + text
    for k, v in out.items():
        n = ec.norm_plain(v)
        out[k] = re.sub(r"\s+(?=[.,;:)])", "", n) if k.startswith("[^") else n       # notes are compared like this
    return out


def load(stem: str, md_text: str) -> int:
    """Fill ec.RENDERED for the chapter and the newest versions of it that were sent. -> how many paragraphs."""
    texts = [md_text]
    for f in sorted((SENT / stem).glob("*.md"), reverse=True) if (SENT / stem).is_dir() else []:
        if len(texts) >= MAX_VERSIONS:
            break
        t = f.read_text(encoding="utf-8")
        if t not in texts:
            texts.append(t)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for got in pool.map(lambda t: _build(stem, t), texts):
            for k, v in got.items():
                ec.RENDERED.setdefault(k, v)
    return len(ec.RENDERED)
