"""yamledit.py --- change single values in a hand-kept YAML file without rewriting the file.

The volume's project.yaml, chapters/_toc.yaml and every chapter's front matter are written and commented by hand. A normal
YAML library would reflow them and lose the comments, so edits here are line-level: only the lines of the key that
changed are replaced; everything else (other keys, comments, blank lines, quoting style) stays byte for byte.

    entries(lines, indent=0)       the keys at one indentation level: [{key, start, end, kind, value, comment}]
    set_value(lines, key, value)   replace (or append) one scalar key
    remove_key(lines, key)
    fmt(value)                     a safe YAML scalar for a string
"""
from __future__ import annotations

import json
import re

KEY = re.compile(r"^( *)([A-Za-z0-9_][\w\-]*)[ \t]*:(?:[ \t]+(.*))?$")
RESERVED = re.compile(r"^(true|false|yes|no|on|off|null|~|[-+]?[\d.][\d._:eE+-]*)$", re.I)


def _unq(rest: str) -> tuple[str, str]:
    """('value', 'comment') of a quoted scalar starting at rest[0]."""
    q = rest[0]
    i = 1
    out = []
    while i < len(rest):
        c = rest[i]
        if q == '"' and c == "\\" and i + 1 < len(rest):
            nxt = rest[i + 1]
            out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/"}.get(nxt, "\\" + nxt))
            i += 2
            continue
        if c == q:
            if q == "'" and rest[i + 1:i + 2] == "'":
                out.append("'")
                i += 2
                continue
            break
        out.append(c)
        i += 1
    tail = rest[i + 1:].strip()
    return "".join(out), (tail if tail.startswith("#") else "")


def parse_value(rest: str | None) -> tuple[str, str, str]:
    """(kind, value, comment). kind: 'empty', 'scalar', 'block' (| or >), 'flow' ([..] or {..})."""
    if rest is None or not rest.strip():
        return "empty", "", ""
    r = rest.strip()
    if r[0] in "\"'":
        v, c = _unq(r)
        return "scalar", v, c
    if r[0] in "|>":
        return "block", "", ""
    if r[0] in "[{":
        return "flow", r, ""
    m = re.search(r"\s#", r)
    if m:
        return "scalar", r[:m.start()].rstrip(), r[m.start():].strip()
    return "scalar", r, ""


def entries(lines: list[str], indent: int = 0, lo: int = 0, hi: int | None = None) -> list[dict]:
    hi = len(lines) if hi is None else hi
    heads = []
    for i in range(lo, hi):
        m = KEY.match(lines[i])
        if m and len(m.group(1)) == indent:
            heads.append((i, m))
    out = []
    for n, (i, m) in enumerate(heads):
        end = heads[n + 1][0] if n + 1 < len(heads) else hi
        while end - 1 > i and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")) and (len(lines[end - 1]) - len(lines[end - 1].lstrip()) <= indent):
            end -= 1
        kind, val, com = parse_value(m.group(3))
        out.append({"key": m.group(2), "start": i, "end": end, "kind": kind, "value": val, "comment": com, "raw": m.group(3) or ""})
    return out


def block_text(lines: list[str], e: dict) -> str:
    """The text of a '|' or '>' block scalar, dedented (trailing newline removed)."""
    body = lines[e["start"] + 1:e["end"]]
    ind = min((len(x) - len(x.lstrip()) for x in body if x.strip()), default=0)
    return "\n".join(x[ind:] for x in body).rstrip("\n")


def fmt(s: str) -> str:
    s = str(s)
    if s == "":
        return '""'
    plain = (not RESERVED.match(s) and not re.match(r"^[\s\-?:,\[\]{}#&*!|>'\"%@`]", s) and ": " not in s and " #" not in s
             and not s.endswith(":") and s == s.strip() and "\n" not in s and "\t" not in s)
    return s if plain else json.dumps(s, ensure_ascii=False)


def _line(indent: int, key: str, value: str, comment: str = "") -> str:
    return " " * indent + f"{key}: {value}" + (f"  {comment}" if comment else "")


def set_value(lines: list[str], key: str, value: str, indent: int = 0, lo: int = 0, hi: int | None = None, multiline: bool = False) -> list[str]:
    """Replace (or add at the end of the range) one key. Multi-line text becomes a '|' block. Returns the new lines."""
    es = entries(lines, indent, lo, hi)
    e = next((x for x in es if x["key"] == key), None)
    value = str(value).replace("\r\n", "\n")
    if "\n" in value or multiline and "\n" in value:
        new = [_line(indent, key, "|")] + [(" " * (indent + 2) + ln if ln else "") for ln in value.rstrip("\n").split("\n")]
    else:
        new = [_line(indent, key, fmt(value), e["comment"] if e and e["kind"] == "scalar" else "")]
    if e:
        return lines[:e["start"]] + new + lines[e["end"]:]
    at = (es[-1]["end"] if es else (lo if hi is None else min(hi, lo)))
    if hi is not None and not es:
        at = hi
    return lines[:at] + new + lines[at:]


def remove_key(lines: list[str], key: str, indent: int = 0, lo: int = 0, hi: int | None = None) -> list[str]:
    e = next((x for x in entries(lines, indent, lo, hi) if x["key"] == key), None)
    return lines if not e else lines[:e["start"]] + lines[e["end"]:]


def value_of(lines: list[str], e: dict) -> str:
    return block_text(lines, e) if e["kind"] == "block" else e["value"]
