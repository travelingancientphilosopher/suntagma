#!/usr/bin/env python3
"""
Frontmatter reader shared by lint.py and chapter_status.py.

`read_frontmatter(text)` -> (meta, problem, message)
    meta     dict of the chapter's YAML frontmatter, or None (no frontmatter / unparseable YAML)
    problem  None | "no-yaml" | "bad-yaml"
             no-yaml  PyYAML is not installed for this python3: `meta` then comes from a small fallback reader
                      (top-level `key: value` pairs and the `author:` list -- enough for status/title/authors)
             bad-yaml the frontmatter is not valid YAML; `meta` is None
    message  a one-line explanation for `problem`

Nothing is swallowed: a caller that cannot read the frontmatter says so instead of reporting fields as missing.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re

FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)

# workflow order, as in the lint message
STATUSES = ("stub", "ingested", "in-progress", "editor-review-needed", "author-review", "editor-final", "done")
# what papers and translations also start with (overview.py in the app has the full list with labels)
MORE = ("revising", "submitted", "revisions", "accepted")


def statuses(root) -> tuple:
    """The status values this project uses, in order: those of its stages.yaml, else the usual ones."""
    try:
        text = (_pl.Path(root) / "stages.yaml").read_text(encoding="utf-8")
    except OSError:
        return STATUSES + MORE
    return tuple(re.findall(r"^\s*-?\s*([A-Za-z][\w-]*)\s*:", text, re.M)) or STATUSES + MORE


def split_frontmatter(text: str):
    m = FM_RE.match(text)
    return (m.group(1), m.end()) if m else (None, 0)


def _unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        v = v[1:-1]
    return v


def _fallback(raw: str) -> dict:
    meta: dict = {}
    lines = raw.split("\n")
    i = 0
    while i < len(lines):
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", lines[i])
        if not m:
            i += 1
            continue
        key, val = m.group(1), m.group(2).strip()
        i += 1
        block = []
        while i < len(lines) and (not lines[i].strip() or lines[i][:1] in " \t-"):
            block.append(lines[i])
            i += 1
        if val and not val.startswith("#"):
            meta[key] = _unquote(re.sub(r"\s+#.*$", "", val))
            continue
        items, cur = [], None
        for ln in block:
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            if s.startswith("- "):
                body = s[2:].strip()
                km = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", body)
                if km:
                    cur = {km.group(1): _unquote(km.group(2))}
                    items.append(cur)
                else:
                    cur = None
                    items.append(_unquote(body))
            elif cur is not None:
                km = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", s)
                if km:
                    cur[km.group(1)] = _unquote(km.group(2))
        meta[key] = items if items else None
    return meta


def read_frontmatter(text: str):
    raw, _ = split_frontmatter(text)
    if raw is None:
        return None, None, ""
    try:
        import yaml
    except ImportError:
        return _fallback(raw), "no-yaml", ("PyYAML is not installed for this python3, so the frontmatter was read with a "
                                           "simplified reader (pip3 install pyyaml for the full checks)")
    try:
        return (yaml.safe_load(raw) or {}), None, ""
    except yaml.YAMLError as e:
        first = str(e).strip().splitlines()
        detail = " ".join(x.strip() for x in first[:3])
        return None, "bad-yaml", f"the frontmatter is not valid YAML ({detail[:200]})"


def authors_of(meta: dict) -> list[str]:
    raw = meta.get("author") if isinstance(meta, dict) else None
    items = raw if isinstance(raw, list) else ([raw] if raw else [])
    out = []
    for a in items:
        n = a.get("name") if isinstance(a, dict) else a
        if n:
            out.append(str(n))
    return out
