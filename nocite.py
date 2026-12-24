"""nocite.py --- the works a chapter lists in its bibliography without citing them (front matter `nocite:`).

    keys_of(md)                 the @keys in a chapter's nocite, in order ('@*' is reported as star)
    read(root, cid)             {keys:[{key, in_bib, title...}], star, sig}
    change(root, cid, add, remove)   add and/or remove keys; written through volmeta (undoable)
"""
from __future__ import annotations

import re
from pathlib import Path

import paths as P

FM = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
TOKEN = re.compile(r"@(\*|[^\s,;@\]\[]+)")


def _text(md: str) -> str:
    import yamledit as Y
    m = FM.match(md)
    if not m:
        return ""
    lines = m.group(1).split("\n")
    e = next((x for x in Y.entries(lines) if x["key"] == "nocite"), None)
    if not e:
        return ""
    if e["kind"] == "flow":
        return e["value"]
    return Y.value_of(lines, e)


def keys_of(md: str) -> tuple[list[str], bool]:
    out: list[str] = []
    star = False
    for k in TOKEN.findall(_text(md)):
        k = k.rstrip(".:;,")
        if k == "*":
            star = True
        elif k and k not in out:
            out.append(k)
    return out, star


def read(root: Path, cid: str) -> dict:
    import bibtools as BT
    import volmeta as VM
    p = P.chapter_file(Path(root), cid)
    if not p.exists():
        return {"ok": False, "error": "no such chapter"}
    md = p.read_text(encoding="utf-8")
    keys, star = keys_of(md)
    by = {e["key"]: e for e in BT.entries(root)}
    body = re.sub(r"<!--.*?-->", "", md[FM.match(md).end():] if FM.match(md) else md, flags=re.S)
    import richapi as RA
    cited = set(RA.cite_keys(body))
    items = []
    for k in keys:
        e = by.get(k)
        items.append({"key": k, "in_bib": bool(e), "author": e["author"] if e else "", "year": e["year"] if e else "",
                      "title": e["title"] if e else "", "cited": k in cited})
    cur = VM.read_chapter(root, cid)
    return {"ok": True, "items": items, "star": star, "sig": cur.get("sig", "")}


def _rewrite(keys: list[str], star: bool, per: int = 4) -> str:
    toks = (["@*"] if star else []) + ["@" + k for k in keys]
    if not toks:
        return ""
    rows = [", ".join(toks[i:i + per]) for i in range(0, len(toks), per)]
    return ",\n".join(rows)


def change(root: Path, cid: str, add: list[str], remove: list[str], sig: str = "") -> dict:
    import volmeta as VM
    p = P.chapter_file(Path(root), cid)
    if not p.exists():
        return {"ok": False, "error": "no such chapter"}
    md = p.read_text(encoding="utf-8")
    keys, star = keys_of(md)
    for k in remove:
        if k == "*":
            star = False
        elif k in keys:
            keys.remove(k)
    for k in add:
        k = k.strip().lstrip("@")
        if re.fullmatch(r"[^\s,;@\]\[{}]+", k) and k not in keys:
            keys.append(k)
    cur = VM.read_chapter(root, cid)
    r = VM.save_chapter(root, cid, {"sig": sig or cur["sig"], "fields": {"nocite": _rewrite(keys, star)}})
    if r.get("ok"):
        r["sig"] = VM.read_chapter(root, cid).get("sig", "")
    return r
