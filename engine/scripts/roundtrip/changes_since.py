#!/usr/bin/env python3
"""
changes_since.py --- what changed in a chapter since its baseline (or since what was last sent).

Compares the chapter's markdown with an earlier version and reports, paragraph by paragraph and footnote by footnote:
  * the text changes (words added and removed);
  * the citation changes, by key: a source added or removed, or the same source with a different page/locator
    (`rowson1988, p. 75`  ->  `rowson1988, p. 73`), and whether the key is already in the bibliography file.
Internal review comments (<!-- ... -->) are left out, so what you see is what an author would see.

    python3 scripts/roundtrip/changes_since.py --id 11-halvorsen-al-farabi                  # text report, vs the baseline
    python3 scripts/roundtrip/changes_since.py --id 11-halvorsen-al-farabi --since sent     # vs the newest sent-version snapshot
    python3 scripts/roundtrip/changes_since.py --id 11-halvorsen-al-farabi --format html    # a page to open (build/changes/<id>.html)
    python3 scripts/roundtrip/changes_since.py --id 11-halvorsen-al-farabi --format json    # for the web interface

--since takes: baseline (the default), a date or time (2026-12-02, "2026-12-02 22:30", yesterday, "6 hours ago"), sent (newest snapshot in sent/<id>/), a path to a .md file, or a git ref
(commit, tag, HEAD~3 ...).

Nothing is written except the html/json output file.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import difflib
from collections import Counter
import html
import json
import re
import shutil
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from project import ROOT, CHAPTERS, BIB, SENT, BUILD, STYLE, make_target

FRONT = re.compile(r"\A---\n.*?\n---\n", re.S)
COMMENT = re.compile(r"<!--.*?-->", re.S)
FN_REF = re.compile(r"\[\^([^\]\s]+)\](?!:)")
FN_DEF = re.compile(r"^\[\^([^\]\s]+)\]:\s*")
CITE_GROUP = re.compile(r"\[[^\[\]]*@[^\[\]]*\]")
KEY = r"[A-Za-z0-9_](?:[\w:.#$%&\-+?<>~/]*\w)?"
TOKEN = re.compile(r"\[[^\[\]]*@[^\[\]]*\]|\[\^[^\]\s]+\]|\w+|\s+|.", re.S)


# ---------------------------------------------------------------- parsing
@dataclass
class Block:
    kind: str            # para | heading | table | def
    text: str
    key: str | None = None   # footnote key, for defs

    @property
    def norm(self) -> str:
        return re.sub(r"\s+", " ", self.text).strip()


def parse(md: str, keep_comments: bool = False) -> list[Block]:
    md = FRONT.sub("", md, 1)
    if not keep_comments:
        md = COMMENT.sub("", md)
    out: list[Block] = []
    for chunk in re.split(r"\n[ \t]*\n", md.strip("\n")):
        if not chunk.strip():
            continue
        s = chunk.strip("\n")
        if out and out[-1].kind == "def" and re.match(r"^( {4}|\t)", s):      # continuation of a footnote
            out[-1].text += " ¶ " + s.strip()
            continue
        m = FN_DEF.match(s)
        if m:
            out.append(Block("def", s[m.end():], m.group(1)))
        elif s.startswith("#"):
            out.append(Block("heading", re.sub(r"[*_]", "", s.lstrip("#")).strip()))
        elif s.startswith(":::") and "\n" not in s:
            continue
        elif s.startswith("|") or s.startswith("+--") or s.startswith("---") or s.startswith("==="):
            out.append(Block("table", s))
        else:
            out.append(Block("para", s))
    return out


def footnote_numbers(blocks: list[Block]) -> dict[str, int]:
    """The number a footnote is printed with: the order of its first reference in the running text."""
    nums: dict[str, int] = {}
    for b in blocks:
        if b.kind == "def":
            continue
        for m in FN_REF.finditer(b.text):
            nums.setdefault(m.group(1), len(nums) + 1)
    return nums


# ---------------------------------------------------------------- citations
def cite_items(text: str) -> list[tuple[str, str]]:
    """[(key, locator)] for every citation in the text: `[@a, p. 3; @b]` and bare `@a`."""
    items = []
    for g in CITE_GROUP.finditer(text):
        for part in g.group(0)[1:-1].split(";"):
            m = re.search(r"@(" + KEY + ")", part)
            if m:
                prefix = part[:m.start()].strip(" ,-")
                loc = part[m.end():].strip(" ,")
                items.append((m.group(1), " ".join(x for x in (prefix, loc) if x)))
    rest = CITE_GROUP.sub(" ", text)
    for m in re.finditer(r"(?<![\w@])@(" + KEY + ")", rest):
        items.append((m.group(1), ""))
    return items


def cite_diff(old: str, new: str, bibkeys: set[str]) -> list[dict]:
    o, n = defaultdict(list), defaultdict(list)
    order = []
    for k, loc in cite_items(old):
        o[k].append(loc)
        if k not in order:
            order.append(k)
    for k, loc in cite_items(new):
        n[k].append(loc)
        if k not in order:
            order.append(k)
    out = []
    for k in order:
        a, b = o.get(k, []), n.get(k, [])
        for i in range(max(len(a), len(b))):
            if i >= len(a):
                out.append({"status": "added", "key": k, "new": b[i], "in_bib": k in bibkeys})
            elif i >= len(b):
                out.append({"status": "removed", "key": k, "old": a[i], "in_bib": k in bibkeys})
            elif a[i] != b[i]:
                out.append({"status": "changed", "key": k, "old": a[i], "new": b[i], "in_bib": k in bibkeys})
    return out


# ---------------------------------------------------------------- text diff
def inline_diff(old: str, new: str) -> list[dict]:
    a, b = TOKEN.findall(re.sub(r"[ \t]+", " ", old)), TOKEN.findall(re.sub(r"[ \t]+", " ", new))   # line breaks are kept
    ka = [" " if t.isspace() else t for t in a]        # a line break where there was a space (or the reverse) is no change
    kb = [" " if t.isspace() else t for t in b]
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    parts: list = []                                  # ("eq", text) | ["chg", old, new]
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            parts.append(("eq", "".join(b[j1:j2])))
        else:
            parts.append(["chg", "".join(a[i1:i2]), "".join(b[j1:j2])])
    # a change, a few characters of unchanged text, then another change read better as ONE change
    merged: list = []
    for part in parts:
        if (part[0] == "chg" and len(merged) >= 2 and merged[-1][0] == "eq" and merged[-2][0] == "chg"
                and len(merged[-1][1].strip()) <= 4 and len(merged[-1][1].split()) <= 1):
            gap = merged.pop()[1]
            prev = merged[-1]
            prev[1] += gap + part[1]
            prev[2] += gap + part[2]
        else:
            merged.append(part)
    segs: list[dict] = []
    for part in merged:
        if part[0] == "eq":
            if part[1]:
                segs.append({"t": "eq", "text": part[1]})
        else:
            if part[1]:
                segs.append({"t": "del", "text": part[1]})
            if part[2]:
                segs.append({"t": "ins", "text": part[2]})
    return segs


def _words(s: str) -> list[str]:
    return re.findall(r"\w+", s.lower())


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _words(a), _words(b), autojunk=False).ratio()


def _bag(s: str) -> Counter:
    return Counter(_words(s))


def _dice(x: Counter, y: Counter) -> float:
    """How many words two paragraphs share, in any order (0..1). A paragraph that was reworded and reordered
    still shares most of its words with its earlier self, which the word-by-word similarity() above misses."""
    lx, ly = sum(x.values()), sum(y.values())
    return 2 * sum((x & y).values()) / (lx + ly) if lx and ly else 0.0


MATCH_MIN = 0.40    # alike enough to be the SAME paragraph, edited (shown as a word-by-word change)
GAP_MIN = 0.20      # between two matched paragraphs, one-for-one: the same paragraph even if rewritten almost entirely
JOIN_MIN = 0.80     # one new paragraph that is two old ones run together


def pair_region(olds: list[Block], news: list[Block]):
    """Pair up the blocks of a changed stretch: (old|None, new|None) or ((\"join\", o1, o2), new).

    An ordered alignment that maximizes the total likeness of the pairs (so one rewritten paragraph cannot take the
    match of another); what stays unpaired between two pairs is then paired one-for-one by position, if the
    paragraphs have at least something in common, and otherwise shown as removed / new."""
    no, nn = len(olds), len(news)
    bo, bn = [_bag(o.text) for o in olds], [_bag(n.text) for n in news]
    S = [[_dice(x, y) for y in bn] for x in bo]
    J = {}                                         # (i, j): olds[i] + olds[i+1] run together into news[j]
    for i in range(no - 1):
        both = bo[i] + bo[i + 1]
        for j in range(nn):
            if _dice(both, bn[j]) >= JOIN_MIN and S[i][j] < 0.9 and S[i + 1][j] < 0.9:
                r = similarity(olds[i].text + " ¶ " + olds[i + 1].text, news[j].text)
                if r >= JOIN_MIN:
                    J[(i, j)] = r
    best = [[0.0] * (nn + 1) for _ in range(no + 1)]
    for i in range(1, no + 1):
        for j in range(1, nn + 1):
            v = max(best[i - 1][j], best[i][j - 1])
            if S[i - 1][j - 1] >= MATCH_MIN:
                v = max(v, best[i - 1][j - 1] + S[i - 1][j - 1])
            if i >= 2 and (i - 2, j - 1) in J:
                v = max(v, best[i - 2][j - 1] + J[(i - 2, j - 1)] + 1.0)   # +1: a join beats two weak matches
            best[i][j] = v
    pairs, i, j = [], no, nn                       # trace back: (first old, old count, new)
    while i > 0 and j > 0:
        cur = best[i][j]
        if i >= 2 and (i - 2, j - 1) in J and abs(cur - (best[i - 2][j - 1] + J[(i - 2, j - 1)] + 1.0)) < 1e-9:
            pairs.append((i - 2, 2, j - 1)); i -= 2; j -= 1
        elif S[i - 1][j - 1] >= MATCH_MIN and abs(cur - (best[i - 1][j - 1] + S[i - 1][j - 1])) < 1e-9:
            pairs.append((i - 1, 1, j - 1)); i -= 1; j -= 1
        elif abs(cur - best[i - 1][j]) < 1e-9:
            i -= 1
        else:
            j -= 1
    pairs.reverse()

    res, po, pn = [], 0, 0
    for k, cnt, m in pairs + [(no, 0, nn)]:
        go, gn = list(range(po, k)), list(range(pn, m))
        if len(go) == len(gn):                     # one-for-one between two anchors: the same paragraph, rewritten
            for a_, b_ in zip(go, gn):
                if S[a_][b_] >= GAP_MIN:
                    res.append((olds[a_], news[b_]))
                else:
                    res.append((olds[a_], None))
                    res.append((None, news[b_]))
        else:
            res.extend((olds[a_], None) for a_ in go)
            res.extend((None, news[b_]) for b_ in gn)
        if cnt == 2:
            res.append((("join", olds[k], olds[k + 1]), news[m]))
        elif cnt == 1:
            res.append((olds[k], news[m]))
        po, pn = k + cnt, m + (1 if cnt else 0)
    return res


def align(old: list[Block], new: list[Block]):
    ka, kb = [b.norm for b in old], [b.norm for b in new]
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            out.extend(pair_region(old[i1:i2], new[j1:j2]))
    return out


# ---------------------------------------------------------------- the comparison
def compare(old_md: str, new_md: str, bibkeys: set[str], keep_comments: bool = False) -> dict:
    ob, nb = parse(old_md, keep_comments), parse(new_md, keep_comments)
    onum, nnum = footnote_numbers(ob), footnote_numbers(nb)
    obody, nbody = [b for b in ob if b.kind != "def"], [b for b in nb if b.kind != "def"]
    paranum = {id(b): i for i, b in enumerate([b for b in nbody if b.kind == "para"], 1)}
    oparanum = {id(b): i for i, b in enumerate([b for b in obody if b.kind == "para"], 1)}
    changes = []

    def label_body(b: Block, nums: dict) -> str:
        return f"Paragraph {nums[id(b)]}" if b.kind == "para" else ("Heading" if b.kind == "heading" else "Table")

    nidx = {id(b): i for i, b in enumerate(nbody)}
    last, pos_of, new_change, old_change, pair_new = -1, [], {}, {}, {}
    for o, n in align(obody, nbody):
        if n is not None:
            last = nidx[id(n)]
        pos_of.append(last if n is not None else last + 0.5)
        if isinstance(o, tuple):                                   # two paragraphs joined into one
            _, o1, o2 = o
            old_text, status, where = o1.text + " ¶ " + o2.text, "joined", n
        elif o is None:
            old_text, status, where = "", "added", n
        elif n is None:
            old_text, status, where = o.text, "removed", o
        else:
            old_text, status, where = o.text, "changed", n
        new_text = n.text if n is not None else ""
        nums = paranum if where is n else oparanum
        label = label_body(where, nums) if where is not None else "Paragraph"
        if status == "joined":
            label += " (two paragraphs joined)"
        elif status == "added":
            label += " (new)"
        elif status == "removed":
            label += " in the earlier version (removed)"
        changes.append({"kind": where.kind, "label": label, "status": status,
                        "segments": inline_diff(old_text, new_text), "cites": cite_diff(old_text, new_text, bibkeys)})
        if n is not None:
            new_change[nidx[id(n)]] = len(changes) - 1
        for oblk in ([o[1], o[2]] if isinstance(o, tuple) else [o] if o is not None else []):
            old_change[id(oblk)] = len(changes) - 1
            if n is not None:
                pair_new[id(oblk)] = nidx[id(n)]

    odefs = {b.key: b for b in ob if b.kind == "def"}
    ndefs = {b.key: b for b in nb if b.kind == "def"}
    keys = sorted(set(odefs) | set(ndefs), key=lambda k: (nnum.get(k, onum.get(k, 10**6)), k))
    for k in keys:
        o, n = odefs.get(k), ndefs.get(k)
        if o and n and o.norm == n.norm:
            continue
        num = nnum.get(k) or onum.get(k)
        name = f"Footnote {num}" if num else f"Footnote [{k}]"
        status = "added" if not o else ("removed" if not n else "changed")
        old_text, new_text = (o.text if o else ""), (n.text if n else "")
        changes.append({"kind": "footnote", "key": k, "label": name + (" (new)" if status == "added" else " (removed)" if status == "removed" else ""),
                        "status": status, "segments": inline_diff(old_text, new_text),
                        "cites": cite_diff(old_text, new_text, bibkeys)})

    # sections for the HTML view: every changed paragraph with the footnotes it cites underneath; a footnote whose
    # paragraph itself did not change gets a short stub of that paragraph; indices point into `changes`
    sections: dict = {}
    order = [i for i, c in enumerate(changes) if c["kind"] != "footnote"]
    for i, p in zip(order, pos_of):
        sections[("c", i)] = {"pos": p, "change": i, "notes": []}

    def host_of(key: str):
        for i, b in enumerate(nbody):
            if b.kind != "def" and key in {m.group(1) for m in FN_REF.finditer(b.text)}:
                return ("new", i)
        for b in obody:
            if key in {m.group(1) for m in FN_REF.finditer(b.text)}:
                if id(b) in pair_new:
                    return ("new", pair_new[id(b)])
                if id(b) in old_change:
                    return ("c", old_change[id(b)])
        return None

    for i, c in enumerate(changes):
        if c["kind"] != "footnote":
            continue
        key = c.get("key")
        h = host_of(key) if key else None
        if h and h[0] == "new":
            if h[1] in new_change:
                h = ("c", new_change[h[1]])
            else:
                sec = sections.setdefault(("n", h[1]), {"pos": h[1], "change": None, "notes": [],
                                                        "stub": {"label": label_body(nbody[h[1]], paranum) + " (text unchanged)",
                                                                 "excerpt": " ".join(re.sub(r"\[\^[^\]]+\]|[*_]", "", nbody[h[1]].text).split()[:16])}})
                sec["notes"].append(i)
                continue
        if h and h[0] == "c":
            sections[("c", h[1])]["notes"].append(i)
        else:
            sec = sections.setdefault(("x", 0), {"pos": 10**9, "change": None, "notes": [],
                                                 "stub": {"label": "Footnotes not attached to a paragraph", "excerpt": ""}})
            sec["notes"].append(i)
    section_list = sorted(sections.values(), key=lambda x: x["pos"])

    body = [c for c in changes if c["kind"] != "footnote"]
    notes = [c for c in changes if c["kind"] == "footnote"]
    summary = {
        "paragraphs": len(body),
        "citations": sum(len(c["cites"]) for c in changes),
        "footnotes_added": sum(1 for c in notes if c["status"] == "added"),
        "footnotes_removed": sum(1 for c in notes if c["status"] == "removed"),
        "footnotes_changed": sum(1 for c in notes if c["status"] == "changed"),
    }
    fns = {k: {"new_num": nnum.get(k), "old_num": onum.get(k),
               "new": ndefs[k].text if k in ndefs else None, "old": odefs[k].text if k in odefs else None}
           for k in set(odefs) | set(ndefs)}
    return {"summary": summary, "changes": changes, "sections": section_list, "footnotes": fns}


# ---------------------------------------------------------------- finding the earlier version
def _git_show(ref: str, path: str) -> str | None:
    try:
        r = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return None
    return r.stdout if r.returncode == 0 else None


def load_earlier(chapter_id: str, since: str) -> tuple[str, str, str]:
    """-> (markdown, kind, label)"""
    if since == "baseline":
        f = CHAPTERS / ".baselines" / f"{chapter_id}.md"
        if not f.exists():
            raise SystemExit(f"no baseline for {chapter_id} (looked for {f.relative_to(ROOT)}); `make {make_target('baseline', chapter_id)}` creates one")
        when = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")
        return f.read_text(encoding="utf-8"), "baseline", f"baseline of {when}"
    if since == "sent":
        snaps = sorted((SENT / chapter_id).glob("*.md")) if (SENT / chapter_id).exists() else []
        if not snaps:
            raise SystemExit(f"no sent-version snapshots for {chapter_id} in {(SENT / chapter_id).relative_to(ROOT)}")
        f = snaps[-1]
        p = f.stem.split("-")
        when = f"{p[0][:4]}-{p[0][4:6]}-{p[0][6:8]} {p[1][:2]}:{p[1][2:4]}" if len(p) >= 2 and p[0].isdigit() else f.stem
        return f.read_text(encoding="utf-8"), "sent", f"version sent {when}"
    f = Path(since)
    if f.is_file():
        return f.read_text(encoding="utf-8"), "file", f.name
    import re as _re
    if _re.match(r"^(\d{4}[-/]\d{1,2}[-/]\d{1,2}|yesterday$|today$|\d+\s*(minute|hour|day|week)s?\s+ago$)", since.strip(), _re.I):
        import sent_version
        label, txt = sent_version.resolve_since(chapter_id, since)
        return txt, "date", label
    txt = _git_show(since, f"{CHAPTERS.relative_to(ROOT)}/{chapter_id}.md")
    if txt is None:
        raise SystemExit(f"--since {since!r}: not baseline, sent, a date or time, an existing file, or a git ref that has this chapter")
    return txt, "git", f"git {since}"


def bib_keys() -> set[str]:
    try:
        return set(re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", BIB.read_text(encoding="utf-8")))
    except OSError:
        return set()


# ---------------------------------------------------------------- output
def render_text(res: dict, chapter_id: str, label: str) -> str:
    s = res["summary"]
    L = [f"{chapter_id}: changes since the {label}",
         f"  {s['paragraphs']} paragraphs/headings, {s['citations']} citation changes, "
         f"{s['footnotes_added']} footnotes added, {s['footnotes_changed']} changed, {s['footnotes_removed']} removed", ""]
    if not res["changes"]:
        L.append("(no changes)")
    for c in res["changes"]:
        L.append(f"## {c['label']}")
        txt = ""
        for g in c["segments"]:
            txt += g["text"] if g["t"] == "eq" else ("[-" + g["text"] + "-]" if g["t"] == "del" else "{+" + g["text"] + "+}")
        if len(txt) > 1200 and c["status"] == "changed":     # keep long unchanged stretches short
            txt = re.sub(r"([^\[\{]{400})[^\[\{]{200,}([^\]\}]{400})", r"\1 [...] \2", txt)
        L.append(txt)
        for ct in c["cites"]:
            nobib = "" if ct["in_bib"] else "   (not in the bibliography file yet)"
            if ct["status"] == "changed":
                L.append(f"   citation  @{ct['key']}: {ct.get('old') or '(no locator)'}  ->  {ct.get('new') or '(no locator)'}{nobib}")
            elif ct["status"] == "added":
                L.append(f"   citation  + @{ct['key']} {ct.get('new', '')}{nobib}")
            else:
                L.append(f"   citation  - @{ct['key']} {ct.get('old', '')}")
        L.append("")
    return "\n".join(L)


def _csl_rel() -> str:
    """The volume's citation style: `csl:` in project.yaml (set in the app's Settings), else the Harvard style."""
    try:
        m = re.search(r"^csl:\s*(\S+)", (ROOT / "project.yaml").read_text(encoding="utf-8"), re.M)
    except OSError:
        m = None
    return m.group(1).strip("'\"") if m else "style/harvard-cite-them-right.csl"


def bib_refs(keys: set[str]) -> dict[str, str]:
    """{key: formatted reference (HTML)} for the hover cards, set by pandoc's citeproc in the volume's own CSL style."""
    keys = sorted(keys)
    csl = ROOT / _csl_rel()
    if not keys or not shutil.which("pandoc") or not csl.exists():
        return {}
    meta = ("---\nbibliography: " + json.dumps(str(BIB.relative_to(ROOT))) + "\ncsl: " + json.dumps(str(csl.relative_to(ROOT)))
            + "\nlang: en-US\nnocite: |\n  " + " ".join("@" + k for k in keys) + "\n---\n\n::: {#refs}\n:::\n")
    try:
        r = subprocess.run(["pandoc", "-f", "markdown", "-t", "html", "--citeproc", "--wrap=none"], input=meta, cwd=ROOT,
                           capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return {}
    out = {}
    for k, body in re.findall(r'<div id="ref-([^"]+)"[^>]*>\s*(.*?)\s*</div>', r.stdout, re.S):
        out[html.unescape(k)] = re.sub(r"</?a\b[^>]*>", "", body)
    return out


def used_keys(res: dict) -> set[str]:
    keys = set()
    for c in res["changes"]:
        for g in c["segments"]:
            keys.update(k for k, _ in cite_items(g["text"]))
    return keys


CSS = """
body{margin:0;background:#FCFBF8;color:#1B1F23;font:15px/1.5 -apple-system,'Inter',system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:40px 24px 64px}
h1{font:600 28px/1.2 'Source Serif 4',Georgia,serif;margin:6px 0 8px}
.sub{color:#5B636B;margin:0 0 20px}
.bar{display:flex;flex-wrap:wrap;gap:8px 24px;justify-content:space-between;align-items:center;padding:12px 0;border-top:1px solid #E4DFD5;border-bottom:1px solid #E4DFD5;font-size:14px}
label{cursor:pointer}
section{margin:30px 0}
.where{font-size:13px;color:#5B636B;margin-bottom:6px}
.txt{font:17px/1.65 'Source Serif 4',Georgia,serif}
.txt .ln{margin:0}
.txt blockquote{margin:6px 0 6px 6px;padding:2px 0 2px 16px;border-left:3px solid #D9D2C3;color:#33383D}
.txt blockquote .gap{height:.55em}
del{background:#FBE6DA;color:#6E2C0C;text-decoration:line-through}
ins{background:#DDEEDD;color:#1B4F26;text-decoration:underline}
.cg{font:.8em/1 -apple-system,'Inter',system-ui,sans-serif;background:#E3EEF2;color:#10323F;border-radius:5px;padding:2px 6px;margin:0 1px;white-space:nowrap}
.ci{position:relative;display:inline;cursor:help}
.ci .ck{font-family:ui-monospace,Menlo,monospace;font-size:.95em;border-bottom:1px dotted #5B8A9B}
.ci.nobib .ck{color:#8A3B12;border-bottom-color:#C46A3A}
.tip{display:none;position:absolute;top:100%;left:0;z-index:10;width:max-content;max-width:min(440px,86vw);margin-top:6px;padding:9px 12px;
 background:#fff;color:#1B1F23;border:1px solid #D6D0C2;border-radius:8px;box-shadow:0 6px 20px rgba(40,30,10,.14);
 font:14px/1.45 'Source Serif 4',Georgia,serif;white-space:normal;text-decoration:none;text-align:left}
.ci:hover .tip{display:block}
.tip .k{display:block;font:11px ui-monospace,Menlo,monospace;color:#5B636B;margin-bottom:3px}
.tip .nb{color:#8A3B12;font-family:-apple-system,system-ui,sans-serif;font-size:13px}
sup.fn{display:inline-block;font-size:.7em;line-height:0;position:relative;top:-.45em;margin:0 1px;font-family:-apple-system,system-ui,sans-serif;font-weight:600;white-space:nowrap}
sup.fn .fnl{color:#1F5C73;text-decoration:none;padding:0 2px;border-radius:3px}
sup.fn a.fnl{cursor:pointer}
sup.fn a.fnl:hover{background:#DCEAF0}
sup.fn:hover .tip{display:block}
sup.fn .tip{top:1.7em;font-weight:400}
sup.nofn{color:#8A3B12}
del sup.fn .fnl{text-decoration:line-through}
ins sup.fn .fnl{text-decoration:underline}
.note.flash{animation:flash 1.8s ease-out}
@keyframes flash{0%{background:#FFF1B8}100%{background:transparent}}
.back{text-decoration:none;color:#5B636B;margin-left:4px}
.back:hover{color:#1B1F23}
details.notes{margin:12px 0 0 0}
details.notes>summary{cursor:pointer;font-size:13px;color:#5B636B;list-style:none;display:inline-flex;gap:6px;align-items:center;user-select:none}
details.notes>summary::-webkit-details-marker{display:none}
details.notes>summary::before{content:'▸';font-size:11px;transition:transform .12s}
details.notes[open]>summary::before{transform:rotate(90deg)}
details.notes>summary:hover{color:#1B1F23}
.notes-body{margin:8px 0 0 3px;padding-left:14px;border-left:2px solid #E4DFD5}
.note{margin:0 0 14px}
.note .where{margin-bottom:3px}
.note .txt{font-size:15px;line-height:1.55}
.stub .excerpt{font:italic 15px/1.5 'Source Serif 4',Georgia,serif;color:#6B7178;margin:0 0 4px}
body.cites section:not(.hascite){display:none}
"""

JS = """(function(){var x=document.getElementById('exp');if(!x)return;
function apply(){document.querySelectorAll('details.notes:not(.only)').forEach(function(d){d.open=x.checked})}
try{x.checked=localStorage.getItem('exp-notes')==='1'}catch(e){}
x.addEventListener('change',function(){try{localStorage.setItem('exp-notes',x.checked?'1':'0')}catch(e){}apply()});apply()})();
document.addEventListener('click',function(e){var t=e.target.closest&&e.target.closest('a.fnl,a.back');if(!t)return;
if(t.classList.contains('fnl')){var n=document.getElementById('fn-'+t.dataset.key);if(!n)return;e.preventDefault();window.__fnFrom=t;
var d=n.closest('details');if(d)d.open=true;n.scrollIntoView({behavior:'smooth',block:'center'});n.classList.remove('flash');void n.offsetWidth;n.classList.add('flash')}
else{e.preventDefault();if(window.__fnFrom)window.__fnFrom.scrollIntoView({behavior:'smooth',block:'center'})}});
document.addEventListener('mouseover',function(e){var c=e.target.closest&&e.target.closest('.ci,.fn');if(!c)return;
var t=c.querySelector('.tip');if(!t)return;t.style.left='0';t.style.right='auto';var r=t.getBoundingClientRect();
if(r.right>innerWidth-12){t.style.left='auto';t.style.right='0'}})"""


MARK = re.compile(r"(\[[^\[\]]*@[^\[\]]*\])|\[\^([^\]\s]+)\](?!:)")


def _chips(text: str, refs: dict, bibkeys: set[str], fns: dict | None = None, kind: str = "eq",
           linked: frozenset = frozenset(), tips: bool = True) -> str:
    """Escaped HTML for a stretch of text. A citation `[@a, 12; @b]` becomes a small inline chip whose keys show the
    formatted reference on hover; a footnote marker `[^k]` becomes its printed number (the old number inside removed
    text, the new one elsewhere) that jumps to the footnote when that footnote is on the page and shows its text on hover."""
    e, out, pos = html.escape, [], 0
    for m in MARK.finditer(text):
        out.append(e(text[pos:m.start()]))
        pos = m.end()
        if m.group(2):
            key = m.group(2)
            fn = (fns or {}).get(key)
            if fn is None:
                out.append(f"<sup class='fn nofn'>{e('[^' + key + ']')}</sup>")
                continue
            num = (fn["old_num"] if kind == "del" else fn["new_num"]) or fn["new_num"] or fn["old_num"] or "?"
            body = fn["old"] if (kind == "del" and fn["old"] is not None) else (fn["new"] if fn["new"] is not None else fn["old"])
            tip = (f"<span class=tip><span class=k>footnote {num}</span>{_chips(body, refs, bibkeys, None, 'eq', frozenset(), False)}</span>"
                   if tips and body else "")
            link = (f"<a class=fnl href='#fn-{e(key)}' data-key='{e(key)}'>{num}</a>" if key in linked
                    else f"<span class=fnl>{num}</span>")
            out.append(f"<sup class=fn>{link}{tip}</sup>")
            continue
        items = []
        for part in re.sub(r"\s+", " ", m.group(1)[1:-1]).split(";"):
            km = re.search(r"@(" + KEY + ")", part)
            if not km:
                items.append(e(part.strip()))
                continue
            key = km.group(1)
            prefix, loc = part[:km.start()].strip(" ,-"), part[km.end():].strip(" ,").replace("--", "–")
            if not tips:
                tip = ""
            elif key in refs:
                tip = f"<span class=tip><span class=k>{e(key)}</span>{refs[key]}</span>"
            elif key in bibkeys:
                tip = f"<span class=tip><span class=k>{e(key)}</span>(entry not available for display)</span>"
            else:
                tip = f"<span class=tip><span class=k>{e(key)}</span><span class=nb>Not in the bibliography file yet</span></span>"
            cls = "ci" if key in bibkeys else "ci nobib"
            items.append(f"<span class='{cls}'>{e(prefix) + ' ' if prefix else ''}<span class=ck>{e(key)}</span>"
                         f"{', ' + e(loc) if loc else ''}{tip}</span>")
        out.append("<span class=cg>" + "; ".join(items) + "</span>")
    out.append(e(text[pos:]))
    return "".join(out)


def _body_html(segments: list[dict], refs: dict, bibkeys: set[str], fns: dict | None = None, linked: frozenset = frozenset()) -> str:
    """The text of a change as HTML, line by line: line breaks kept, `>` lines as a blockquote."""
    lines: list[list] = [[]]                          # each line: [(kind, html)]
    for g in segments:
        for i, piece in enumerate(g["text"].split("\n")):
            if i:
                lines.append([])
            if piece:
                lines[-1].append((g["t"], _chips(piece, refs, bibkeys, fns, g["t"], linked)))
    out, in_q = [], False
    for ln in lines:
        joined = "".join(h for _, h in ln)
        m = re.match(r"\s*((?:&gt;\s?)+)", joined)
        if m:
            n = len(m.group(0))                       # the ">" marks are not shown: the quote block stands for them
            rest = []
            for kind, h in ln:
                cut = min(n, len(h))
                n -= cut
                if h[cut:]:
                    rest.append((kind, h[cut:]))
            ln = rest
        wrap = lambda ps: "".join(h if k == "eq" else (f"<del>{h}</del>" if k == "del" else f"<ins>{h}</ins>") for k, h in ps)
        if m and not in_q:
            out.append("<blockquote>")
            in_q = True
        elif not m and in_q:
            out.append("</blockquote>")
            in_q = False
        body = wrap(ln)
        if m and not body.strip():
            out.append("<div class=gap></div>")
        elif body or not m:
            out.append(f"<div class=ln>{body or '&nbsp;'}</div>")
    if in_q:
        out.append("</blockquote>")
    return "".join(out)


def render_html(res: dict, chapter_id: str, label: str, refs: dict | None = None) -> str:
    s, e = res["summary"], html.escape
    refs, bibkeys = refs or {}, bib_keys()
    fns = res.get("footnotes", {})
    linked = frozenset(res["changes"][i].get("key") for sec in res["sections"] for i in sec["notes"])
    parts = [f"<!doctype html><meta charset=utf-8><title>Changes: {e(chapter_id)}</title><style>{CSS}</style><main>",
             f"<div class=where>{e(chapter_id)}</div><h1>{e(res.get('heading') or 'What changed since the ' + label)}</h1>",
             "<p class=sub>Citations appear inline by their bibliography keys (hover for the reference), so a changed page number or a swapped source is visible at a glance.</p>",
             f"<div class=bar><span><b>{s['paragraphs']}</b> paragraphs &nbsp; <b>{s['citations']}</b> citation changes &nbsp; "
             f"<b>{s['footnotes_added']}</b> footnotes added &nbsp; <b>{s['footnotes_changed']}</b> changed &nbsp; <b>{s['footnotes_removed']}</b> removed</span>"
             "<span><label><input type=checkbox id=exp> Expand all footnotes</label> &nbsp;&nbsp; "
             "<label><input type=checkbox onchange=\"document.body.classList.toggle('cites',this.checked)\"> Citations only</label></span></div>"]
    if not res["changes"]:
        parts.append("<p>No changes.</p>")
    changes = res["changes"]

    def note_html(c):
        return (f"<div class=note id='fn-{e(c.get('key'))}'><div class=where>{e(c['label'])} "
                f"<a class=back href='#' title='back to the text'>↩</a></div>"
                f"<div class=txt>{_body_html(c['segments'], refs, bibkeys, fns, linked)}</div></div>")

    for sec in res["sections"]:
        c = changes[sec["change"]] if sec["change"] is not None else None
        notes = [changes[i] for i in sec["notes"]]
        hascite = bool((c and c["cites"]) or any(n["cites"] for n in notes))
        if c:
            head = (f"<div class=where>{e(c['label'])}</div><div class=txt>{_body_html(c['segments'], refs, bibkeys, fns, linked)}</div>")
        else:
            st = sec["stub"]
            head = (f"<div class=where>{e(st['label'])}</div>"
                    + (f"<p class=excerpt>{e(st['excerpt'])} …</p>" if st["excerpt"] else ""))
        tail = ""
        if notes:
            kinds = [("new" if n["status"] == "added" else "removed" if n["status"] == "removed" else "changed") for n in notes]
            summary = ", ".join(f"{kinds.count(k)} {k}" for k in ("new", "changed", "removed") if kinds.count(k))
            only = "" if c else " only"
            tail = (f"<details class='notes{only}'{' open' if not c else ''}><summary>{len(notes)} footnote{'s' if len(notes) != 1 else ''}: {summary}</summary>"
                    f"<div class=notes-body>{''.join(note_html(n) for n in notes)}</div></details>")
        parts.append(f"<section class='{'hascite' if hascite else ''}{' stub' if not c else ''}'>{head}{tail}</section>")
    parts.append(f"</main><script>{JS}</script>")
    return "\n".join(parts)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--id", required=True, help="chapter id, e.g. 11-halvorsen-al-farabi")
    ap.add_argument("--since", default="baseline", help="baseline (default) | sent | path to a .md | git ref")
    ap.add_argument("--format", choices=["text", "json", "html"], default="text")
    ap.add_argument("--out", help="output file (html defaults to build/changes/<id>.html)")
    ap.add_argument("--comments", action="store_true", help="include internal review comments in the comparison")
    ap.add_argument("--to", help="compare against this .md file instead of the chapter itself (the app uses it to preview an import)")
    ap.add_argument("--heading", help="page heading (default: What changed since the <label>)")
    args = ap.parse_args()

    cur = CHAPTERS / f"{args.id}.md"
    if not cur.exists():
        raise SystemExit(f"{cur} not found")
    old_md, kind, label = load_earlier(args.id, args.since)
    new_md = Path(args.to).read_text(encoding="utf-8") if args.to else cur.read_text(encoding="utf-8")
    res = compare(old_md, new_md, bib_keys(), args.comments)
    res.update({"chapter": args.id, "since": {"kind": kind, "label": label}, "heading": args.heading})

    if args.format == "json":
        out = json.dumps(res, ensure_ascii=False, indent=1)
    elif args.format == "html":
        out = render_html(res, args.id, label, bib_refs(used_keys(res) & bib_keys()))
        if not args.out:
            args.out = str(BUILD / "changes" / f"{args.id}.html")
    else:
        out = render_text(res, args.id, label)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out, encoding="utf-8")
        print(f"written: {args.out}")
    else:
        print(out)


if __name__ == "__main__":
    main()
