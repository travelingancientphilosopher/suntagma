"""bibtools.py --- read the whole bibliography once, for the Bibliography page.

    entries(root)        every entry: key, type, fields, raw, author/year/title for display, chapters that cite it
    check(es)            damaged-looking entries: what looks wrong, per entry (checks the *information*, not just the syntax)
    page_of(...)         search + filter + paging for the list on the page

Reading only. Writing still goes through the volume's scripts/bibliography/bibfile.py (validated, backed up).
"""
from __future__ import annotations

import re
from pathlib import Path

import paths as P

import richapi as RA

_HEAD = re.compile(r"(?m)^\s*@(\w+)\s*([{(])\s*([^,\s]*)\s*,")
SKIP = {"comment", "string", "preamble"}


def _close(text: str, i: int) -> int:
    """Index just past the brace group opening at text[i] == '{' (or -1)."""
    d = 0
    for j in range(i, len(text)):
        c = text[j]
        if c == "\\":
            continue
        if c == "{" and text[j - 1:j] != "\\":
            d += 1
        elif c == "}" and text[j - 1:j] != "\\":
            d -= 1
            if d == 0:
                return j + 1
    return -1


def fields_of(raw: str) -> tuple[dict[str, str], list[str]]:
    """({name lower: value}, problems) of one entry's text."""
    m = _HEAD.match(raw.lstrip())
    body = raw.lstrip()[m.end():] if m else raw
    out: dict[str, str] = {}
    prob: list[str] = []
    i = 0
    while True:
        fm = re.compile(r"([A-Za-z][A-Za-z0-9_\-]*)\s*=\s*").search(body, i)
        if not fm:
            break
        j = fm.end()
        if j >= len(body):
            break
        c = body[j]
        if c == "{":
            e = _close(body, j)
            if e < 0:
                prob.append(f"unbalanced braces in {fm.group(1)}")
                out.setdefault(fm.group(1).lower(), body[j + 1:].strip().rstrip("}").strip())
                break
            val = body[j + 1:e - 1]
        elif c == '"':
            e = j + 1
            while e < len(body) and not (body[e] == '"' and body[e - 1] != "\\"):
                e += 1
            val, e = body[j + 1:e], e + 1
        else:
            mm = re.match(r"[^,\n]*", body[j:])
            val, e = mm.group(0).strip(), j + len(mm.group(0))
        out.setdefault(fm.group(1).lower(), re.sub(r"\s+", " ", val).strip())
        i = e
    return out, prob


def plain(s: str) -> str:
    import texchars as TX
    s = TX.to_unicode(s or "")
    s = re.sub(r"\\[a-zA-Z]+\s*", "", s or "")
    return re.sub(r"\s+", " ", re.sub(r"[{}]", "", s)).strip()


def _bib_text(root: Path) -> tuple[str, Path | None]:
    import reader as RD
    name = RD._yaml_value(Path(root), "bibliography")
    p = Path(root) / name if name else None
    if not p or not p.exists():
        return "", None
    return p.read_text(encoding="utf-8", errors="replace"), p


def cited_by(root: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in P.chapter_files(Path(root)):
        md = re.sub(r"<!--.*?-->", "", f.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        for k in RA.cite_keys(md):
            out.setdefault(k, []).append(f.stem)
        try:                                    # works listed through `nocite:` count as in use
            import nocite as NC
            for k in NC.keys_of(f.read_text(encoding="utf-8", errors="replace"))[0]:
                if f.stem not in out.setdefault(k, []):
                    out[k].append(f.stem)
        except Exception:
            pass
    return out


def entries(root: Path) -> list[dict]:
    text, _ = _bib_text(root)
    heads = [m for m in _HEAD.finditer(text) if m.group(1).lower() not in SKIP]
    used = cited_by(root)
    res = []
    for k, m in enumerate(heads):
        end = heads[k + 1].start() if k + 1 < len(heads) else len(text)
        raw = text[m.start():end].strip()
        f, prob = fields_of(raw)
        who = f.get("author") or f.get("editor") or f.get("translator") or ""
        res.append({"key": m.group(3), "type": m.group(1).lower(), "f": f, "raw": raw, "prob": prob,
                    "author": plain(who), "year": f.get("year") or (f.get("date") or "")[:4], "title": plain(f.get("title", "")),
                    "where": plain(f.get("journaltitle") or f.get("journal") or f.get("booktitle") or ""),
                    "draft": "AUTO-GENERATED" in f.get("annote", ""), "chapters": used.get(m.group(3), [])})
    return res


# ------------------------------------------------------------------------------------------ damaged entries ---

NEEDS = {"article": ["journaltitle"], "incollection": ["booktitle"], "inbook": ["booktitle"], "inproceedings": ["booktitle"],
         "thesis": ["institution"]}
MOJI = re.compile(r"Ã[\x80-\xbf©¨¤¶¼]|â€[™œ”“\x9d\x93\x94\x98\x99–—¦]|Â[\xa0-\xbf]|\ufffd|\u00c2\u00a0")
ENTITY = re.compile(r"&(amp|lt|gt|quot|nbsp|#\d+);|</?(i|b|em|strong|sub|sup|span)\b[^>]*>", re.I)


def _isbn_ok(s: str) -> bool:
    d = re.sub(r"[^0-9Xx]", "", s)
    if len(d) == 10:
        t = sum((10 - i) * (10 if c in "xX" else int(c)) for i, c in enumerate(d) if c.isdigit() or c in "xX")
        return t % 11 == 0
    if len(d) == 13 and d.isdigit():
        return sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(d)) % 10 == 0
    return False


def check_one(e: dict, protect_style: bool) -> list[dict]:
    f, t = e["f"], e["type"]
    out: list[dict] = []
    def add(sev, msg, field="", fix=None):
        out.append({"sev": sev, "msg": msg, "field": field, **({"fix": fix} if fix else {})})
    for p in e["prob"]:
        add("bad", p.capitalize())
    if not (f.get("author") or f.get("editor") or f.get("translator")):
        add("bad", "No author or editor", "author")
    if not f.get("title"):
        add("bad", "No title", "title")
    if not (f.get("year") or f.get("date")):
        add("bad", "No year or date", "year")
    for n in NEEDS.get(t, []):
        if not (f.get(n) or (n == "journaltitle" and f.get("journal"))):
            add("warn", f"@{t} usually has {n}", n)
    dt = (f.get("date") or "").strip()
    rng = re.fullmatch(r"(\d{4})\s*(?:/|–|—|-{1,3})\s*(\d{4})", (f.get("year") or "").strip())
    drng = re.fullmatch(r"(\d{4})\s*(?:–|—|-{2,3}|\s-\s)\s*(\d{4})", dt) or re.fullmatch(r"(\d{4})-(\d{4})", dt)
    yr = f.get("year") or dt[:4]
    if rng:
        # a range of years (a work published over several years) is a date range in BibLaTeX: date = {1882/1895},
        # which citations print as 1882–1895; the year field holds one year only
        add("info", f"Year “{yr}” is a range: BibLaTeX wants it as date = {{{rng.group(1)}/{rng.group(2)}}} (shown as {rng.group(1)}–{rng.group(2)})",
            "year", {"set": {"date": f"{rng.group(1)}/{rng.group(2)}"}, "remove": ["year"], "label": "Move it to date"})
    elif drng:
        add("warn", f"Date “{dt}” is a range written with a dash: BibLaTeX wants a slash, {drng.group(1)}/{drng.group(2)} (shown as {drng.group(1)}–{drng.group(2)})",
            "date", {"set": {"date": f"{drng.group(1)}/{drng.group(2)}"}, "label": "Use a slash"})
    elif yr and not re.fullmatch(r"\d{4}[a-z]?", yr.strip()) and not re.search(r"forthcoming|in press|n\.d\.", yr, re.I):
        add("bad", f"Odd year “{yr}”", "year")
    elif yr[:4].isdigit() and not 1400 <= int(yr[:4]) <= 2030:
        add("warn", f"Year {yr[:4]} looks wrong", "year")
    ti = plain(f.get("title", ""))
    letters = re.sub(r"[^A-Za-z]", "", ti)
    if len(letters) > 8 and letters.isupper():
        add("warn", "Title is ALL CAPITALS", "title")
    elif len(letters) > 12 and letters.islower():
        add("warn", "Title has no capital letters", "title")
    if ti.endswith(".") and not ti.endswith(".."):
        add("warn", "Title ends with a full stop", "title")
    if protect_style and ti and f.get("title") and "{{" not in f["title"] and len(re.findall(r"\b[A-Z][a-z]+", ti.split(":", 1)[-1])) > 2 and e["type"] != "online":
        add("info", "Capitals not protected with {{ }}, so the style may lower-case them", "title")
    for n, v in f.items():
        if MOJI.search(v):
            add("bad", f"Garbled characters in {n}", n)
        if ENTITY.search(v):
            add("warn", f"HTML code left in {n}", n)
        if "  " in v or v != v.strip():
            add("info", f"Extra spaces in {n}", n)
        if n in ("author", "editor", "translator", "title") and re.search(r"(?<!\\)&", v):
            add("warn", f"Unescaped & in {n} (write \\& or “and”)", n)
    for n in ("author", "editor", "translator"):
        v = f.get(n, "")
        if not v:
            continue
        if re.search(r"\bet\.? al\b", v, re.I):
            add("warn", f"“et al.” in {n}: list the names", n)
        if re.search(r"\d", plain(v)):
            add("warn", f"Digits in {n}", n)
        for p in [x for x in re.split(r"\s+and\s+", v) if x.strip()]:
            if p.count(",") >= 2 and "{" not in p and "=" not in p and not re.search(r"\b(Jr|Sr|III|II)\b", p):
                add("warn", f"“{plain(p)[:40]}” looks like several people joined with commas; separate them with “and”", n)
                break
        if v.strip().isupper() and len(v) > 6:
            add("warn", f"{n.capitalize()} is ALL CAPITALS", n)
    pg = f.get("pages", "")
    if pg:
        if re.search(r"\d\s*-\s*\d", pg) and "--" not in pg and "–" not in pg:
            add("info", "Pages use a single hyphen; use -- (BibLaTeX turns it into a dash)", "pages")
        if re.search(r"\bpp?\.", pg):
            add("info", "Pages contain “p.” or “pp.”", "pages")
    d = f.get("doi", "")
    if d and not re.match(r"10\.\d{4,9}/\S+$", d):
        add("warn", "DOI is not in the form 10.xxxx/…" + (" (remove the https://doi.org/ part)" if "doi.org" in d else ""), "doi")
    u = f.get("url", "")
    if u and not re.match(r"https?://\S+$", u):
        add("warn", "URL does not start with http(s)://", "url")
    isbn = f.get("isbn", "")
    if isbn and not all(_isbn_ok(x) for x in re.split(r"[;,/]| and ", isbn) if x.strip()):
        add("warn", "ISBN check digit is wrong", "isbn")
    if f.get("publisher") and re.search(r"\d{4}", f["publisher"]):
        add("info", "Publisher contains a year", "publisher")
    return out


def check(es: list[dict]) -> list[dict]:
    style = sum("{{" in e["f"].get("title", "") for e in es) > len(es) * 0.3
    res = []
    byd: dict[str, list[str]] = {}
    byt: dict[str, list[str]] = {}
    for e in es:
        if e["f"].get("doi"):
            byd.setdefault(e["f"]["doi"].lower(), []).append(e["key"])
        if e["title"]:
            byt.setdefault(re.sub(r"\W", "", e["title"].lower()) + e["year"], []).append(e["key"])
    for e in es:
        iss = check_one(e, style)
        d = e["f"].get("doi", "").lower()
        if d and len(byd.get(d, [])) > 1:
            iss.append({"sev": "warn", "msg": "Same DOI as " + ", ".join(k for k in byd[d] if k != e["key"]), "field": "doi"})
        tk = re.sub(r"\W", "", e["title"].lower()) + e["year"]
        if e["title"] and len(byt.get(tk, [])) > 1 and not (d and len(byd.get(d, [])) > 1):
            iss.append({"sev": "warn", "msg": "Same title and year as " + ", ".join(k for k in byt[tk] if k != e["key"]), "field": "title"})
        if iss:
            res.append({"key": e["key"], "author": e["author"], "year": e["year"], "title": e["title"], "issues": iss,
                        "worst": "bad" if any(i["sev"] == "bad" for i in iss) else "warn" if any(i["sev"] == "warn" for i in iss) else "info"})
    rank = {"bad": 0, "warn": 1, "info": 2}
    return sorted(res, key=lambda r: (rank[r["worst"]], r["key"].lower()))


# ------------------------------------------------------------------------------------------------ the list ---

def brief(e: dict) -> dict:
    return {"key": e["key"], "type": e["type"], "author": e["author"], "year": e["year"], "title": e["title"], "where": e["where"],
            "draft": e["draft"], "chapters": e["chapters"]}


def page_of(root: Path, q: str = "", flt: str = "", start: int = 0, size: int = 40) -> dict:
    """Search / filter / page the list. flt: '', 'unused', 'drafts', 'damaged', 'cited'."""
    es = entries(root)
    dmg = {d["key"]: d for d in check(es)} if flt == "damaged" or True else {}
    if flt == "unused":
        es = [e for e in es if not e["chapters"]]
    elif flt == "drafts":
        es = [e for e in es if e["draft"]]
    elif flt == "damaged":
        es = [e for e in es if e["key"] in dmg]
    elif flt == "cited":
        es = [e for e in es if e["chapters"]]
    words = q.lower().split()
    if words:
        es = [e for e in es if all(w in " ".join([e["key"], e["author"], e["title"], e["year"], e["where"], e["f"].get("doi", ""), e["f"].get("isbn", "")]).lower() for w in words)]
    es.sort(key=lambda e: (e["author"].lower() or "~", e["year"], e["key"].lower()))
    rows = []
    for e in es[start:start + size]:
        b = brief(e)
        b["issues"] = [i["msg"] for i in dmg.get(e["key"], {}).get("issues", [])]
        rows.append(b)
    return {"total": len(es), "start": start, "rows": rows}


def counts(root: Path) -> dict:
    es = entries(root)
    return {"entries": len(es), "unused": sum(not e["chapters"] for e in es), "drafts": sum(e["draft"] for e in es),
            "damaged": len(check(es)), "keys": [e["key"] for e in es]}
