"""richapi.py --- what the visual paragraph editor needs from the server.

  * block_extras: for the paragraph being edited, the footnotes it refers to (their text), the names of the cited works,
    and the note keys already used in the chapter.
  * apply_notes: the footnotes the editor changed, added or dropped, written into the chapter together with the paragraph.
  * cite_search: the bibliography search behind "+ Citation".
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import reviewunits as RU

REF = re.compile(r"\[\^([^\]\s]+)\](?!:)")
DEF = re.compile(r"(?m)^[ \t]{0,3}\[\^([^\]\s]+)\]:[ \t]*")
CITE_GROUP = re.compile(r"(?<!\\)\[[^\[\]]*@[^\[\]]*\]")
CITE_KEY = re.compile(r"(?<![\w@\\])-?@([A-Za-z0-9_][\w:.#$%&\-+?<>~/]*)")


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def def_spans(B: list) -> dict[str, tuple[int, int, int]]:
    """key -> (block index, start, end) of the text of its note inside that block's body (the first definition wins)."""
    out: dict[str, tuple[int, int, int]] = {}
    for i, b in enumerate(B):
        if RU._cls(b.body) not in ("footnote", "text"):
            continue
        ms = list(DEF.finditer(b.body))
        for k, m in enumerate(ms):
            end = ms[k + 1].start() if k + 1 < len(ms) else len(b.body)
            while end > m.end() and b.body[end - 1] == "\n":
                end -= 1
            out.setdefault(m.group(1), (i, m.end(), end))
    return out


def cite_keys(*texts: str) -> list[str]:
    seen: list[str] = []
    for t in texts:
        for g in CITE_GROUP.finditer(t):
            for m in CITE_KEY.finditer(g.group(0)):
                k = m.group(1).rstrip(".:;,")
                if k not in seen:
                    seen.append(k)
        for m in CITE_KEY.finditer(re.sub(r"\{>>.*?<<\}|https?://\S+", " ", t)):   # author-in-text citations: @key outside brackets
            k = m.group(1).rstrip(".:;,")
            if k not in seen:
                seen.append(k)
    return seen


# ------------------------------------------------------------------------------------------------ bibliography ---

_ENTRY = re.compile(r"(?m)^\s*@(\w+)\s*\{\s*([^,\s]+)\s*,")


def _field(body: str, name: str) -> str:
    m = re.search(rf"(?im)^\s*{name}\s*=\s*", body)
    if not m:
        return ""
    i = m.end()
    if i >= len(body):
        return ""
    if body[i] == "{":
        d = 0
        for j in range(i, len(body)):
            d += (body[j] == "{") - (body[j] == "}")
            if d == 0:
                return body[i + 1:j]
        return ""
    if body[i] == '"':
        j = body.find('"', i + 1)
        return body[i + 1:j] if j > 0 else ""
    m2 = re.match(r"[^,\n]*", body[i:])
    return m2.group(0).strip() if m2 else ""


def _clean(s: str) -> str:
    import texchars as TX
    s = TX.to_unicode(s)                                   # Lind{\'e}n -> Lindén, \emph{X} -> X
    s = re.sub(r"\\[a-zA-Z]+\s*", "", s)
    return re.sub(r"[{}]", "", " ".join(s.split()))


def _bib_entries(root: Path) -> list[dict]:
    """[{key, author, year, title}] read straight from the volume's bibliography file (no other module needed)."""
    import reader as RD
    name = RD._yaml_value(Path(root), "bibliography")
    p = Path(root) / name if name else None
    if not p or not p.exists():
        return []
    text = p.read_text(encoding="utf-8", errors="replace")
    ms = list(_ENTRY.finditer(text))
    out = []
    for k, m in enumerate(ms):
        if m.group(1).lower() in ("comment", "string", "preamble"):
            continue
        body = text[m.end():ms[k + 1].start() if k + 1 < len(ms) else len(text)]
        who = _field(body, "author") or _field(body, "editor") or _field(body, "translator")
        year = _field(body, "year") or _field(body, "date")[:4]
        out.append({"key": m.group(2), "author": _clean(who), "year": year, "title": _clean(_field(body, "title")),
                    "keywords": [k.strip().lower() for k in re.split(r"[,;]", _field(body, "keywords")) if k.strip()]})
    return out


def _surname(person: str) -> str:
    person = person.strip()
    if re.search(r"(^|,)\s*family\s*=", person):          # biblatex's extended form: family=Long, given=AA, prefix=von
        parts = {}
        for bit in person.split(","):
            k, _, v = bit.partition("=")
            parts[k.strip().lower()] = v.strip().strip("{}").strip()
        fam = parts.get("family", "")
        if parts.get("prefix") and parts.get("useprefix", "").lower() == "true":
            fam = parts["prefix"] + " " + fam
        return fam
    if "," in person:
        return person.split(",", 1)[0].strip()
    return person.split()[-1] if person.split() else ""


def short_label(e: dict) -> str:
    people = [p for p in re.split(r"\s+and\s+", e.get("author") or "") if p.strip()]
    names = [_surname(p) for p in people]
    who = (names[0] if len(names) == 1 else f"{names[0]} & {names[1]}" if len(names) == 2 else f"{names[0]} et al.") if names else e["key"]
    return f"{who} {e.get('year') or ''}".strip()


def labels_for(root: Path, keys: list[str]) -> dict[str, str]:
    if not keys:
        return {}
    by = {e["key"]: e for e in _bib_entries(root)}
    return {k: short_label(by[k]) for k in keys if k in by}


def cite_search(root: Path, q: str, limit: int = 12) -> list[dict]:
    q = q.strip().lower()
    out = []
    for e in _bib_entries(root):
        hay = " ".join([e["key"], e.get("author") or "", e.get("title") or "", str(e.get("year") or "")]).lower()
        if all(w in hay for w in q.split()):
            out.append({"key": e["key"], "label": short_label(e), "title": (e.get("title") or "")[:90]})
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------------------------- one paragraph ---

def block_extras(root: Path, B: list, i: int, body: str | None = None) -> dict:
    body = B[i].body if body is None else body
    spans = def_spans(B)
    keys = [k for k in dict.fromkeys(REF.findall(body)) if k in spans]
    notes, texts = {}, [body]
    for k in keys:
        bi, s, e = spans[k]
        notes[k] = {"md": B[bi].body[s:e], "sig": _md5(B[bi].body)}
        texts.append(B[bi].body[s:e])
    used = set(spans)
    for b in B:
        used.update(REF.findall(b.body))
    return {"notes": notes, "labels": labels_for(root, cite_keys(*texts)), "keys": sorted(used)}


def apply_notes(B: list, i: int, payload: dict, nsig: dict) -> str:
    """Edit existing notes in place (before the paragraph is replaced). Returns an error text or ''."""
    edited = payload.get("edited") or {}
    if not edited:
        return ""
    spans = def_spans(B)
    by_block: dict[int, list] = {}
    for k, md in edited.items():
        if k not in spans:
            return f"the note [^{k}] is no longer in the chapter; reload the page"
        bi, s, e = spans[k]
        if _md5(B[bi].body) != nsig.get(k):
            return "a note changed since this page was drawn; reload it first"
        by_block.setdefault(bi, []).append((s, e, md.replace("\r\n", "\n").strip("\n")))
    for bi, edits in by_block.items():
        body = B[bi].body
        for s, e, md in sorted(edits, reverse=True):
            if not md.strip():
                return "a note is empty (use “Remove this footnote” to take it out)"
            body = body[:s] + md + body[e:]
        B[bi] = RU.Block(body, B[bi].tail)
    return ""


def add_notes(B: list, i: int, added: list[dict]) -> list[str]:
    """Insert new notes after paragraph i and the comments that follow it. Returns the keys written."""
    keys = []
    if not added:
        return keys
    j = i + 1
    while j < len(B) and RU._cls(B[j].body) == "comment":
        j += 1
    last, at_end = B[j - 1], j == len(B)
    B[j - 1] = RU.Block(last.body, "\n\n")
    existing = set(def_spans(B))
    new = []
    for a in added:
        k, md = a["key"], (a.get("md") or "").replace("\r\n", "\n").strip("\n")
        if not re.fullmatch(r"[^\]\s]+", k) or k in existing or not md.strip():
            continue
        new.append(RU.Block(f"[^{k}]: {md}", "\n\n"))
        keys.append(k)
    if new:
        new[-1] = RU.Block(new[-1].body, last.tail if at_end else "\n\n")
        B[j:j] = new
    else:
        B[j - 1] = last
    return keys


def drop_notes(B: list, keys: list[str]) -> list[str]:
    """Remove the definitions of notes that nothing refers to any more."""
    done = []
    for k in keys:
        if any(REF.search(b.body) and k in REF.findall(b.body) for b in B):
            continue
        spans = def_spans(B)
        if k not in spans:
            continue
        bi, s, e = spans[k]
        body = B[bi].body
        start = body.rfind("[^" + k + "]:", 0, s)
        line_start = body.rfind("\n", 0, start) + 1
        tail_end = e + 1 if body[e:e + 1] == "\n" else e
        new_body = body[:line_start] + body[tail_end:]
        if new_body.strip():
            B[bi] = RU.Block(new_body.rstrip("\n") if body[e:e + 1] != "\n" else new_body, B[bi].tail)
        else:
            del B[bi]
        done.append(k)
    return done
