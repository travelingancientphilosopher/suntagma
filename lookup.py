"""lookup.py --- find a work on the internet and turn it into a BibLaTeX entry to check and correct.

    by_doi(doi)        Crossref  (articles, chapters, books with a DOI)
    by_isbn(isbn)      Open Library, then Google Books
    search(text)       Crossref (bibliographic query) and Open Library (title/author), merged

Everything comes back as a list of candidates: {source, label, entry (BibLaTeX text), key}. Nothing is saved; the
editor shows the candidate, you correct it, and the normal bibliography save (validated, backed up) writes it.
Network failures come back as an error text, never an exception. Parsing is separate from fetching so it can be tested.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

UA = "Suntagma/1.0 (mailto:editors@example.org)"
TIMEOUT = 12


def _get(url: str) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


# ------------------------------------------------------------------------------------------------ formatting ---

_SMALL = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "of", "on", "or", "the", "to", "with", "vs", "de", "la", "le"}


def protect(title: str) -> str:
    """Wrap runs of capitalized words in {{ }}, the way this volume's file does: A {{History}} of {{Philosophy}}.
    The first word and the first word after a colon are left alone (the style capitalizes those itself)."""
    if "{{" in title:
        return title
    words = title.split(" ")
    out, run, start = [], [], True
    def flush():
        if run:
            out.append("{{" + " ".join(run) + "}}")
            run.clear()
    for w in words:
        core = re.sub(r"^\W+|\W+$", "", w)
        cap = bool(core) and core[0].isupper() and core.lower() not in _SMALL and not start
        m = re.match(r"^(\W*)(.*?)(\W*)$", w)
        if cap and "{" not in w:
            lead, mid, trail = m.groups()
            if lead:
                flush(); out.append(lead)
            if trail[:1] in ("’", "'"):
                mid, trail = mid + trail[0], trail[1:]
            run.append(mid)
            if trail:
                flush(); out.append(trail)
                out[-2:] = [out[-2] + out[-1]]
        else:
            flush()
            out.append(w)
        start = w.endswith(":")
    flush()
    return " ".join(out)


def _tex(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s or "")
    s = s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'")
    s = s.replace("\\", "").replace("&", r"\&").replace("%", r"\%").replace("#", r"\#")
    return re.sub(r"\s+", " ", s).strip()


def _ascii(s: str) -> str:
    import unicodedata
    return re.sub(r"[^A-Za-z0-9]", "", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode())


def _person(family: str, given: str) -> str:
    family, given = (family or "").strip(), (given or "").strip()
    return f"{family}, {given}" if family and given else family or given


def _name_from_string(s: str) -> str:
    s = s.strip()
    if "," in s or not s:
        return s
    parts = s.split()
    return f"{parts[-1]}, {' '.join(parts[:-1])}" if len(parts) > 1 else s


def make_key(authors: list[str], year: str, taken: set[str]) -> str:
    fam = _ascii((authors[0].split(",")[0] if authors else "") or "Anon")
    base = (fam[:1].upper() + fam[1:]) + (year or "")
    k, n = base, 0
    while k in taken:
        n += 1
        k = base + "abcdefghijklmnopqrstuvwxyz"[(n - 1) % 26] * (1 + (n - 1) // 26)
    return k


def to_bibtex(kind: str, key: str, f: dict) -> str:
    order = ["author", "editor", "translator", "title", "subtitle", "booktitle", "journaltitle", "date", "year", "volume", "number",
             "series", "edition", "pages", "publisher", "location", "isbn", "issn", "doi", "url"]
    lines = [f"@{kind}{{{key},"]
    for n in order:
        if f.get(n):
            lines.append(f"  {n} = {{{f[n]}}},")
    lines.append("}")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------------- Crossref ---

_CR_TYPES = {"journal-article": "article", "book": "book", "monograph": "book", "edited-book": "collection", "book-chapter": "incollection",
             "proceedings-article": "inproceedings", "dissertation": "thesis", "report": "report", "reference-entry": "inreference",
             "posted-content": "online", "book-section": "incollection", "book-part": "incollection"}


def parse_crossref(item: dict, taken: set[str]) -> dict:
    kind = _CR_TYPES.get(item.get("type", ""), "misc")
    f: dict = {}
    for role, field in (("author", "author"), ("editor", "editor"), ("translator", "translator")):
        people = [_person(p.get("family", ""), p.get("given", "")) or p.get("name", "") for p in item.get(role, []) or []]
        if people:
            f[field] = " and ".join(_tex(p) for p in people if p)
    f["title"] = protect(_tex((item.get("title") or [""])[0]))
    if item.get("subtitle"):
        f["subtitle"] = protect(_tex(item["subtitle"][0]))
    cont = _tex((item.get("container-title") or [""])[0])
    if cont:
        f["journaltitle" if kind == "article" else "booktitle"] = protect(cont)
    dp = ((item.get("issued") or item.get("published-print") or item.get("published") or {}).get("date-parts") or [[None]])[0]
    if dp and dp[0]:
        f["year"] = str(dp[0])
    for a, b in (("volume", "volume"), ("issue", "number"), ("page", "pages"), ("publisher", "publisher"), ("publisher-location", "location"), ("edition-number", "edition")):
        if item.get(a):
            f[b] = _tex(str(item[a])).replace("-", "--") if b == "pages" and "--" not in str(item[a]) else _tex(str(item[a]))
    isbn = (item.get("ISBN") or [""])[0]
    if isbn and kind != "article":
        f["isbn"] = isbn
    issn = (item.get("ISSN") or [""])[0]
    if issn and kind == "article":
        f["issn"] = issn
    if item.get("DOI"):
        f["doi"] = item["DOI"]
    key = make_key([f.get("author") or f.get("editor") or ""], f.get("year", ""), taken)
    who = (f.get("author") or f.get("editor") or "").split(" and ")[0].split(",")[0]
    return {"source": "Crossref", "key": key, "entry": to_bibtex(kind, key, f), "label": f"{who} {f.get('year', '')} — {re.sub(r'[{}]', '', f['title'])[:90]}".strip(" —")}


def by_doi(doi: str, taken: set[str]) -> list[dict]:
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", doi.strip(), flags=re.I)
    j = _get("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/()"))
    return [parse_crossref(j["message"], taken)] if j and j.get("message") else []


def crossref_search(text: str, taken: set[str], rows: int = 5) -> list[dict]:
    j = _get("https://api.crossref.org/works?rows=%d&query.bibliographic=%s&select=DOI,title,subtitle,author,editor,translator,issued,container-title,type,volume,issue,page,publisher,publisher-location,ISBN,ISSN,edition-number"
             % (rows, urllib.parse.quote(text)))
    return [parse_crossref(it, taken) for it in ((j or {}).get("message", {}).get("items") or []) if it.get("title")]


# ------------------------------------------------------------------------------------------------ Open Library ---

def parse_openlibrary_data(d: dict, isbn: str, taken: set[str]) -> dict:
    f: dict = {}
    au = [_name_from_string(a.get("name", "")) for a in d.get("authors", []) or []]
    if au:
        f["author"] = " and ".join(_tex(a) for a in au)
    f["title"] = protect(_tex(d.get("title", "")))
    if d.get("subtitle"):
        f["subtitle"] = protect(_tex(d["subtitle"]))
    pub = [p.get("name", "") for p in d.get("publishers", []) or []]
    if pub:
        f["publisher"] = _tex(pub[0])
    pl = [p.get("name", "") for p in d.get("publish_places", []) or []]
    if pl:
        f["location"] = _tex(pl[0])
    m = re.search(r"\d{4}", d.get("publish_date", "") or "")
    if m:
        f["year"] = m.group(0)
    f["isbn"] = isbn
    key = make_key(au, f.get("year", ""), taken)
    who = (au[0] if au else "").split(",")[0]
    return {"source": "Open Library", "key": key, "entry": to_bibtex("book", key, f), "label": f"{who} {f.get('year', '')} — {re.sub(r'[{}]', '', f['title'])[:90]}".strip(" —")}


def parse_google_volume(v: dict, taken: set[str], isbn: str = "") -> dict:
    d = v.get("volumeInfo", {})
    f: dict = {}
    au = [_name_from_string(a) for a in d.get("authors", []) or []]
    if au:
        f["author"] = " and ".join(_tex(a) for a in au)
    f["title"] = protect(_tex(d.get("title", "")))
    if d.get("subtitle"):
        f["subtitle"] = protect(_tex(d["subtitle"]))
    if d.get("publisher"):
        f["publisher"] = _tex(d["publisher"])
    m = re.search(r"\d{4}", d.get("publishedDate", "") or "")
    if m:
        f["year"] = m.group(0)
    if not isbn:
        ids = [i["identifier"] for i in d.get("industryIdentifiers", []) if i.get("type", "").startswith("ISBN")]
        isbn = ids[-1] if ids else ""
    if isbn:
        f["isbn"] = isbn
    key = make_key(au, f.get("year", ""), taken)
    who = (au[0] if au else "").split(",")[0]
    return {"source": "Google Books", "key": key, "entry": to_bibtex("book", key, f), "label": f"{who} {f.get('year', '')} — {re.sub(r'[{}]', '', f['title'])[:90]}".strip(" —")}


def by_isbn(isbn: str, taken: set[str]) -> list[dict]:
    isbn = re.sub(r"[^0-9Xx]", "", isbn)
    out: list[dict] = []
    try:
        j = _get(f"https://openlibrary.org/api/books?bibkeys=ISBN:{isbn}&format=json&jscmd=data")
        d = (j or {}).get(f"ISBN:{isbn}")
        if d:
            out.append(parse_openlibrary_data(d, isbn, taken))
    except (urllib.error.URLError, OSError, ValueError):
        pass
    if not out:
        j = _get(f"https://www.googleapis.com/books/v1/volumes?q=isbn:{isbn}&maxResults=3")
        out = [parse_google_volume(v, taken, isbn) for v in (j or {}).get("items", [])[:3]]
    return out


def openlibrary_search(text: str, taken: set[str], rows: int = 5) -> list[dict]:
    j = _get("https://openlibrary.org/search.json?limit=%d&q=%s&fields=title,subtitle,author_name,first_publish_year,publisher,isbn,publish_place"
             % (rows, urllib.parse.quote(text)))
    out = []
    for d in (j or {}).get("docs", []):
        d2 = {"title": d.get("title", ""), "subtitle": d.get("subtitle", ""), "authors": [{"name": a} for a in d.get("author_name", [])[:4]],
              "publishers": [{"name": p} for p in d.get("publisher", [])[:1]], "publish_places": [{"name": p} for p in d.get("publish_place", [])[:1]],
              "publish_date": str(d.get("first_publish_year", ""))}
        isbn = (d.get("isbn") or [""])[0]
        out.append(parse_openlibrary_data(d2, isbn, taken))
    return out


# --------------------------------------------------------------------------------------------------- front door ---

def kind_of(q: str) -> str:
    s = q.strip()
    if re.search(r"10\.\d{4,9}/\S+", s):
        return "doi"
    digits = re.sub(r"[\s-]", "", s)
    if re.fullmatch(r"(97[89])?\d{9}[\dXx]", digits):
        return "isbn"
    return "text"


def find(q: str, taken: set[str]) -> dict:
    q = (q or "").strip()
    if not q:
        return {"ok": False, "error": "Type a DOI, an ISBN, or some words of the author and title."}
    kind = kind_of(q)
    hits: list[dict] = []
    errs: list[str] = []
    def run(fn, *a):
        try:
            hits.extend(fn(*a))
        except urllib.error.HTTPError as e:
            if e.code != 404:
                errs.append(f"{e.code} {e.reason}")
        except (urllib.error.URLError, OSError, ValueError) as e:
            errs.append(str(getattr(e, "reason", e)))
    if kind == "doi":
        run(by_doi, re.search(r"10\.\d{4,9}/\S+", q).group(0).rstrip(".,;)"), taken)
    elif kind == "isbn":
        run(by_isbn, q, taken)
    else:
        run(crossref_search, q, taken, 6)
        run(openlibrary_search, q, taken, 4)
    if not hits:
        return {"ok": False, "error": ("Could not reach the lookup services (" + errs[0] + "). Check your internet connection." if errs else "Nothing found. Try fewer words, or the DOI or ISBN.")}
    return {"ok": True, "kind": kind, "hits": hits}
