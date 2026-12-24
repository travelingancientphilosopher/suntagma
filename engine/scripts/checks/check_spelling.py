#!/usr/bin/env python3
"""
Spelling, house-style consistency and grammar checks for chapter markdown.

    python3 scripts/checks/check_spelling.py                       # all chapters, Vale
    python3 scripts/checks/check_spelling.py 06-ellison-...          # one chapter
    python3 scripts/checks/check_spelling.py 06-ellison-... --lt     # + LanguageTool (grammar)
    python3 scripts/checks/check_spelling.py --vocab-candidates    # unknown words seen across chapters
    python3 scripts/checks/check_spelling.py --accept Syrianus Hegias   # add words to the shared list
    python3 scripts/checks/check_spelling.py 06-... --accept-flagged [--except worshipped des]   # accept all it flags
    python3 scripts/checks/check_spelling.py --seed-from-bib       # seed the word list from bib/volume.bib

REPORT-ONLY: nothing in chapters/ is ever modified.  Exit status is 0 unless
a tool is missing/crashes (or --strict is given and something was flagged).

How it works
------------
The chapters are pandoc markdown, which spell-checkers do not understand
([@key] citations, [^n] footnote markers, {#id .class} attribute blocks,
<!-- REVIEW --> blocks, ==[TODO]== notes, a typed bibliography full of
Italian/French/German titles ...).  Rather than convert through pandoc (which
loses source line numbers), this script blanks out everything that isn't the
author's own prose *in place*, so every position still maps straight back to
the .md file:

  * Vale gets a copy of the same length with all non-prose replaced by spaces
    (and italic runs too: titles and transliterated Greek/Arabic/Latin terms
    are italicised by convention, which removes most false positives).
    Vale does spelling (shared vocabulary + en-US/en-GB dictionaries),
    repeated words, and the house-style consistency rules in
    style/vale/styles/House/.
  * LanguageTool (optional, --lt) gets a "grammar view": citations become
    "(Cite)" / "Author", footnote markers vanish, Greek/Hebrew/Arabic runs
    become "X", italics are kept (they are ordinary words for grammar), and a
    position map takes every match back to its line and column in the .md.

Per-chapter language: `lang: en-US`, `en-GB` or `en-GB-oxendict` (British
with -ize) in the chapter's YAML frontmatter; otherwise --lang (default en-US).  Note that pandoc also uses
`lang` to set the proofing language of the docx it builds.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import collections
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import CHAPTERS, chapter_files
VALE_INI = ROOT / "style" / "vale" / "vale.ini"


def vocab_name(ini: Path) -> str:
    """The shared word list's folder: `Vocab = ...` in the project's vale.ini (older projects use another name)."""
    try:
        m = re.search(r"^\s*Vocab\s*=\s*(\S+)", ini.read_text(encoding="utf-8"), re.M)
    except OSError:
        m = None
    return m.group(1) if m else "House"


VOCAB = ROOT / "style" / "vale" / "styles" / "config" / "vocabularies" / vocab_name(VALE_INI) / "accept.txt"
LT_DISABLED = ROOT / "style" / "languagetool" / "disabled-rules.txt"
from project import BIB

SUPPORTED_LANGS = {"en-us": "en-US", "en-gb": "en-GB", "en-gb-oxendict": "en-GB-oxendict"}
LT_LANG = {"en-US": "en-US", "en-GB": "en-GB", "en-GB-oxendict": "en-GB"}   # LanguageTool has no Oxford variant

# ---------------------------------------------------------------------------
# Locating prose: which lines/characters of the .md are the author's own text
# ---------------------------------------------------------------------------

FM_RE = re.compile(r"\A---[ \t]*\r?\n(.*?\r?\n)(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)", re.S)
FM_KEEP_KEYS = ("title", "subtitle", "abstract")
FM_KEY_RE = re.compile(r"^(?P<key>[A-Za-z_-]+):[ \t]*(?P<val>.*?)[ \t]*$")
HEAD_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
FN_DEF_RE = re.compile(r"^\[\^[^\]\s]+\]:")
FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
DIV_RE = re.compile(r"^[ \t]*:{3,}")
BIB_HEADING_RE = re.compile(
    r"^(?:bibliograph\w*|references?|works cited|primary sources|secondary sources|abbreviations)$", re.I
)


def _heading_text(raw: str) -> str:
    raw = re.sub(r"\{[^}]*\}", "", raw)           # {.unnumbered}
    raw = re.sub(r"[*_`]", "", raw)               # **Bibliography**
    return raw.strip().rstrip("#").strip().rstrip(":").strip()


def _frontmatter_ranges(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Character ranges of the frontmatter values worth checking (title,
    subtitle, abstract); everything else (bibliography:, nocite:, ...) is
    skipped."""
    ranges: list[tuple[int, int]] = []
    lines = text[start:end].splitlines(keepends=True)
    offs = []
    p = start
    for ln in lines:
        offs.append(p)
        p += len(ln)
    i = 0
    while i < len(lines):
        raw = lines[i].rstrip("\r\n")
        m = FM_KEY_RE.match(raw)
        if m and m.group("key") in FM_KEEP_KEYS:
            val = m.group("val")
            vstart = offs[i] + raw.index(":") + 1
            vstart += len(raw[raw.index(":") + 1:]) - len(raw[raw.index(":") + 1:].lstrip())
            vend = offs[i] + len(raw.rstrip())
            if val[:1] in ("|", ">"):
                # block scalar: following indented lines
                j = i + 1
                while j < len(lines) and (lines[j].startswith((" ", "\t")) or not lines[j].strip()):
                    if lines[j].strip():
                        ranges.append((offs[j], offs[j] + len(lines[j].rstrip("\r\n"))))
                    j += 1
                i = j
                continue
            if val[:1] in ("'", '"'):
                q = val[0]
                vstart += 1
                if val.endswith(q) and len(val) > 1:
                    vend -= 1
            if vend > vstart:
                ranges.append((vstart, vend))
            # indented continuation lines of a plain/quoted scalar
            j = i + 1
            while j < len(lines) and lines[j].startswith((" ", "\t")) and not lines[j].lstrip().startswith("- "):
                ranges.append((offs[j], offs[j] + len(lines[j].rstrip("\r\n"))))
                j += 1
            i = j
            continue
        i += 1
    return ranges


def prose_ranges(text: str) -> tuple[list[tuple[int, int]], set[int]]:
    """Return (ranges, heading_newlines): the character ranges that are
    prose, and the indexes of the '\\n' ending each heading line."""
    ranges: list[tuple[int, int]] = []
    headings: set[int] = set()
    pos = 0
    m = FM_RE.match(text)
    if m:
        ranges.extend(_frontmatter_ranges(text, 0, m.end()))
        pos = m.end()

    in_fence = None
    in_bib = False
    bib_level = 0
    in_fn = False
    div_depth = 0
    foreign_at = 0
    p = pos
    for line in text[pos:].splitlines(keepends=True):
        s, e = p, p + len(line)
        p = e
        bare = line.rstrip("\r\n")
        fm = FENCE_RE.match(bare)
        if in_fence:
            if fm and fm.group(1)[0] == in_fence[0] and len(fm.group(1)) >= len(in_fence):
                in_fence = None
            continue
        if fm:
            in_fence = fm.group(1)
            continue
        hm = HEAD_RE.match(bare)
        if hm:
            level = len(hm.group(1))
            title = _heading_text(hm.group(2))
            if BIB_HEADING_RE.match(title):
                if not in_bib:
                    in_bib, bib_level = True, level
            elif in_bib and level <= bib_level:
                in_bib = False
            if in_bib:
                continue
            if line.endswith("\n"):
                headings.add(e - 1)
        if in_bib:
            if FN_DEF_RE.match(bare):
                in_fn = True
            elif not bare.strip():
                in_fn = False
            if not in_fn:
                continue
        if DIV_RE.match(bare):
            if re.fullmatch(r"[ \t]*:{3,}[ \t]*", bare):          # closing fence
                if foreign_at == div_depth:
                    foreign_at = 0
                div_depth = max(0, div_depth - 1)
            else:                                                 # opening fence
                div_depth += 1
                lm = re.search(r"\blang\s*=\s*[\"']?([A-Za-z][A-Za-z-]*)", bare)
                if lm and not foreign_at and not re.fullmatch(r"en(?:-[A-Za-z]+)*", lm.group(1)):
                    foreign_at = div_depth
            continue
        if foreign_at:
            continue                     # inside ::: {lang=fr} ... :::
        if ranges and ranges[-1][1] == s:
            ranges[-1] = (ranges[-1][0], e)
        else:
            ranges.append((s, e))
    return ranges, headings


# ---------------------------------------------------------------------------
# Inline masking
# ---------------------------------------------------------------------------

_NONLATIN = (
    "Ͱ-Ͽἀ-῿"   # Greek, polytonic
    "֐-׿"                # Hebrew
    "؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿"  # Arabic
    "܀-ݏ"                # Syriac
)

INLINE_RE = re.compile(
    r"""
    (?P<comment><!--[\s\S]*?-->)
  | (?P<hr>^[ \t]*(?:[-=+|:][ \t]*){3,}$)
  | (?P<fnlabel>^\[\^[^\]\s]+\]:[ \t]*)
  | (?P<noteref>\[\^[^\]\s]+\])
  | (?P<todo>==\[[\s\S]*?\]==)
  | (?P<mark>==)
  | (?P<citebr>\[[^\[\]]*@[A-Za-z_][^\[\]]*\])
  | (?P<foreign>\[[^\[\]]*\]\{[^{}\n]*\blang\s*=\s*["']?(?!en\b)[A-Za-z][A-Za-z-]*["']?[^{}\n]*\})
  | (?P<citenar>(?<![\w])@[A-Za-z_]\w*(?:[:.\#$%&\-+?<>~/]\w+)*(?:[ \t]*\[(?!\^)[^\[\]\n]*\])?)
  | (?P<link>\[(?P<ltext>[^\[\]\n]*)\]\((?P<lurl>[^()\s]*)(?:[ \t]+"[^"\n]*")?\))
  | (?P<attr>\{[^{}\n]*\})
  | (?P<code>`[^`\n]+`)
  | (?P<url><?(?:https?://|www\.)[^\s<>)\]]+>?)
  | (?P<dash3>---)
  | (?P<dash2>--)
  | (?P<bold>\*\*|__)
  | (?P<ital>(?<![*\w])\*(?![*\s])(?:(?!\n[ \t]*\n)[^*])+?(?<!\s)\*(?![*\w]))
  | (?P<ital_u>(?<![\w_])_(?![_\s])(?:(?!\n[ \t]*\n)[^_])+?(?<!\s)_(?![\w_]))
  | (?P<esc>\\(?=[^\w\s])|\\(?=\r?\n))
  | (?P<nonlatin>(?:[""" + _NONLATIN + r"""]|(?<=[""" + _NONLATIN + r"""])['\u2019\u02BC])+(?:[ \t]+(?:[""" + _NONLATIN + r"""]|(?<=[""" + _NONLATIN + r"""])['\u2019\u02BC])+)*)
  | (?P<digitword>\b\w*\d\w*\b)
  | (?P<yamlq>''s?\b|'')
  | (?P<poss>(?<=\w)[’']s\b)
  | (?P<linemark>^[ \t]{0,3}(?:>[ \t]?)+|^[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+|^\#{1,6}[ \t]+)
  | (?P<pipe>\|)
    """,
    re.X | re.M,
)


@dataclass
class Views:
    spell: str                      # same length as the source; non-prose blanked
    gram: str                       # cleaned text for grammar checking
    gmap: list[int]                 # gram index -> source index (len(gram)+1)
    placeholders: list[tuple[int, int]] = field(default_factory=list)  # in gram


def build_views(text: str) -> Views:
    ranges, headings = prose_ranges(text)
    spell = [c if c in "\r\n" else " " for c in text]
    gram: list[str] = []
    gmap: list[int] = []
    ph: list[tuple[int, int]] = []

    def emit(s: str, src: int, placeholder: bool = False) -> None:
        if placeholder and s:
            ph.append((len(gram), len(gram) + len(s)))
        for ch in s:
            gram.append(ch)
            gmap.append(src)

    def newlines_in(a: int, b: int) -> None:
        for i in range(a, b):
            if text[i] == "\n":
                emit("\n\n" if i in headings else "\n", i)

    def keep(a: int, b: int) -> None:
        for i in range(a, b):
            spell[i] = text[i]
            if text[i] == "\n":
                emit("\n\n" if i in headings else "\n", i)
            else:
                emit(text[i], i)

    cursor = 0
    for (a, b) in ranges:
        newlines_in(cursor, a)           # keep paragraph structure across skipped regions
        pos = a
        for m in INLINE_RE.finditer(text, a, b):
            if m.start() > pos:
                keep(pos, m.start())
            pos = m.end()
            s, e = m.start(), m.end()
            kind = m.lastgroup
            if m.group("link") is not None:
                kind = "link"
            # Constructs removed from the middle of a sentence leave a filler of
            # "~" in the Vale copy rather than spaces, so that "the *qa'im* the"
            # is not reported as a repeated "the".  (Vale ignores it as a word.)
            if kind in ("ital", "ital_u", "nonlatin", "foreign", "citebr", "citenar") or (
                kind == "link" and m.group("lurl").startswith("#")
            ):
                for i in range(s, e):
                    if text[i] not in "\r\n":
                        spell[i] = "~"
            if kind in ("comment", "todo", "attr", "code", "url", "noteref", "mark", "bold", "esc", "linemark", "hr"):
                newlines_in(s, e)
            elif kind == "fnlabel":
                emit("\n\n", s)
            elif kind == "citebr":
                emit("(Cite)", s, placeholder=True); newlines_in(s, e)
            elif kind == "citenar":
                emit("Author", s, placeholder=True); newlines_in(s, e)
            elif kind == "link":
                lt0, lt1 = m.start("ltext"), m.end("ltext")
                if m.group("lurl").startswith("#"):
                    emit("1", s, placeholder=True)
                else:
                    keep(lt0, lt1)
            elif kind == "dash3":
                emit("—", s)
            elif kind == "dash2":
                emit("–", s)
            elif kind in ("ital", "ital_u"):
                for i in range(s + 1, e - 1):     # content kept for grammar, blanked for spelling
                    if text[i] == "\n":
                        emit("\n", i)
                    else:
                        emit(text[i], i)
            elif kind in ("nonlatin", "foreign"):
                emit("X", s, placeholder=True); newlines_in(s, e)
            elif kind == "yamlq":            # '' is YAML's way of writing ' inside a single-quoted value (the abstract)
                emit("'", s)
                for i in range(s + 2, e):
                    emit(text[i], i)
            elif kind in ("digitword", "poss"):
                for i in range(s, e):
                    emit(text[i], i)
            elif kind == "pipe":
                emit(" ", s)
            else:
                keep(s, e)
        if pos < b:
            keep(pos, b)
        cursor = b
    newlines_in(cursor, len(text))
    gmap.append(len(text))
    return Views("".join(spell), "".join(gram), gmap, ph)


# ---------------------------------------------------------------------------
# Chapters
# ---------------------------------------------------------------------------

@dataclass
class Chapter:
    id: str
    path: Path
    text: str
    lang: str
    views: Views | None = None
    lines: list[str] = field(default_factory=list)


def _warn(msg: str) -> None:
    print(msg, file=sys.stderr)


def chapter_lang(text: str, default: str, warn=_warn, ident: str = "") -> str:
    m = FM_RE.match(text)
    if not m:
        return default
    lm = re.search(r"^lang:[ \t]*[\"']?([A-Za-z_-]+)", m.group(1), re.M)
    if not lm:
        return default
    raw = lm.group(1).replace("_", "-").lower()
    if raw == "en":
        return default
    if raw in SUPPORTED_LANGS:
        return SUPPORTED_LANGS[raw]
    warn(f"note: {ident}: lang '{lm.group(1)}' is not supported here (en-US / en-GB / en-GB-oxendict); using {default}")
    return default


def resolve_chapters(ids: list[str], default_lang: str, force_lang: bool = False) -> list[Chapter]:
    if ids:
        paths = []
        for i in ids:
            cand = Path(i)
            if not cand.exists():
                cand = CHAPTERS / (i if i.endswith(".md") else i + ".md")
            if not cand.exists():
                sys.exit(f"error: no such chapter: {i}")
            paths.append(cand)
    else:
        paths = sorted(p for p in chapter_files() if not p.stem.endswith("_reviewed"))
    out = []
    for p in paths:
        text = p.read_text(encoding="utf-8")
        ch = Chapter(p.stem, p, text, default_lang if force_lang else chapter_lang(text, default_lang, ident=p.stem))
        ch.lines = text.split("\n")
        ch.views = build_views(text)
        out.append(ch)
    return out


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------

@dataclass
class Finding:
    tool: str           # "vale" | "lt"
    rule: str
    line: int
    col: int
    match: str
    message: str
    suggestions: list[str] = field(default_factory=list)

    @property
    def is_spelling(self) -> bool:
        return self.tool == "vale" and "Spelling" in self.rule


def locate(text: str, idx: int) -> tuple[int, int]:
    line = text.count("\n", 0, idx) + 1
    col = idx - (text.rfind("\n", 0, idx) + 1) + 1
    return line, col


# ---------------------------------------------------------------------------
# Vale
# ---------------------------------------------------------------------------

def find_vale() -> str | None:
    return os.environ.get("VALE") or shutil.which("vale")


def run_vale(vale: str, chapters: list[Chapter]) -> dict[str, list[Finding]]:
    results: dict[str, list[Finding]] = {c.id: [] for c in chapters}
    with tempfile.TemporaryDirectory(prefix="visions-spell-") as td:
        files = {}
        for c in chapters:
            p = Path(td) / f"{c.id}.{c.lang}.txt"
            p.write_text(c.views.spell, encoding="utf-8")
            files[str(p)] = c
        proc = subprocess.run(
            [vale, "--config", str(VALE_INI), "--output=JSON", "--no-exit", *files],
            capture_output=True, text=True,
        )
        if proc.returncode not in (0, 1) or not proc.stdout.strip().startswith("{"):
            sys.exit(f"error: vale failed (exit {proc.returncode}):\n{proc.stdout}{proc.stderr}")
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
        for fname, alerts in data.items():
            c = files.get(fname) or next((v for k, v in files.items() if Path(k).name == Path(fname).name), None)
            if c is None:
                continue
            for a in alerts:
                line = a["Line"]
                src = c.lines[line - 1] if 0 < line <= len(c.lines) else ""
                match = a.get("Match", "")
                col = a["Span"][0]
                if match:
                    k = src.find(match, max(0, col - 1 - 3))
                    if k < 0:
                        k = src.find(match)
                    if k >= 0:
                        col = k + 1
                results[c.id].append(Finding("vale", a["Check"], line, col, match, a["Message"]))
    return results


# ---------------------------------------------------------------------------
# LanguageTool
# ---------------------------------------------------------------------------

class LTError(RuntimeError):
    pass


class LanguageTool:
    def __init__(self, url: str, proc: subprocess.Popen | None = None):
        self.url = url.rstrip("/")
        self.proc = proc

    @staticmethod
    def _ping(url: str, timeout: float = 2.0) -> bool:
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/v2/languages", timeout=timeout) as r:
                return r.status == 200
        except Exception:
            return False

    @classmethod
    def connect(cls, url: str | None) -> "LanguageTool":
        url = url or os.environ.get("LT_URL")
        if url:
            if not cls._ping(url, 5):
                raise LTError(f"no LanguageTool server answering at {url}")
            return cls(url)
        if cls._ping("http://localhost:8081"):
            return cls("http://localhost:8081")
        cmd = None
        env_cmd = os.environ.get("LT_SERVER")
        if env_cmd:
            cmd = env_cmd.split()
        elif shutil.which("languagetool-server"):
            cmd = [shutil.which("languagetool-server")]
        elif os.environ.get("LT_HOME") and (Path(os.environ["LT_HOME"]) / "languagetool-server.jar").exists():
            cmd = ["java", "-cp", str(Path(os.environ["LT_HOME"]) / "languagetool-server.jar"),
                   "org.languagetool.server.HTTPServer"]
        if not cmd:
            raise LTError(
                "LanguageTool not found.  Install it (macOS: `brew install languagetool`), or point "
                "LT_URL at a running server, or LT_HOME at an unzipped LanguageTool folder."
            )
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        proc = subprocess.Popen([*cmd, "--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        base = f"http://127.0.0.1:{port}"
        t0 = time.time()
        while time.time() - t0 < 120:
            if proc.poll() is not None:
                raise LTError("LanguageTool server exited at startup (is Java installed?)")
            if cls._ping(base):
                return cls(base, proc)
            time.sleep(0.5)
        proc.terminate()
        raise LTError("timed out waiting for the LanguageTool server to start")

    def close(self) -> None:
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except Exception:
                self.proc.kill()

    def check(self, text: str, lang: str, disabled_rules: list[str], disabled_cats: list[str], picky: bool) -> list[dict]:
        params = {"language": lang, "text": text, "enabledOnly": "false"}
        if disabled_rules:
            params["disabledRules"] = ",".join(disabled_rules)
        if disabled_cats:
            params["disabledCategories"] = ",".join(disabled_cats)
        if picky:
            params["level"] = "picky"
        req = urllib.request.Request(self.url + "/v2/check", data=urllib.parse.urlencode(params).encode("utf-8"))
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.load(r).get("matches", [])
        except urllib.error.HTTPError as e:
            raise LTError(f"LanguageTool error {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")


def load_lt_disabled() -> tuple[list[str], list[str]]:
    rules, cats = [], []
    if LT_DISABLED.exists():
        for raw in LT_DISABLED.read_text(encoding="utf-8").splitlines():
            s = raw.split("#", 1)[0].strip()
            if not s:
                continue
            if s.upper().startswith("CAT:"):
                cats.append(s[4:].strip())
            else:
                rules.append(s)
    return rules, cats


def _u16_to_cp(s: str, off: int) -> int:
    """LanguageTool offsets count UTF-16 code units; convert to Python indexes."""
    if all(ord(c) < 0x10000 for c in s):
        return off
    units = 0
    for i, c in enumerate(s):
        if units >= off:
            return i
        units += 2 if ord(c) >= 0x10000 else 1
    return len(s)


def chunk_paragraphs(text: str, limit: int = 12000) -> list[tuple[int, str]]:
    """Split on blank lines into chunks of at most ~limit chars.  Returns
    (start offset in text, chunk text)."""
    chunks, start, cur_start = [], 0, 0
    for m in re.finditer(r"\n[ \t]*\n", text):
        end = m.end()
        if end - cur_start > limit and start > cur_start:
            chunks.append((cur_start, text[cur_start:start]))
            cur_start = start
        start = end
    chunks.append((cur_start, text[cur_start:]))
    return chunks


def run_lt(lt: LanguageTool, chapters: list[Chapter], extra_disabled: list[str], picky: bool) -> dict[str, list[Finding]]:
    rules, cats = load_lt_disabled()
    rules = rules + extra_disabled
    results: dict[str, list[Finding]] = {}
    for c in chapters:
        out: list[Finding] = []
        v = c.views
        for base, chunk in chunk_paragraphs(v.gram):
            if not chunk.strip():
                continue
            for m in lt.check(chunk, LT_LANG[c.lang], rules, cats, picky):
                off = _u16_to_cp(chunk, m["offset"])
                ln = _u16_to_cp(chunk[off:], m["length"])
                g0, g1 = base + off, base + off + ln
                if any(g0 < pe and g1 > ps for ps, pe in v.placeholders):
                    continue          # flagged text involves a placeholder we inserted
                src0 = v.gmap[min(g0, len(v.gmap) - 1)]
                line, col = locate(c.text, src0)
                out.append(Finding(
                    "lt", m["rule"]["id"], line, col, v.gram[g0:g1], m["message"],
                    [r["value"] for r in m.get("replacements", [])[:3]],
                ))
        results[c.id] = out
    return results


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def _ctx(ch: Chapter, f: Finding, width: int = 45) -> str:
    src = ch.lines[f.line - 1] if 0 < f.line <= len(ch.lines) else ""
    a = max(0, f.col - 1 - width)
    b = min(len(src), f.col - 1 + max(len(f.match), 1) + width)
    s = src[a:b].replace("\t", " ").strip()
    return ("…" if a > 0 else "") + s + ("…" if b < len(src) else "")


def report(ch: Chapter, findings: list[Finding], verbose: bool) -> str:
    spelling = [f for f in findings if f.is_spelling]
    other = sorted((f for f in findings if not f.is_spelling), key=lambda f: (f.line, f.col))
    out = [f"== {ch.id}  [{ch.lang}]  {len(spelling)} unknown-word hits, {len(other)} other"]
    if spelling:
        groups: dict[str, list[Finding]] = collections.defaultdict(list)
        for f in spelling:
            groups[f.match].append(f)
        # lowercase first (likely typos / terms), then Capitalized (likely names)
        order = sorted(groups.items(), key=lambda kv: (kv[0][:1].isupper(), kv[1][0].line, kv[0]))
        out.append("  unknown words (lowercase first; Capitalized ones are usually names -- see --vocab-candidates):")
        for word, fs in order:
            lines = sorted({f.line for f in fs})
            shown = ", ".join(str(n) for n in lines[:6]) + (", ..." if len(lines) > 6 else "")
            out.append(f"    {word:<24} x{len(fs):<3} line {shown}")
            if len(fs) == 1 or verbose:
                out.append(f"        {_ctx(ch, fs[0])}")
    if other:
        out.append("  other:")
        for f in other:
            tag = f"{'Vale' if f.tool == 'vale' else 'LT'}/{f.rule.split('.')[-1]}"
            sug = f"  -> {', '.join(f.suggestions)}" if f.suggestions else ""
            out.append(f"    line {f.line}: [{tag}] {f.message}{sug}")
            out.append(f"        {_ctx(ch, f)}")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Shared vocabulary
# ---------------------------------------------------------------------------

def read_vocab() -> list[str]:
    if not VOCAB.exists():
        return []
    return [w.strip() for w in VOCAB.read_text(encoding="utf-8").splitlines() if w.strip()]


def write_vocab(words) -> None:
    seen: dict[str, str] = {}
    for w in words:
        seen.setdefault(w.lower() + "\0" + w, w)
    VOCAB.parent.mkdir(parents=True, exist_ok=True)
    VOCAB.write_text("\n".join(sorted(set(words), key=lambda w: (w.lower(), w))) + "\n", encoding="utf-8")


def accept_words(words: list[str]) -> None:
    cur = read_vocab()
    new = [w for w in words if w not in cur]
    write_vocab(cur + new)
    print(f"added {len(new)} word(s) to {VOCAB.relative_to(ROOT)} ({len(words) - len(new)} already present)")


def seed_from_bib() -> None:
    if not BIB.exists():
        sys.exit(f"error: {BIB} not found")
    text = BIB.read_text(encoding="utf-8")
    words: set[str] = set()

    def add_name(tok: str) -> None:
        tok = tok.strip("{}.,;:()\"' ")
        if "\\" in tok or not tok or any(ch.isdigit() for ch in tok):
            return
        for part in re.split(r"[\s{}]+", tok):
            part = part.strip(".,;:()\"'-")
            if "." in part or len(part) < 3 or not part[0].isalpha():
                continue                     # initials ("R.M."), particles, junk
            if part.lower() in ("and", "the", "van", "von", "der", "den", "del", "della", "dos", "des", "las", "los"):
                continue
            words.add(part)

    for m in re.finditer(r"^\s*(?:author|editor|translator|commentator)\s*=\s*(?P<v>\{(?:[^{}]|\{[^{}]*\})*\}|\"[^\"]*\")", text, re.M | re.I):
        v = m.group("v")[1:-1]
        for person in re.split(r"\s+and\s+", v):
            if "family=" in person:          # biblatex name-part syntax: family=X, given=Y, prefix=...
                for _k, val in re.findall(r"(family|given)=([^,]+)", person):
                    add_name(val)
            else:
                for part in re.split(r"[,\s]+", person):
                    add_name(part)
    for m in re.finditer(r"^@\w+\{([^,\s]+),", text, re.M):      # Plato-Opera-Burnet -> Plato, Opera, Burnet
        for seg in m.group(1).split("-"):
            if re.fullmatch(r"[A-Z][a-z]{3,}", seg):
                words.add(seg)
    cur = read_vocab()
    added = [w for w in words if w not in cur]
    write_vocab(cur + added)
    print(f"seeded {len(added)} name(s) from {BIB.relative_to(ROOT)} into {VOCAB.relative_to(ROOT)}")


def vocab_candidates(all_results: dict[str, list[Finding]]) -> str:
    per_word: dict[str, dict[str, int]] = collections.defaultdict(lambda: collections.defaultdict(int))
    for cid, fs in all_results.items():
        for f in fs:
            if f.is_spelling:
                per_word[f.match][cid] += 1
    rows = sorted(per_word.items(), key=lambda kv: (-len(kv[1]), -sum(kv[1].values()), kv[0].lower()))
    out = ["Unknown words across the checked chapters (not yet in the shared word list).",
           "Accept the ones that are correct with:  make spell-accept WORDS=\"Word1 Word2 ...\"",
           ""]
    out.append(f"{'word':<26}{'chapters':>9}{'hits':>6}   in")
    for w, d in rows:
        ids = ", ".join(sorted(k.split("-")[0] for k in d))
        out.append(f"{w:<26}{len(d):>9}{sum(d.values()):>6}   {ids}")
    out.append("")
    out.append(f"{len(rows)} distinct words.")
    return "\n".join(out)


# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("chapters", nargs="*", help="chapter ids (default: all in chapters/)")
    ap.add_argument("--lang", default="en-US", choices=["en-US", "en-GB", "en-GB-oxendict"], help="language for chapters without `lang:` in their frontmatter")
    ap.add_argument("--force-lang", action="store_true", help="check every chapter in --lang, ignoring the `lang:` in its frontmatter")
    ap.add_argument("--lt", action="store_true", help="also run LanguageTool (grammar)")
    ap.add_argument("--lt-url", help="use this LanguageTool server instead of starting one (or set LT_URL)")
    ap.add_argument("--lt-disable", action="append", default=[], metavar="RULE", help="extra LanguageTool rule ids to disable")
    ap.add_argument("--lt-picky", action="store_true", help="LanguageTool 'picky' level (more style hints)")
    ap.add_argument("--no-vale", action="store_true", help="skip Vale")
    ap.add_argument("--vocab-candidates", action="store_true", help="list unknown words across chapters, ranked, for adding to the shared word list")
    ap.add_argument("--accept", nargs="+", metavar="WORD", help="add words to the shared word list and exit")
    ap.add_argument("--accept-flagged", action="store_true", help="add EVERY unknown word currently flagged in the chosen chapter(s) to the shared word list (shows the list and asks first)")
    ap.add_argument("--except", dest="except_words", nargs="+", default=[], metavar="WORD", help="with --accept-flagged: words to leave flagged")
    ap.add_argument("--yes", action="store_true", help="with --accept-flagged: don't ask for confirmation")
    ap.add_argument("--seed-from-bib", action="store_true", help="add author/editor names (and primary-source keys) from bib/volume.bib to the word list, and exit")
    ap.add_argument("--json", action="store_true", help="print the findings as JSON (used by the app); with --vocab-candidates, the unknown-word table as JSON")
    ap.add_argument("--out", help="also write one report per chapter into this directory")
    ap.add_argument("-v", "--verbose", action="store_true", help="show context for every occurrence of an unknown word")
    ap.add_argument("--strict", action="store_true", help="exit 1 if anything was flagged")
    ap.add_argument("--debug-dir", help="write each chapter's masked views here (for debugging the masking)")
    a = ap.parse_args()

    if a.accept:
        accept_words(a.accept)
        return 0
    if a.seed_from_bib:
        seed_from_bib()
        return 0

    chapters = resolve_chapters(a.chapters, a.lang, a.force_lang)
    if not chapters:
        sys.exit("no chapters found")
    if a.debug_dir:
        d = Path(a.debug_dir); d.mkdir(parents=True, exist_ok=True)
        for c in chapters:
            (d / f"{c.id}.spell.txt").write_text(c.views.spell, encoding="utf-8")
            (d / f"{c.id}.gram.txt").write_text(c.views.gram, encoding="utf-8")

    findings: dict[str, list[Finding]] = {c.id: [] for c in chapters}
    if not a.no_vale:
        vale = find_vale()
        if not vale:
            sys.exit("error: Vale not found.  Install it (macOS: `brew install vale`) or set $VALE to its path.")
        for cid, fs in run_vale(vale, chapters).items():
            findings[cid] += fs

    if a.vocab_candidates:
        if a.json:
            per: dict[str, dict[str, list]] = collections.defaultdict(dict)
            by_id = {c.id: c for c in chapters}
            for cid, fs in findings.items():
                for f in fs:
                    if f.is_spelling:
                        d = per[f.match].setdefault(cid, [0, _ctx(by_id[cid], f)])
                        d[0] += 1
            rows = sorted(per.items(), key=lambda kv: (-len(kv[1]), -sum(v[0] for v in kv[1].values()), kv[0].lower()))
            print(json.dumps({"words": [{"word": w, "chapters": sorted(d), "hits": sum(v[0] for v in d.values()),
                                         "context": next(iter(d.values()))[1]} for w, d in rows]}, ensure_ascii=False))
        else:
            print(vocab_candidates(findings))
        return 0

    if a.accept_flagged:
        flagged = sorted({f.match for fs in findings.values() for f in fs if f.is_spelling}, key=lambda w: (w.lower(), w))
        skipped = [w for w in flagged if not re.fullmatch(r"[\w'\u2019-]+", w)]
        words = [w for w in flagged if w not in a.except_words and w not in skipped]
        if skipped:
            print("not added (unusual characters; add by hand if wanted): " + ", ".join(skipped))
        if not words:
            print("nothing to accept")
            return 0
        print(f"{len(words)} word(s) would be added to the shared word list:\n  " + "  ".join(words))
        if not a.yes:
            if not sys.stdin.isatty():
                sys.exit("not a terminal -- re-run with --yes to confirm")
            if input("Add them all? Only do this once real typos are fixed [y/N] ").strip().lower() not in ("y", "yes"):
                print("nothing added")
                return 0
        accept_words(words)
        return 0

    lt = None
    if a.lt:
        try:
            lt = LanguageTool.connect(a.lt_url)
            for cid, fs in run_lt(lt, chapters, a.lt_disable, a.lt_picky).items():
                findings[cid] += fs
        except LTError as e:
            print(f"warning: LanguageTool skipped: {e}", file=sys.stderr)
        finally:
            if lt:
                lt.close()

    if a.json:
        res = []
        for c in chapters:
            fs = findings[c.id]
            groups: dict[str, list[Finding]] = collections.defaultdict(list)
            for f in fs:
                if f.is_spelling:
                    groups[f.match].append(f)
            res.append({
                "id": c.id, "lang": c.lang,
                "spelling": [{"word": w, "count": len(x), "lines": sorted({f.line for f in x}), "context": _ctx(c, x[0]),
                              "contexts": [_ctx(c, f) for f in x[:5]]}
                             for w, x in sorted(groups.items(), key=lambda kv: (kv[0][:1].isupper(), kv[1][0].line, kv[0]))],
                "other": [{"tool": f.tool, "rule": f.rule, "line": f.line, "col": f.col, "match": f.match, "message": f.message,
                           "suggestions": f.suggestions, "context": _ctx(c, f)}
                          for f in sorted((f for f in fs if not f.is_spelling), key=lambda f: (f.line, f.col))],
            })
        print(json.dumps({"chapters": res, "lt": lt is not None, "vale": not a.no_vale}, ensure_ascii=False))
        return 0

    total = 0
    outdir = Path(a.out) if a.out else None
    if outdir:
        outdir.mkdir(parents=True, exist_ok=True)
    for c in chapters:
        fs = findings[c.id]
        total += len(fs)
        if not fs:
            print(f"== {c.id}  [{c.lang}]  clean")
            continue
        text = report(c, fs, a.verbose)
        print(text)
        print()
        if outdir:
            (outdir / f"{c.id}.txt").write_text(text + "\n", encoding="utf-8")
    return 1 if (a.strict and total) else 0


if __name__ == "__main__":
    sys.exit(main())
