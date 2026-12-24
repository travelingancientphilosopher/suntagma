"""writer.py --- Write mode: the whole chapter as one editable page.

The text is drawn as it reads (italics, notes as superscripts, citations as "Author 1999"). Click a paragraph, heading or
note and it turns into the visual editor in place (richedit.js); leave it and it is saved into the chapter file, the
same signature-guarded way as the pencil in the Read view (reader.block_save), with Undo. Return splits the paragraph
or starts a new one; a paragraph can be removed. Lists, block quotes, tables and the like are edited as Markdown text in
place. A "Markdown" switch shows and saves the whole file as text.

Comment threads stay REVIEW blocks in the file: here they show as small markers between paragraphs and open in Review.

Routes (server.py):  GET /write/<id>   GET /write/data?chapter=   POST /write/split   POST /write/delete   POST /write/all
                     POST /write/comment (select words, then Comment: a new REVIEW thread on them)
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import anchors as AN
import paths as P
import reader as RD
import richapi as RA
import reviewunits as RU
import safesave as SV
import undo as UN

# comments the importer writes for itself; anybody else's plain <!-- comment --> is shown (what: comment)
_TOOLNOTE = re.compile(r"<!--\s*(CHANGE\b|INGESTED FROM|footnotes with no reference mark)")
_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")


def _file(S, v: dict, cid: str):
    root = Path(v["path"])
    if not S.ID_RE.match(cid or ""):
        return None
    p = P.chapter_file(root, cid)
    return p if p.exists() else None


def _kind(body: str) -> tuple[str, dict]:
    """What a block is on the Write page, and what it needs to be drawn."""
    c = RU._cls(body)
    s = body.lstrip()
    if c == "comment":
        return "comment", {}
    if c == "flag":
        if s.startswith("#") or _TOOLNOTE.match(s):
            return "hidden", {}
        if not re.sub(r"<!--.*?(?:-->|\Z)", "", s, flags=re.S).strip():
            return "source", {"what": "comment"}         # somebody's own <!-- note -->
        # text after a comment on the same line: a paragraph that starts with a comment
    if c == "heading" and s.startswith("---"):
        if re.match(r"---[ \t]*\n[ \t]*(#|[\w.-]+[ \t]*:|---|\.\.\.)", s) and not re.match(r"---[ \t]*\n#{1,6}\s", s):
            return "front", {}
        return "source", {"what": "mixed"}               # a rule with text right under it
    if c == "heading":
        m = re.match(r"(#{1,6})\s+(.*?)(\s*\{[^}]*\})?\s*$", s, re.S)
        return "heading", {"level": len(m.group(1)) if m else 2}
    if c == "footnote":
        keys = RA.DEF.findall(body)
        return ("note", {"key": keys[0]}) if len(keys) == 1 else ("source", {"what": "notes"})
    if s.startswith(">"):
        return "source", {"what": "quote"}
    if _ITEM.match(s):
        return "source", {"what": "list"}
    if s.startswith("|") or re.match(r"[+][-=]+[+]", s):
        return "source", {"what": "table"}
    if s.startswith(":::"):
        return "source", {"what": "div"}
    if s.startswith(("```", "~~~")):
        return "source", {"what": "code"}
    if s.startswith("<") and not s.startswith("<!--"):
        return "source", {"what": "html"}
    if re.match(r"(\*\s*){3,}$|(-\s*){3,}$|(_\s*){3,}$", s):
        return "source", {"what": "rule"}
    if re.search(r"\n[:~][ \t]+\S", s):
        return "source", {"what": "terms"}
    if re.match(r"[^\n]+\n(=+|-+)[ \t]*$", s):
        return "source", {"what": "mixed"}               # a heading underlined with === or ---
    if re.match(r"\$\$.*\$\$", s, re.S):
        return "source", {"what": "math"}
    if re.match(r"!\[[^\n]*\]\([^()\n]*\)(\{[^}\n]*\})?[ \t]*$", s):
        return "source", {"what": "figure"}
    return "para", {}


_RENDERED: dict = {}


def render_blocks(S, v: dict, form: dict) -> dict:
    """How blocks the Edit view cannot type into (code, a figure, definitions, a complicated table ...) read on the page:
    pandoc's HTML for each, in order ("" when nothing is printed)."""
    from concurrent.futures import ThreadPoolExecutor
    root = Path(v["path"])
    try:
        items = [str(x) for x in json.loads((form.get("items") or ["[]"])[0])][:400]
    except (ValueError, TypeError):
        return {"ok": False, "error": "the page sent something unreadable; reload it"}
    env = S.tool_env(root)
    front = ""
    p = _file(S, v, (form.get("chapter") or [""])[0]) if any(RD.CONTENTS_RE.match(x) for x in items) else None
    if p and (m := re.match(r"---\n(?:.*\n)*?(numbered-headings:.*\n)(?:.*\n)*?---\n", p.read_text(encoding="utf-8"))):
        front = f"---\n{m.group(1)}---\n\n"

    def one(md: str) -> str:
        toc = RD.CONTENTS_RE.match(md)                   # sent with the page's headings under it: the list they make
        if toc:
            md = front + md
        k = (str(root), RD.md5(md), toc and RD.contents_numbers(root, md))
        if k not in _RENDERED:
            # note marks: the notes' texts are elsewhere in the chapter
            t = re.sub(r"\[\^([^\]\s]+)\](?!:)", lambda m: f'<sup class="rfnv" data-key="{S.e(m.group(1))}">*</sup>', md)
            h = RD._body(root, t, env)
            h = re.split(r'<section\b' if toc else r'<div id="refs"|<(?:section|aside)[^>]*class="footnotes', h, maxsplit=1)[0]
            if len(_RENDERED) > 2000:
                _RENDERED.clear()
            _RENDERED[k] = RD.image_urls(h.strip(), "" if S.ROOT_OVERRIDE else v.get("name", ""))
        return _RENDERED[k]

    def safe(md: str):
        try:
            return one(md)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return ""                                    # stays as Markdown text
    with ThreadPoolExecutor(4) as ex:
        return {"ok": True, "html": list(ex.map(safe, items))}


PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
            ".svg": "image/svg+xml", ".tif": "image/tiff", ".tiff": "image/tiff"}


def picture(v: dict, rel: str):
    """(bytes, type) of a picture inside the project's folder; None for anything else."""
    root = Path(v["path"]).resolve()
    if not rel or Path(rel).suffix.lower() not in PICTURES:
        return None
    for base in (root, root / "chapters"):               # builds run at the top; a path beside the chapter works too
        try:
            p = (base / rel).resolve()
            if p.is_relative_to(root) and p.is_file():
                return p.read_bytes(), PICTURES[p.suffix.lower()]
        except (OSError, ValueError, KeyError):
            continue
    return None


def _comment(body: str) -> dict:
    _, cs = RD.parse_comments(body)
    if not cs:
        return {}
    c = cs[0]
    first = c["entries"][0]
    return {"who": first["who"], "text": " ".join(first["lines"]).strip()[:160], "replies": len(c["entries"]) - 1,
            "resolved": c["resolved"], "anchor": c["anchor"], "occ": c.get("occ", 1), "note": c["note"], "author": c["author_facing"], "csig": c["sig"],
            "entries": [{"who": e["who"], "when": (e["when"] or "")[:10], "text": "\n".join(e["lines"]).strip()} for e in c["entries"]]}


def data(S, v: dict, q: dict) -> dict:
    cid = (q.get("chapter") or [""])[0]
    p = _file(S, v, cid)
    if not p:
        return {"ok": False, "error": "no such chapter"}
    raw = p.read_bytes().decode("utf-8")
    import critic
    even = critic.split_paragraphs(raw)          # a suggestion over several paragraphs: one per paragraph, so it can be drawn
    if even != raw:
        UN.write(Path(v["path"]), p, even.encode("utf-8"), "split a suggestion that ran over several paragraphs", cid)
        RD._CACHE.clear()
        raw = even
    B = RU.parse_blocks(raw)
    out, texts, ncom = [], [], 0
    for i, b in enumerate(B):
        k, extra = _kind(b.body)
        item = {"n": i, "kind": k, "md": b.body, "sig": RD.md5(b.body)}
        item.update(extra)
        if k == "comment":
            item["c"] = _comment(b.body)
            item["idx"] = ncom
            ncom += len(RD.REVIEW_RE.findall(b.body)) or 1
            item["md"] = ""
        elif k != "hidden":
            texts.append(b.body)
        out.append(item)
    bibinfo = _bib_lists(Path(v["path"]), raw, out)
    words = len(re.findall(r"\w+", re.sub(r"<!--.*?-->", " ", raw, flags=re.S)))
    return {"ok": True, "chapter": cid, "sig": SV.seen(p, raw), "blocks": out, "labels": RA.labels_for(Path(v["path"]), RA.cite_keys(*texts)),
            "words": words, "bibinfo": bibinfo, "lossless": "".join(b.body + b.tail for b in B) == raw}


_REFS = re.compile(r"^(:{3,})\s*\{#refs(?:[_-]([\w-]+))?([^}]*)\}\s*\n\1\s*$")


def _bib_lists(root: Path, raw: str, items: list) -> dict:
    """The empty `::: {#refs…}` blocks where the reference list is printed: what each one will list, and how many
    (keywordbib.lua: `refs_<name>` lists the cited works with that keyword, `.rest` the cited works not listed yet).
    Returns how many works the chapter cites and the keywords they carry, for the chooser under the Bibliography."""
    found = [(it, _REFS.match(it["md"].strip())) for it in items if it["kind"] == "source" and it.get("what") == "div"]
    found = [(it, m) for it, m in found if m]
    by = {e["key"]: e for e in RA._bib_entries(root)}
    cited = [k for k in RA.cite_keys(re.sub(r"<!--.*?-->", " ", raw, flags=re.S)) if k in by]
    kws: dict = {}                                   # every keyword of the .bib: [cited here, in the whole .bib]
    cs = set(cited)
    for k, e in by.items():
        for w in e["keywords"]:
            c = kws.setdefault(w, [0, 0])
            c[1] += 1
            c[0] += k in cs
    info = {"cited": len(cited), "keywords": sorted(([w, n[0], n[1]] for w, n in kws.items()), key=lambda x: (-x[1], -x[2], x[0])),
            "lists": len(found)}
    if not found:
        return info
    placed: set = set()
    for it, m in found:
        attrs = m.group(3) or ""
        kw = (re.search(r'keyword\s*=\s*"?([\w-]+)', attrs) or [None, m.group(2)])[1]
        if kw and not re.search(r"(^|\s)\.rest\b", attrs):
            keys = [k for k in cited if kw.lower() in by[k]["keywords"]]
            placed.update(keys)
            it["bib"] = {"kind": "keyword", "keyword": kw, "count": len(keys)}
    for it, m in found:
        if "bib" in it:
            continue
        rest = re.search(r"(^|\s)\.rest\b", m.group(3) or "") is not None
        keys = [k for k in cited if k not in placed] if rest else cited
        it["bib"] = {"kind": "rest" if rest else "all", "keyword": m.group(2) or "", "count": len(keys)}
    return info


def _write(v: dict, p: Path, B: list, action: str, cid: str) -> str:
    uid = UN.write(Path(v["path"]), p, "".join(b.body + b.tail for b in B).encode("utf-8"), action, cid)
    RD._CACHE.clear()
    return uid


def split(S, v: dict, form: dict) -> dict:
    """Paragraph n becomes `first` (unchanged when only a new paragraph is added) and `second` follows it, after the
    comment threads that belong to n. Notes touched in the editor are saved as in block_save."""
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    p = _file(S, v, cid)
    if not p:
        return {"ok": False, "error": "no such chapter"}
    B = RU.parse_blocks(p.read_bytes().decode("utf-8"))
    try:
        i = int(g("n"))
        old = B[i].body
    except (ValueError, IndexError):
        return {"ok": False, "error": "that paragraph is no longer in the chapter; reload the page"}
    if RD.md5(old) != g("sig"):
        return {"ok": False, "error": "the chapter changed since this page was drawn; reload it first"}
    if _kind(old)[0] not in ("para", "heading", "front", "source"):
        return {"ok": False, "error": "a new paragraph can only follow a paragraph or a heading"}
    if g("first") and _kind(old)[0] not in ("para", "heading"):
        return {"ok": False, "error": "only a paragraph or a heading can be split"}
    first = g("first").replace("\r\n", "\n").strip("\n") if g("first") else old
    second = g("second").replace("\r\n", "\n").strip("\n")
    if not first.strip():
        return {"ok": False, "error": "the paragraph is empty"}
    if second.strip() and _kind(second)[0] not in ("para", "heading", "source"):
        return {"ok": False, "error": "the new paragraph does not look like text"}
    try:
        payload = json.loads(g("notes") or "{}")
        nsig = json.loads(g("nsig") or "{}")
    except ValueError:
        return {"ok": False, "error": "the notes could not be read; reload the page"}
    err = RA.apply_notes(B, i, payload, nsig)
    if err:
        return {"ok": False, "error": err}
    B[i] = RU.Block(first, B[i].tail)
    moved = AN.follow_edit(B, i, old, first) if first != old else []
    RA.add_notes(B, i, payload.get("added") or [])
    pos = i + 1
    while pos < len(B) and RU._cls(B[pos].body) == "comment":
        pos += 1
    nb = None
    if second.strip():
        prev, tail = B[pos - 1], "\n\n"
        if "\n\n" not in prev.tail:                   # after the last block of the file
            tail, B[pos - 1] = prev.tail, RU.Block(prev.body, "\n\n")
        nb = RU.Block(second, tail)
        B.insert(pos, nb)
    RA.drop_notes(B, payload.get("dropped") or [])
    pos = next((j for j, b in enumerate(B) if b is nb), -1)
    uid = _write(v, p, B, f"{'split' if first != old else 'added'} a paragraph of {cid}", cid)
    return {"ok": True, "undo": uid, "new": pos, "moved": [{"from": a, "to": b} for a, b in moved]}


def delete(S, v: dict, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    p = _file(S, v, cid)
    if not p:
        return {"ok": False, "error": "no such chapter"}
    B = RU.parse_blocks(p.read_bytes().decode("utf-8"))
    try:
        i = int(g("n"))
        old = B[i].body
    except (ValueError, IndexError):
        return {"ok": False, "error": "that paragraph is no longer in the chapter; reload the page"}
    if RD.md5(old) != g("sig"):
        return {"ok": False, "error": "the chapter changed since this page was drawn; reload it first"}
    if _kind(old)[0] not in ("para", "heading", "source"):
        return {"ok": False, "error": "this block cannot be removed here"}
    tail = B[i].tail
    del B[i]
    if i == len(B) and B:                             # the file keeps its own ending
        B[-1] = RU.Block(B[-1].body, tail)
    dropped = RA.drop_notes(B, RA.REF.findall(old))
    uid = _write(v, p, B, f"removed a paragraph of {cid}", cid)
    return {"ok": True, "undo": uid, "notes_dropped": dropped}


def decide_suggestion(S, v: dict, form: dict) -> dict:
    """Accept or reject one CriticMarkup suggestion (by its place in the file), or all of them."""
    import critic
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    p = _file(S, v, cid)
    if not p:
        return {"ok": False, "error": "no such chapter"}
    raw = p.read_bytes().decode("utf-8")
    accept = g("accept") == "1"
    try:
        if g("i") == "all":
            new = critic.decide_all(raw, accept)
        else:
            want = g("text")
            s = next((x for x in critic.suggestions(raw) if str(x["i"]) == g("i")), None)
            if not s or (want and want != s["old"] + "\u0000" + s["new"]):
                return {"ok": False, "error": "the chapter changed since this page was drawn; reload it"}
            new = critic.decide(raw, s["i"], accept)
    except (KeyError, ValueError):
        return {"ok": False, "error": "no such suggestion"}
    if new == raw:
        return {"ok": True}
    what = ("accepted" if accept else "rejected") + (" all suggestions in " if g("i") == "all" else " a suggestion in ") + cid
    uid = UN.write(Path(v["path"]), p, new.encode("utf-8"), what, cid)
    RD._CACHE.clear()
    return {"ok": True, "undo": uid}


def tidy_notes(S, v: dict, form: dict) -> dict:
    """The Markdown view's "Tidy notes": the text with its note texts under their paragraphs or all at the end.
    Only returns the text; the page puts it in and saves it as an ordinary edit (one Undo)."""
    import importlib.util
    import engine as E
    spec = importlib.util.spec_from_file_location("tidy_notes", E.ENGINE / "scripts" / "common" / "tidy_notes.py")
    T = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(T)
    body = ((form.get("body") or [""])[0]).replace("\r\n", "\n")
    where = (form.get("where") or ["para"])[0]
    try:
        new = T.tidy(body, where)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "body": new, "changed": new != body}


def save_all(S, v: dict, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    p = _file(S, v, cid)
    if not p:
        return {"ok": False, "error": "no such chapter"}
    new = g("body").replace("\r\n", "\n")
    if not new.strip():
        return {"ok": False, "error": "the text is empty"}
    if not new.endswith("\n"):
        new += "\n"
    with SV.LOCK:
        now = raw = p.read_bytes().decode("utf-8")
        whole, merged = new, False
        if RD.md5(now) != g("sig"):
            raw = SV.base(p, g("sig"))
            if raw is None:
                return dict(STALE, error="the chapter changed since this page was drawn; copy your text, reload, and try again")
            whole, merged = SV.merge(raw, new, now, g("mine") == "1")
            if whole is None:
                return dict(STALE, error="the same words were changed here and elsewhere", clash=True)
        n_old, n_new = len(RD.REVIEW_RE.findall(raw)), len(RD.REVIEW_RE.findall(new))
        uid = UN.write(Path(v["path"]), p, whole.encode("utf-8"), f"edited {cid} as Markdown", cid)
        RD._CACHE.clear()
        return {"ok": True, "undo": uid, "sig": SV.seen(p, new), "comments_lost": max(0, n_old - n_new), "merged": merged}


def add_comment(S, v: dict, form: dict) -> dict:
    """A new comment thread on words of paragraph n: a REVIEW block (REVIEW-AUTHOR when it is meant for the author)
    after the paragraph and the threads already on it. The quoted phrase is what the person selected."""
    import datetime as _dt
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    p = _file(S, v, cid)
    if not p:
        return {"ok": False, "error": "no such chapter"}
    B = RU.parse_blocks(p.read_bytes().decode("utf-8"))
    try:
        i = int(g("n"))
        if i >= len(B) or RD.md5(B[i].body) != g("sig"):          # moved by changes made elsewhere: the one paragraph with these words
            same = [k for k, b in enumerate(B) if RD.md5(b.body) == g("sig")]
            i = same[0] if len(same) == 1 else i
        body = B[i].body
    except (ValueError, IndexError):
        return {"ok": False, "error": "that paragraph is no longer in the chapter; reload the page"}
    if RD.md5(body) != g("sig"):
        return {"ok": False, "error": "the chapter changed since this page was drawn; reload it first"}
    mark = B[i]
    if g("en"):                          # the comment was a <!-- … --> or {>>…<<} in the text: that goes, in the same step
        try:
            j = int(g("en"))
            was = B[j].body
        except (ValueError, IndexError):
            return {"ok": False, "error": "that paragraph is no longer in the chapter; reload the page"}
        new = g("ebody").replace("\r\n", "\n").strip("\n")
        if RD.md5(was) != g("esig") or _kind(was)[0] not in DELETABLE or (j == i and not new.strip()):
            return {"ok": False, "error": "the chapter changed since this page was drawn; reload it first"}
        if new.strip():
            B[j].body = new
            body = mark.body
        else:
            if j and j == len(B) - 1:                    # the file keeps its own ending
                B[j - 1].tail = B[j].tail
            del B[j]
        i = next(k for k, b in enumerate(B) if b is mark)
    if _kind(body)[0] not in ("para", "heading", "source"):
        return {"ok": False, "error": "comments go on paragraphs and headings (a note's comment goes on its number in the text)"}
    text = g("text").replace("\r\n", "\n").strip().replace("-->", "—>")
    if not text:
        return {"ok": False, "error": "write something first"}
    phrase = " ".join(g("phrase").split()).replace("-->", "").strip()[:200]
    who = RD._git_name(Path(v["path"]))
    when = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = text.split("\n")
    msg = f"- **{who}** ({when}): {lines[0]}" + "".join("\n" + ("  " + ln if ln.strip() else "") for ln in lines[1:])
    kw = "REVIEW-AUTHOR" if g("author") == "1" else "REVIEW"
    try:
        occ = max(1, int(g("occ") or 1))
    except ValueError:
        occ = 1
    head = f'{kw} anchored to: "{phrase}"{AN.head_suffix(occ)}' if phrase else f"{kw} at top"
    block = f"<!-- {head}\n{msg}\n-->"
    pos = i + 1
    while pos < len(B) and RU._cls(B[pos].body) == "comment":
        pos += 1
    prev, tail = B[pos - 1], "\n\n"
    if "\n\n" not in prev.tail:
        tail, B[pos - 1] = prev.tail, RU.Block(prev.body, "\n\n")
    B.insert(pos, RU.Block(block, tail))
    uid = _write(v, p, B, f"added a comment to {cid}", cid)
    return {"ok": True, "undo": uid, "who": who}


EDITABLE = ("para", "heading", "source", "front", "note")
DELETABLE = ("para", "heading", "source", "note")


def save_doc(S, v: dict, form: dict) -> dict:
    """The continuous Write page saves the whole chapter as a list of its blocks, in order:
    {"n": i} a block left as it was, {"n": i, "md": text} a block edited, {"md": text} a new one (Return made it).
    Comment threads, hidden flags and anything the page does not draw keep their place even when they are not in the
    list; a text block left out was deleted. Comment anchors follow edited paragraphs. Returns, for every item sent,
    its index and signature in the file now, so the page keeps working without being drawn again."""
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    p = _file(S, v, cid)
    if not p:
        return {"ok": False, "error": "no such chapter"}
    with SV.LOCK:
        return _save_doc(v, g, cid, p)


STALE = {"ok": False, "error": "the chapter was changed elsewhere since this page was drawn; reload to see it (your last words may need typing again)", "stale": True}


def _save_doc(v: dict, g, cid: str, p: Path) -> dict:
    now = p.read_bytes().decode("utf-8")
    raw0 = now
    if RD.md5(now) != g("sig"):               # changed since: the page's changes are worked out against the text it had
        raw0 = SV.base(p, g("sig"))
        if raw0 is None:
            return dict(STALE)
    try:
        items = json.loads(g("items") or "[]")
        assert isinstance(items, list)
    except (ValueError, AssertionError):
        return {"ok": False, "error": "the page sent something unreadable; reload it"}
    B = RU.parse_blocks(raw0)
    kinds = [_kind(b.body)[0] for b in B]
    out: list[list] = []                      # [orig index or None, body, item index or None]
    seen: set[int] = set()
    edits = []
    for k, it in enumerate(items):
        n, md = it.get("n"), it.get("md")
        if md is not None:
            md = str(md).replace("\r\n", "\n").strip("\n")
        if n is not None:
            try:
                i = int(n)
            except (TypeError, ValueError):
                return {"ok": False, "error": "the page sent something unreadable; reload it"}
            if not 0 <= i < len(B) or i in seen:
                return {"ok": False, "error": "the page is out of step with the file; reload it", "stale": True}
            seen.add(i)
            if md is None or md == B[i].body:
                out.append([i, B[i].body, k])
                continue
            if kinds[i] not in EDITABLE:
                return {"ok": False, "error": "a comment or hidden block cannot be edited here"}
            if not md.strip():
                if kinds[i] in DELETABLE:
                    continue
                return {"ok": False, "error": "the title block cannot be emptied here"}
            out.append([i, md, k])
            edits.append((len(out) - 1, B[i].body, md))
        else:
            if md is None or not md.strip():
                continue
            if _kind(md)[0] not in ("para", "heading", "source", "note"):
                return {"ok": False, "error": "a new paragraph does not look like text"}
            out.append([None, md, k])
    for i in range(len(B)):                   # what the page did not send: deleted text, or kept in its place
        if i in seen or kinds[i] in DELETABLE:
            continue
        j = i - 1
        idxs = [e[0] for e in out]
        while j >= 0 and j not in idxs:
            j -= 1
        at = idxs.index(j) + 1 if j >= 0 else 0
        while at < len(out) and out[at][0] is not None and out[at][0] < i and out[at][0] not in seen:
            at += 1
        out.insert(at, [i, B[i].body, None])
        edits = [(x + 1 if x >= at else x, a, b) for x, a, b in edits]
    if not any(e[1].strip() for e in out):
        return {"ok": False, "error": "the chapter would be empty"}
    NB = []
    for k, (i, body, _) in enumerate(out):
        tail = B[i].tail if i is not None else "\n\n"
        as_was = i is not None and k < len(out) - 1 and out[k + 1][0] == i + 1     # neighbours in the file already
        if k < len(out) - 1 and "\n\n" not in tail and not as_was:
            tail = "\n\n"
        NB.append(RU.Block(body, tail))
    NB[-1] = RU.Block(NB[-1].body, B[-1].tail if B else "\n")
    moved = []
    for x, old, new in edits:
        moved += AN.follow_edit(NB, x, old, new)
    new_raw = "".join(b.body + b.tail for b in NB)
    uid, whole, merged = "", new_raw, False
    if now != raw0:
        whole, merged = SV.merge(raw0, new_raw, now, g("mine") == "1")
        if whole is None:
            return dict(STALE, error="the same words were changed here and elsewhere", clash=True)
    if whole != now:
        uid = UN.write(Path(v["path"]), p, whole.encode("utf-8"), f"edited {cid} in Write", cid, coalesce=0 if g("mine") == "1" else 300)
        RD._CACHE.clear()
    SV.seen(p, new_raw)
    where = {e[2]: x for x, e in enumerate(out) if e[2] is not None}
    return {"ok": True, "undo": uid, "sig": RD.md5(new_raw), "moved": [{"from": a, "to": b} for a, b in moved], "merged": merged,
            "map": [{"n": where[k], "sig": RD.md5(NB[where[k]].body)} if k in where else None for k in range(len(items))]}


def raw(S, v: dict, q: dict) -> dict:
    p = _file(S, v, (q.get("chapter") or [""])[0])
    if not p:
        return {"ok": False, "error": "no such chapter"}
    t = p.read_bytes().decode("utf-8")
    return {"ok": True, "body": t, "sig": SV.seen(p, t)}


def _langs(p) -> list:
    """The languages "Mark language" offers first: those already marked in the chapter, most used first."""
    import re as _re
    from collections import Counter
    try:
        t = p.read_text(encoding="utf-8")
    except Exception:
        return []
    c = Counter(m.group(1) for m in _re.finditer(r'\{lang="?([A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*)"?\}', t))
    return [k for k, _ in c.most_common(6)]


def page(S, v: dict, cid: str) -> tuple[int, bytes]:
    p = _file(S, v, cid)
    if not p:
        return 404, b"<!doctype html><meta charset=utf-8><p style='font:15px system-ui;padding:30px'>No such chapter.</p>"
    import subprocess
    try:
        me = subprocess.run(["git", "config", "user.name"], cwd=v["path"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        me = ""
    import prefs as PF
    cfg = {"chapter": cid, "v": "" if S.ROOT_OVERRIDE else v["name"], "token": S.TOKEN, "me": me or "Editor", "langs": _langs(p),
           "ui": PF.ui_get(), "paper": P.is_paper(Path(v["path"])),
           "solo": P.is_paper(Path(v["path"])) or P.is_facing(Path(v["path"]))}
    j = json.dumps(cfg).replace("</", "<\\/")
    return 200, (PAGE.replace("{{CFG}}", j).replace("{{TITLE}}", S.e(cid))).encode("utf-8")


PAGE = r"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Write · {{TITLE}}</title>
<style>
:root{--ink:#23272B;--mute:#5E656C;--line:#E4DFD5;--acc:#1F5C73;--paper:#FCFBF8}
html,body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 system-ui,-apple-system,sans-serif}
#bar{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:6px;padding:5px 14px;background:rgba(252,251,248,.95);backdrop-filter:blur(6px);border-bottom:1px solid var(--line);min-height:38px;box-sizing:border-box}
#bar .rw button.on{background:#fff;color:#123E4F;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}#bar .rw button[data-m=suggest].on{color:#245C2F}
#bar .lk{display:inline-flex;align-items:center;gap:6px;color:#4A5158;font:600 13px system-ui;margin-right:4px}
#bar .unl{display:inline-flex;align-items:center;gap:6px;border:1px solid #1F5C73;background:#fff;color:#1F5C73;border-radius:7px;padding:3px 11px;font:600 13px system-ui;cursor:pointer}
#bar .done{display:inline-flex;align-items:center;gap:6px;border:1px solid #1F5C73;background:#fff;color:#1F5C73;border-radius:7px;padding:3px 11px;font:600 13px system-ui;cursor:pointer;margin:0 10px 0 0}#bar .done:hover{background:#EEF4F6}
#bar .mh{color:#5E656C;font-size:12.5px;margin:0 6px;white-space:nowrap}#bar .mh{min-width:0;flex:0 1 auto;overflow:hidden;text-overflow:ellipsis}body.mdmode #mdtools{flex:none}@media(max-width:1100px){#bar .mh{display:none}}
#lockbar{display:none;align-items:center;gap:6px}#editbar{display:inline-flex;align-items:center}
body.locked #lockbar{display:inline-flex}body.locked #editbar{display:none}
body.locked #fmt,body.locked #mdtools{opacity:.4;pointer-events:none}
#aa,#sbp{border:0;background:transparent;font:600 13px system-ui;color:#3B434B;padding:3px 8px;border-radius:6px;cursor:pointer}#aa:hover,#sbp:hover{background:#EFEBE2}#aa[aria-pressed=true],#sbp[aria-pressed=true]{background:#DCE9EE;color:#123E4F}body.locked #aa{opacity:.35;pointer-events:none}body.mdmode #aa,body.mdmode #sbp{display:none}#sbp{display:inline-flex;align-items:center;padding:4px 8px}#sbp svg{display:block}body.nofmt #fmt{display:none}body.locked #savemd{display:none!important}
body.sugm #bar{background:#EEF7EF;border-bottom:2px solid #3E8A4A}
ins.sug,del.sug{cursor:pointer}ins.sug.hasnote::after,del.sug.hasnote::after{content:'💬';display:inline-block;font-size:.62em;vertical-align:.7em;margin-left:2px;text-decoration:none;opacity:.8}body.nosug .sug.hasnote::after{display:none}ins.sug.on,del.sug.on{outline:2px solid rgba(62,138,74,.45);outline-offset:1px;border-radius:2px}
#bar .eye{display:none;align-items:center;gap:6px;white-space:nowrap;border:1px solid transparent;background:transparent;color:#3B434B;border-radius:7px;padding:3px 9px;font:13px system-ui;cursor:pointer}body.hassug #bar .eye{display:inline-flex}
body.nosug #bar .eye{border-color:#D6CFC0;background:#fff;color:#5E656C}
body.nosug ins.sug{display:none}body.nosug del.sug{text-decoration:none;background:none;color:inherit;cursor:text}body.nosug .sgc{display:none!important}
#sgcol{position:absolute;width:300px;pointer-events:none}#sgcol>*{pointer-events:auto}
.sgc{position:absolute;left:0;right:0;font:13px/1.45 system-ui;background:#fff;border:1px solid #E3DED3;border-left:3px solid #3E8A4A;border-radius:8px;padding:7px 10px;color:#2E3338;cursor:pointer;transition:top .12s;user-select:none;-webkit-user-select:none}
.sgc.on{box-shadow:0 4px 14px rgba(0,0,0,.12);border-color:#9CC6A3}.sgc .who{display:flex;gap:6px;align-items:baseline;font-size:12px;color:#6A7178}.sgc .who b{color:#2E3338;font-size:12.5px}
.snote.full{-webkit-line-clamp:unset!important;display:block!important}.nlinks{display:flex;gap:12px;margin:-3px 0 8px 9px;font:12px system-ui}.nlinks a{color:#1F5C73;cursor:pointer}.nlinks a:hover{text-decoration:underline}
.sgc .snote,#sugpop .snote{font:italic 12.5px/1.4 system-ui;color:#5E656C;border-left:2px solid #DDD6C6;padding-left:7px;margin:2px 0 7px;display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}#sugpop .snote{max-width:340px}.sgc .what{margin:3px 0 6px}.sgc .what ins{text-decoration:none;color:#17451F;background:#E3F2E5}.sgc .what del{color:#7A1F12;text-decoration:line-through;background:#FBEAE7}
.sgc .r{display:flex;gap:6px}.sgc button{font:12.5px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:7px;padding:2px 10px;cursor:pointer}.sgc button.ok{background:#245C2F;border-color:#245C2F;color:#fff}
#chips{position:fixed;z-index:22;display:none;gap:4px;background:rgba(252,251,248,.95);padding:4px 2px;border-radius:9px}#chips.on{display:flex}
#chips button{border:1px solid #DDD6C6;background:#fff;border-radius:14px;padding:2px 10px;font:12px system-ui;color:#3B434B;cursor:pointer}#chips button.on{background:#1F5C73;border-color:#1F5C73;color:#fff}
body.flt-fn .cmk,body.flt-fn .sgc,body.flt-cm .sgc,body.flt-sg .cmk{display:none!important}
body.wfm.flt-cm .fnote,body.wfm.flt-sg .fnote{visibility:hidden}
#sugpop{position:absolute;z-index:40;display:none;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.16);padding:8px 10px;font:13px system-ui;color:#23272B;max-width:340px}
#sugpop .w{color:#5E656C;margin-bottom:6px}#sugpop .r{display:flex;gap:6px;align-items:center;flex-wrap:wrap}#sugpop button{font:13px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:7px;padding:3px 10px;cursor:pointer}
#sugpop button.ok{background:#245C2F;border-color:#245C2F;color:#fff}#sugpop .all{margin-top:6px;padding-top:6px;border-top:1px solid #EEE9DE;color:#5E656C}#sugpop .all a{color:#1F5C73;cursor:pointer;margin-left:6px}
#doc .rbody{font-size:var(--fs,18.5px);max-width:var(--col,36em)}
#bar .seg{display:inline-flex;background:#EFEBE2;border-radius:8px;padding:2px}#bar .seg button{border:0;background:none;padding:3px 10px;font:12.5px system-ui;cursor:pointer;color:#3B434B;border-radius:6px}
#bar .seg button.on{background:#fff;color:#1B1F23;box-shadow:0 1px 2px rgba(0,0,0,.08)}
#bar .sp{flex:1}#bar .st{font-size:12.5px;color:var(--mute);white-space:nowrap}#bar .st.err{color:#A33B0E}
#bar button.b{font:13px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:7px;padding:3px 11px;cursor:pointer;color:var(--ink)}#bar button.pri{background:var(--acc);border-color:var(--acc);color:#fff}
#fmt{display:flex;align-items:center;gap:2px;min-width:0;flex:0 1 auto;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;overscroll-behavior-x:contain}#fmt::-webkit-scrollbar{display:none}
/* too narrow for every tool: the row scrolls sideways (trackpad, or the wheel), faded at the edge that hides more */
#fmt.more-r{-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 28px),transparent);mask-image:linear-gradient(to right,#000 calc(100% - 28px),transparent)}#fmt.more-l{-webkit-mask-image:linear-gradient(to right,transparent,#000 28px);mask-image:linear-gradient(to right,transparent,#000 28px)}#fmt.more-l.more-r{-webkit-mask-image:linear-gradient(to right,transparent,#000 28px,#000 calc(100% - 28px),transparent);mask-image:linear-gradient(to right,transparent,#000 28px,#000 calc(100% - 28px),transparent)}@media(max-width:900px){#wc{display:none}}#style{display:none!important}
#fmt .rbar{display:flex;align-items:center;gap:2px;flex-wrap:nowrap;padding:0;border:0;background:none}
#fmt .rbar button{white-space:nowrap;flex:none;font:13.5px system-ui;min-width:28px;height:28px;border:0;background:none;border-radius:6px;cursor:pointer;padding:0 7px;color:#3B434B}
#fmt .rbar button:hover{background:#EFEBE2}#fmt .rbar button.on{background:#DCE9EE;color:#123E4F}#fmt .rbar .sep{width:1px;height:18px;background:#DDD6C6;margin:0 4px}#fmt .rbar .sp{display:none}
#style{font:13px system-ui;border:1px solid #DDD6C8;border-radius:7px;background:#fff;padding:3px 6px;margin-right:6px;color:#23272B}
#bar button{white-space:nowrap;flex:none}#mdtools{flex-wrap:nowrap;min-width:0}body.mdmode #fmt{display:none}#mdtools{display:none;align-items:center;gap:6px;font:12.5px system-ui;color:#3B434B}body.mdmode #mdtools{display:flex}.fdw{position:relative}#mdtidym{display:none;position:absolute;top:30px;left:0;z-index:30;flex-direction:column;gap:2px;min-width:250px;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 30px rgba(0,0,0,.16);padding:8px 10px}#mdtidym.on{display:flex}#mdfoldm #mdgo{display:flex;justify-content:space-between;border:0;background:none;padding:5px 6px;border-radius:6px;font:inherit;color:#23272B;cursor:pointer}#mdfoldm #mdgo:hover{background:#F1EEE6}#mdgo span{color:#8A9096}#mdtidym button{border:0;background:none;text-align:left;padding:5px 6px;border-radius:6px;font:12.5px system-ui;color:#23272B;cursor:pointer;white-space:nowrap}#mdtidym button:hover{background:#F1EEE6}#mdtidym label{margin:6px 0 0!important;padding:6px 2px 0;border-top:1px solid #EEE9DE;white-space:nowrap;display:flex;gap:6px;align-items:center}#mdtidym .fh{color:#6A7178;font-size:11.5px;padding:2px 6px 4px;white-space:normal}#mdfoldm{display:none;position:absolute;top:30px;left:0;z-index:30;flex-direction:column;gap:2px;min-width:210px;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 30px rgba(0,0,0,.16);padding:8px 10px}#mdfoldm.on{display:flex}#mdfoldm label{margin:0!important;padding:4px 2px;white-space:nowrap}#mdfoldm .fh{color:#6A7178;font-size:11.5px;margin-top:4px;border-top:1px solid #EEE9DE;padding-top:6px;white-space:normal}#mdtools label{display:flex;align-items:center;gap:4px;margin-left:6px}
#doc .re{border:0;background:none;border-radius:0}
#doc .rbody{box-sizing:content-box;max-width:var(--col,36em);margin:0 auto;padding:34px 32px 40vh;font:var(--fs,18.5px)/1.62 'Source Serif 4',Charter,'Iowan Old Style',Georgia,serif;max-height:none;overflow:visible;min-height:50vh;white-space:pre-wrap;word-break:normal;hyphens:auto;-webkit-hyphens:auto;outline:none}
#doc .rbody>p,#doc .rbody>div:not(.wfix):not(.fnote){margin:0 0 1em}
#doc .rbody h1,#doc .rbody h2,#doc .rbody h3,#doc .rbody h4{font-weight:600;line-height:1.25;margin:1.4em 0 .55em}
#doc .rbody .front.bare{margin-bottom:10px!important}#doc .rbody .front.bare+:is(h1,h2,h3,h4){margin-top:10px}#doc .rbody h1{font-size:1.55em}#doc .rbody h2{font-size:1.3em}#doc .rbody h3{font-size:1.1em}#doc .rbody h4{font-size:1em;font-style:italic}
#doc .rbody blockquote{font-size:.92em;margin:0 0 1em;padding-left:1.4em;border-left:2px solid #E3DED3;color:#2E3338}
#doc .rbody ul,#doc .rbody ol{margin:0 0 1em;padding-left:1.6em}#doc .rbody li{margin:0 0 .3em}#doc .rbody li>ul,#doc .rbody li>ol{margin:.3em 0 0}
#doc .rbody .rfn.nodef{color:#A33B0E;background:#FBE3DC;border-radius:3px;text-decoration:underline wavy #D9673A}#doc .rbody .rfn{display:inline;background:none;border:0;border-radius:0;padding:0 1px;margin:0;font:600 .62em system-ui;vertical-align:super;line-height:0;color:var(--acc);cursor:pointer}
#doc .rbody .rci{display:inline;background:none;border:0;border-bottom:1px dotted #9AAA6A;border-radius:0;padding:0;margin:0;font:inherit;color:#44541A;white-space:normal}#doc .rbody .rci.flash{background:#FFE7BF}#doc .rbody .rci.miss{color:#9A3412;background:#FDF0E8;border-bottom:1.5px dashed #E39B73;border-radius:2px}
#bibmiss{display:none;position:sticky;top:38px;z-index:18;background:#FBF4E4;color:#5C4510;font:13px system-ui;padding:6px 16px;text-align:center;border-bottom:1px solid #EFE2BF}#bibmiss b{font-weight:600}#bibmiss button{font:12.5px system-ui;margin-left:8px;border:1px solid #B48A2C;background:#fff;color:#6B4E08;border-radius:6px;padding:1px 9px;cursor:pointer}#bibmiss button.go{background:#1F5C73;border-color:#1F5C73;color:#fff}#bibmiss .x{border:0;background:none;color:#8A7A50;font-size:15px;margin-left:10px;padding:0 4px}
#wside .pc .k{display:flex;align-items:baseline;gap:6px}#wside .pc .k .ed{margin-left:auto;border:0;background:none;padding:0 2px;font:12px system-ui;color:#1F5C73;cursor:pointer;opacity:.55;transition:opacity .12s}#wside .pc:hover .k .ed,#wside .pc.on .k .ed,#wside .pc .k .ed:focus{opacity:1}#wside .pc .k .ed:hover{text-decoration:underline}
#doc .rbody .fnote{font-size:.8em;line-height:1.5;color:#3B434B;padding-left:2.2em;position:relative;margin:0 0 .45em}
#doc .rbody .fnote::before{content:attr(data-num) '.';position:absolute;left:0;width:1.7em;text-align:right;color:var(--acc);font:600 12px system-ui;top:.25em}
#doc .rbody .fnote.flash,#doc .rbody>.flash{background:#FFF3CC;transition:background .6s}
#doc .rbody .fnote.orph::after{content:' (no longer marked in the text)';font:12px system-ui;color:#A33B0E}
.wfix{white-space:normal;user-select:none;-webkit-user-select:none}
.wfix textarea{width:100%;box-sizing:border-box;font:13px/1.55 ui-monospace,Menlo,monospace;border:1px solid #9CC0CD;border-radius:8px;padding:8px 10px;min-height:120px;resize:vertical;user-select:text;-webkit-user-select:text}
.front{margin:0 0 1em;cursor:pointer;border-radius:8px;padding:4px 8px;margin-left:-8px;margin-right:-8px}.front:hover{background:#F5F2EA}
.front{padding:10px 12px!important;margin-left:-12px!important;margin-right:-12px!important;margin-bottom:calc(1em - 6px)!important}.front .ft{font:600 1.62em/1.2 'Source Serif 4',Charter,Georgia,serif}.front .fs{font:italic 1.03em/1.35 'Source Serif 4',Charter,Georgia,serif;color:#3B434B;margin-top:.2em}
.front .fa{font:14px system-ui;color:#5E656C;margin-top:10px}.front .fe{font:12px system-ui;color:var(--acc);margin-top:6px;opacity:0}.front:hover .fe{opacity:1}
.front.open{cursor:auto;background:none}.front .r,.src .r{display:flex;gap:8px;justify-content:flex-end;margin-top:6px}.front .r button,.src .r button{font:12.5px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:6px;padding:3px 10px;cursor:pointer}
.src{font:13px/1.55 ui-monospace,Menlo,monospace;white-space:pre-wrap;background:#F6F3EC;border:1px solid #ECE6D8;border-radius:6px;padding:8px 10px;margin:0 0 1em;color:#3B434B;cursor:pointer}
.src .lab{display:block;font:600 11px system-ui;color:var(--mute);text-transform:uppercase;letter-spacing:.05em;margin-bottom:3px}.src.open{cursor:auto;background:none;border:0;padding:0}
.src.tv{font:inherit;white-space:normal;background:none;border:0;padding:0;cursor:auto;color:inherit}.src.qv{font:inherit;white-space:normal;background:none;border:0;padding:0;margin:0;border-radius:4px}.src.qv:hover{background:#F6F3EC}.src.qv blockquote{font-size:.92em;margin:0 0 1em;padding-left:1.4em;border-left:2px solid #E3DED3;color:#2E3338}.src.qv blockquote p{margin:0 0 .5em}#doc blockquote.mq>p{margin:0 0 .5em}#doc blockquote.mq>p:last-child{margin-bottom:0}.src.qv.open{background:none}
#doc .src.pv.toc ul{list-style:none;padding-left:0;margin:0}#doc .src.pv.toc ul ul{padding-left:1.5em}#doc .src.pv.toc a{color:inherit;text-decoration:none}#doc .src.pv.toc a:hover{color:#1F5C73;text-decoration:underline;text-underline-offset:3px}
/* a rule; a block shown as it prints (a click opens its Markdown); a plain <!-- comment --> between paragraphs */
.src.rule{background:none;border:0;padding:5px 0;margin:calc(1.6em - 5px) 0;cursor:pointer}.src.pv hr,.src.rule hr{border:0;border-top:1px solid #D9D3C6;height:0;margin:0}.src.rule:hover hr,.src.rule.on hr{border-top-color:#8FB3C0}
.src.pv{font:inherit;white-space:normal;background:none;border:0;padding:0;color:inherit;border-radius:4px}.src.pv:hover{background:#F6F3EC}.src.pv.open{background:none}
.src.pv .pvb>:first-child,.src.pv .pvb>section>:first-child{margin-top:0}.src.pv .pvb>:last-child,.src.pv .pvb>section>:last-child{margin-bottom:0}.src.pv p{margin:0 0 .6em}.src.pv a{color:#1F5C73}.src.pv img{max-width:100%}.src.pv figure{margin:0;text-align:center}.src.pv figcaption{font-size:.86em;color:#4A5158;margin-top:.4em}
.src.pv pre{font:13px/1.55 ui-monospace,Menlo,monospace;background:#F6F3EC;border-radius:6px;padding:8px 10px;margin:0;overflow-x:auto}.src.pv table{border-collapse:collapse;font-size:.92em;line-height:1.45}.src.pv th,.src.pv td{border:1px solid #DDD6C6;padding:5px 9px;text-align:left;vertical-align:top}.src.pv th{background:#F3F0E8;font-weight:600}.src.pv dt{font-weight:600}.src.pv dd{margin:0 0 .5em 1.6em}.src.pv math[display=block]{margin:.4em 0}
.src.pv .rfnv{font:600 .62em system-ui;color:var(--acc);line-height:0}
.src.fence{font:11.5px system-ui;color:#8A9096;background:none;border:0;padding:0;margin:0 0 .6em}.src.fence.open{margin-bottom:1em}
.hcm{margin:0 0 1em}#doc .hcm .rraw.rcmt{display:block;background:none;border:0;border-radius:6px;padding:2px 8px;margin:0 -8px;font:13px/1.5 system-ui;color:#7A7360;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;vertical-align:0}#doc .hcm .rraw.rcmt::before{margin-right:7px;font-size:11px}#doc .hcm .rraw.rcmt:hover{background:#FBF6E6}
#wside .pc.inl .k{flex-wrap:wrap;row-gap:0}#wside .pc.inl .k .acts{margin-left:auto;display:flex;gap:10px;white-space:nowrap}#wside .pc.inl .k .ed{margin-left:0}#wside .pc.inl:not(.on) .tx,#sugpop .snote.htm{display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}#sugpop .snote.htm{-webkit-line-clamp:12;white-space:pre-wrap}
.notes-h{font:600 12px system-ui;letter-spacing:.06em;text-transform:uppercase;color:var(--mute);border-top:1px solid var(--line);margin:2.4em 0 .9em;padding-top:1em}
.cmk{position:relative;height:0}
/* pop-up mode: a speech bubble in the left margin, on the line of the words the comment is on (layout() places it) */
.cmk .cmb{position:absolute;left:-30px;top:-1.9em;width:22px;height:20px;padding:0;background:none;border:0;cursor:pointer;z-index:3}
.cmk .cmb::before{content:'';position:absolute;left:1px;top:1px;width:20px;height:15px;border-radius:5px;background:#FFE8A8;border:1px solid #E2B64A;box-sizing:border-box}
.cmk .cmb::after{content:'';position:absolute;left:5px;top:14px;border:4px solid transparent;border-top-color:#E2B64A;border-bottom:0}
.cmk .cmb[data-n]::before{content:attr(data-n);font:700 9.5px/13px system-ui;color:#6B5200;text-align:center}
.cmk.pop .cmb::before,.cmk .cmb:hover::before{background:#F5CF66}
.cmk .cmb.res::before{background:#F1EEE7;border-color:#C9C3B5;color:#8A8F94}.cmk .cmb.res::after{border-top-color:#C9C3B5}
.cmk.open{height:auto}
.cm{font:13px/1.45 system-ui;margin:0 0 1em;padding:10px 12px;background:#fff;border:1px solid #EBD38E;border-left:3px solid #E2B64A;border-radius:8px;color:#3C3320;white-space:normal}
.cm .th{display:flex;gap:8px;align-items:center;margin-bottom:6px;font-size:12px;color:#7A6630}.cm .th .q{flex:1;font-style:italic}.cm .tag{font-size:11px;padding:1px 7px;border-radius:9px;background:#F1E4BD}
.cm .msg{margin:6px 0}.cm .msg.rep{margin-left:18px}.cm .msg .w{color:#8C7A4A;font-size:12px}.cm .tx{white-space:pre-wrap}
.cm textarea{width:100%;box-sizing:border-box;font:13px/1.4 system-ui;border:1px solid #E3CE92;border-radius:6px;padding:6px 8px;margin-top:6px;background:#fff;user-select:text;-webkit-user-select:text}
.cm button.b{font:12px system-ui;border:1px solid #D9C48A;background:#fff;border-radius:6px;padding:3px 9px;cursor:pointer;color:#4A3B12}.cm button.b.pri{background:#1F5C73;border-color:#1F5C73;color:#fff}
.cm .r{display:flex;gap:6px;align-items:center;margin-top:6px}.cm .r .sp{flex:1}.cm .err{color:#9B2C1F}
body.wcp #doc .rbody{padding-left:34px;box-sizing:border-box}
#mdwrap{display:none;margin:0 auto;padding:14px 24px;box-sizing:border-box;max-width:calc(var(--mdch,84) * 0.6 * var(--fs,18.5px) * 0.76 + 4.2 * var(--fs,18.5px) * 0.76 + 90px)}#mdwrap .mde{font-size:calc(var(--fs,18.5px) * 0.76)}   /* text size and line length (View) apply here too */.mdnote{font:12.5px system-ui;color:#5E656C;margin:0 0 10px}
body.mdmode #doc,body.mdmode #chips,body.mdmode #chmenu,body.mdmode #wside,body.mdmode #wwire,body.mdmode #sgcol,body.mdmode #sugpop{display:none!important}body.mdmode #mdwrap{display:block}
#toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#23272B;color:#fff;border-radius:9px;padding:8px 14px;font:14px system-ui;display:none;z-index:50}
#toast button{margin-left:12px;background:#fff;color:#23272B;border:0;border-radius:6px;padding:2px 10px;font:600 13px system-ui;cursor:pointer}
#stale{display:none;position:sticky;top:38px;z-index:19;background:#FBE6DA;color:#7A3410;font:13.5px system-ui;padding:8px 16px;text-align:center}#stale button{margin-left:10px}#merged{display:none;position:sticky;top:38px;z-index:19;background:#EAF3EA;color:#2B5A33;font:13.5px system-ui;padding:6px 16px;text-align:center}#merged button{margin-left:10px}
.empty{color:#9A958A;font-style:italic}
#cpop{position:fixed;z-index:40;display:none;width:min(420px,92vw);background:#fff;border:1px solid #B9B2A0;border-radius:12px;box-shadow:0 10px 32px rgba(0,0,0,.22);padding:12px 14px;font:14px system-ui}
#cpop .h{font-size:13px;color:#5E656C;margin-bottom:6px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#cpop textarea{width:100%;box-sizing:border-box;font:14px/1.45 system-ui;border:1px solid #CFC8B8;border-radius:8px;padding:7px 9px;resize:vertical}
#cpop label{display:flex;gap:7px;align-items:center;font-size:13px;color:#3B434B;margin:7px 0}#cpop .r{display:flex;gap:8px;align-items:center}#cpop .sp{flex:1}#cpop .err{color:#A33B0E;font-size:12.5px}
/* notes and comments as in Read: in the margin beside the text, or the notes at the end (View menu) */
#doc .rbody{position:relative}
#doc .rbody>div.fgrp{margin:0}
body.wm #doc .rbody{margin-left:max(16px,calc((100% - var(--col,36em) - 64px - 344px) / 2));margin-right:0}
body.wfm #doc .rbody .fnote{position:absolute;left:calc(100% + 12px);width:300px;box-sizing:border-box;margin:0;padding:1px 6px 2px 10px;border-left:2px solid #C9DCE3;font:13px/1.45 'Source Serif 4',Charter,Georgia,serif;color:#3B434B;white-space:pre-wrap;transition:top .12s;border-radius:0 4px 4px 0}
body.wfm #doc .rbody .fnote::before{content:attr(data-num);position:static;display:block;width:auto;text-align:left;font:700 11px/1.5 system-ui;color:var(--acc);cursor:pointer}
body.wfm #doc .rbody .fnote.on{border-left-color:var(--acc);background:#F2F7FC}
body.wfm #doc .rbody .fnote.col:not(.on){white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:pointer}
body.wfm #doc .rbody .fnote.flash{background:#FFE7BF;transition:background .8s}
body.wfm .notes-h,body.wfh .notes-h,body.wfh #doc .rbody .fnote{display:none}
body.wfe #doc .rbody{display:flex;flex-direction:column}body.wfe #doc .rbody>*{flex:none}body.wfe #doc .rbody>div.fgrp{display:contents}
body.wfe #doc .rbody .fnote{order:10000}body.wfe .notes-h{order:9999}
#doc .rbody .fnote{cursor:text}#doc .rbody .fnote.ro{cursor:pointer;user-select:none;-webkit-user-select:none}#doc .rbody .fnote.ro:hover{background:#F5F2EA}#doc .rbody .fnote.ro.open{cursor:auto;background:#fff}#doc .rbody .fnote::before{cursor:pointer}
#doc .rbody .rfn.on{background:#DCE9EE;border-radius:3px}
#doc .rbody a[data-url^="#fn-"][data-fnum]{font-size:0}#doc .rbody a[data-url^="#fn-"][data-fnum]::after{content:attr(data-fnum);font-size:var(--fs,18.5px)}
#doc .rbody .fnote a[data-url^="#fn-"][data-fnum]::after{font-size:13px}
::highlight(vecm){background-color:rgba(242,205,110,.38)}::highlight(vecmon){background-color:rgba(240,190,70,.75)}
/* a comment thread: a card in the margin, a badge that pops the card up, or nothing */
.cmk .cc{display:none}
body.wcm .cmk{position:absolute;left:calc(100% + 12px);width:300px;height:auto;transition:top .12s}body.wcm .cmk .cmb{display:none}body.wcm .cmk .cc{display:block}
body.wch .cmk{display:none}body.wnores .cmk.resd{display:none}
body.cxopen .cc .tx{max-height:none;-webkit-mask-image:none}body.cxopen .cc .rp{display:block}body.cxopen .cc .nrep{display:none}
body.wsp .cmk.pop .cc,body.wsp .cmk .cmb{display:none!important}   /* with the side panel the thread opens there, not as a pop-up */
#wside .pc .cc{border:0;background:none;padding:0;box-shadow:none;cursor:auto;opacity:1;margin-top:2px}#wside .pc .cc .tx{max-height:none;-webkit-mask-image:none}#wside .pc .cc .act{gap:10px}#wside .pc .cc .act span{white-space:nowrap}
body.wcp .cmk.pop .cc{display:block;position:absolute;left:0;top:.2em;width:330px;max-width:calc(100vw - 24px);box-sizing:border-box;z-index:35;box-shadow:0 12px 32px rgba(0,0,0,.18)}
.cc{font:13px/1.45 system-ui;background:#fff;border:1px solid #E3DED3;border-left:3px solid #E2B64A;border-radius:8px;padding:7px 10px;color:#2E3338;white-space:normal;cursor:pointer;user-select:none;-webkit-user-select:none}
.cc.res{border-left-color:#C9C3B5;opacity:.75}.cc.on{cursor:auto;border-color:#C98A00;border-left-color:#E2B64A;box-shadow:0 3px 12px rgba(0,0,0,.1);opacity:1}
.cc .who{display:flex;gap:6px;align-items:baseline;font-size:12px;color:#6A7178}.cc .who b{color:#2E3338;font-size:12.5px}.cc .who .sp{flex:1}.cc .tag{font-size:10.5px;padding:0 6px;border-radius:8px;background:#F1E4BD;color:#6B5200}
.cc .tx{white-space:pre-wrap;margin-top:2px}.cc:not(.on) .tx{max-height:2.9em;overflow:hidden;-webkit-mask-image:linear-gradient(#000 60%,transparent)}
.cc .rp{display:none;border-top:1px solid #EFE7D2;margin-top:6px;padding-top:6px;margin-left:10px}.cc.on .rp{display:block}.cc .nrep{font-size:12px;color:#8C7A4A;margin-top:3px}.cc.on .nrep{display:none}
.cc .act span.del2{color:#A33B0E}.cc .act span.del2:hover{color:#7A2A08}.cc .act{display:none;gap:12px;margin-top:7px;font-size:12.5px;align-items:center}.cc.on .act{display:flex}.cc .act span{color:#5E656C;cursor:pointer}.cc .act span:hover{color:#1F5C73;text-decoration:underline}.cc .act .sp{flex:1}
.cc textarea{display:block;width:100%;box-sizing:border-box;font:13px/1.4 system-ui;border:1px solid #E3CE92;border-radius:6px;padding:6px 8px;margin-top:6px;min-height:56px;resize:vertical;user-select:text;-webkit-user-select:text}
.cc .err{color:#9B2C1F;font-size:12px}
/* where a reference list will be printed */
.bibph{display:flex;gap:12px;align-items:flex-start;background:#F7F5EF;border:1px dashed #D6CFC0;border-radius:10px;padding:10px 14px;margin:0 0 1em;font:14px/1.45 system-ui;color:#3B434B}
.bibph .bi{font-size:18px;line-height:1.2}.bibph b{font-weight:600}.bibph .bn{display:inline-block;margin-left:8px;font-size:12px;background:#E8E2D4;border-radius:9px;padding:0 8px;color:#4A4F55}
.bibph .bh{font-size:12.5px;color:#6A7178;margin-top:3px}.bibph a{color:#1F5C73;cursor:pointer;text-decoration:none}.bibph a:hover{text-decoration:underline}
.bibph.open{display:block;background:none;border:0;padding:0}
.bibph{flex-wrap:wrap}.bibph>.bi{flex:none}.bibph>div:not(.bch){flex:1 1 0;min-width:0}.bibph .bch{box-sizing:border-box;flex-basis:100%;margin-top:10px;padding:10px 12px;background:#fff;border:1px solid #E3DED3;border-radius:8px;font-size:13.5px;cursor:auto}
.bch .bq{font-weight:600;margin-bottom:6px}.bch label{display:flex;gap:8px;align-items:center;margin:4px 0}.bch .bkw{margin:6px 0 4px 24px}.bch .bkw label{display:grid;grid-template-columns:110px 1fr;gap:8px}
.bch select,.bch input:not([type=radio]){font:13.5px system-ui;border:1px solid #D6CFC0;border-radius:6px;padding:3px 6px;user-select:text;-webkit-user-select:text}
.bch .bx{color:#6A7178;font-size:12.5px;margin:6px 0}.bch code{font:12px ui-monospace,Menlo,monospace;background:#F1EEE6;border-radius:4px;padding:0 3px}
.bch .br{display:flex;gap:8px;align-items:center}.bch .br .sp{flex:1}.bch .err{color:#A33B0E;font-size:12.5px}.bch button{font:13px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:7px;padding:3px 12px;cursor:pointer}.bch button.ok{background:#1F5C73;border-color:#1F5C73;color:#fff}
#backb{position:fixed;left:50%;bottom:64px;transform:translateX(-50%);z-index:45;display:none;font:600 13px system-ui;background:#1F5C73;color:#fff;border:0;border-radius:18px;padding:6px 14px;cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.2)}
#style:disabled{opacity:.5;cursor:default}
#wside{position:fixed;right:0;bottom:0;width:var(--rpw,300px);z-index:21;display:none;flex-direction:column;background:#F8F6F1;border-left:1px solid #E3DED3;font:13px/1.45 system-ui;color:#23272B}body.wsp #wside{display:flex}#wside .sf{display:flex;flex-wrap:wrap;gap:4px;align-items:center;padding:10px 12px 8px}#wside .sf button{border:0;border-radius:99px;padding:2px 9px;font:12px system-ui;background:#EAE6DC;color:#3B434B;cursor:pointer}#wside .sf button.on{background:#1F5C73;color:#fff;font-weight:600}#wside .sf .sp{flex:1}#wside .sf .vw,#chips .vw{background:none!important;border:0!important;color:#5E656C!important;font:12px system-ui;padding:2px 4px!important;cursor:pointer}#wside .sl{flex:1;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:8px;padding:0 12px 12px}#wside .pc{background:#fff;border:1px solid #E3DED3;border-radius:10px;padding:8px 10px;cursor:pointer}#wside .pc:hover{border-color:#C9C1AE}#wside .pc.cm{background:#FFFDF2;border-color:#EAD9A0}#wside .pc.cm.on{border-color:#B8901C;box-shadow:0 0 0 3px rgba(233,210,138,.45)}#wside .pc.res{opacity:.6}#wside .pc.fn.on{border-color:#9CC0CD;box-shadow:0 0 0 3px rgba(156,192,205,.35)}#wside .pc .k{font-size:12px;color:#5E656C;margin-bottom:2px}#wside .pc .an{font-size:12px;color:#8A6A12;margin-bottom:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}#wside .pc .who b{font-weight:600}#wside .pc .who i{font-style:normal;font-size:11.5px;color:#8A9096;margin-left:5px}#wside .pc .tx{white-space:pre-wrap;word-break:break-word}#wside .sgh{font:600 11px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#8A8F94;margin:14px 4px 6px}#wside .pc .tx ins{text-decoration:none;background:#E3F2E5;color:#17451F}#wside .pc .tx del{color:#7A1F12;text-decoration:line-through;background:#FBEAE7}#wside .pc .tx .rcm{font-style:italic;color:#6B665A}#wside .pc .nrep{font-size:12px;color:#5E656C;margin-top:3px}#wside .pc .ft{font-size:12px;color:#5E656C;margin-top:3px}#wside .sgc{position:static!important;cursor:pointer}#wside .none{color:#8A9096;padding:10px 2px}#wside .sfoot{padding:8px 12px;border-top:1px solid #E3DED3;font-size:11.5px;color:#6A7178}body.wsp #doc .rbody{margin-left:max(16px,calc((100% - var(--col,36em) - 64px - var(--rpw,300px)) / 2));margin-right:var(--rpw,300px)}body.wsp #chips{display:none!important}body.wsp #sgcol{display:none!important}#wwire{position:fixed;left:0;top:0;width:100vw;height:100vh;pointer-events:none;z-index:22}body.focus #bar{display:none!important}body.focus #doc{padding-top:8px}body.focus #mdwrap{padding-top:8px}body.focus #chips,body.focus #wside,body.focus #wwire{display:none!important}#fwc{display:none;position:fixed;bottom:12px;left:50%;transform:translateX(-50%);z-index:30;font:12px system-ui;color:#8A9096;background:rgba(250,248,243,.92);padding:2px 10px;border-radius:9px}body.focus #fwc{display:block}#doc [data-suf*=lemma] a[data-url^="#"]{font:600 .62em ui-monospace,Menlo,monospace;color:#1F5C73;background:#E3EEF2;border-radius:5px;padding:2px 6px;margin-right:6px;text-decoration:none;vertical-align:.18em}
#doc a.xin{color:#1F5C73;text-decoration:underline dotted 1.5px;text-underline-offset:3px}
#doc [data-warn]::after{content:attr(data-warn);margin-left:10px;font:600 11px system-ui;color:#8A5A12;background:#FBEFD9;border-radius:5px;padding:1px 6px;vertical-align:.25em;white-space:nowrap}
#xpeek{position:fixed;z-index:64;width:470px;max-width:calc(100vw - 20px);background:#fff;border:1px solid #C9D9DF;border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.16);padding:10px 12px;font:13px/1.5 system-ui;display:none;color:#23272B}#xpeek.on{display:block}
#xpeek .k{font-size:11.5px;color:#5E656C;margin-bottom:4px}#xpeek .k b{color:#1F5C73}#xpeek .two{display:grid;grid-template-columns:1fr 1fr;gap:14px}#xpeek .two div,#xpeek .tx{font:13.5px/1.55 'Source Serif 4',Georgia,serif;max-height:200px;overflow:auto}
#xpeek .two [lang=grc],#xpeek .two [lang=el]{font-family:'GFS Didot','Source Serif 4',Georgia,serif}#xpeek mark{background:#FCE9B5}#xpeek .h{font-weight:600;margin-bottom:2px}#xpeek .two p{margin:0 0 .5em;white-space:pre-line}#xpeek .two p.hd{font-weight:700;margin-bottom:.15em}
#xpeek .act{display:flex;gap:14px;margin-top:7px}#xpeek .act button{border:0;background:none;padding:0;font:600 12px system-ui;color:#1F5C73;cursor:pointer}
#sbs{position:fixed;right:0;bottom:0;width:var(--sbx);z-index:22;display:none;border-left:1px solid #E3DED3;background:#FAF8F3}body.sbs #sbs{display:block}#sbs iframe{width:100%;height:100%;border:0;display:block}
#sbs .x{position:absolute;top:6px;right:10px;z-index:2;border:1px solid #DDD6C6;background:rgba(255,255,255,.9);border-radius:6px;font:12px system-ui;color:#3B434B;padding:2px 9px;cursor:pointer}
body.sbs #doc .rbody{margin-left:max(16px,calc((100vw - var(--sbx) - var(--col,36em) - 64px) / 2));margin-right:var(--sbx)}body.sbs #wside{display:none!important}
#chips button.off{opacity:.6}#chips .cv{font-size:9px;margin-left:4px;opacity:.6}#chmenu{position:fixed;z-index:40;display:none;min-width:210px;background:#fff;border:1px solid #E3DED3;border-radius:10px;box-shadow:0 8px 26px rgba(0,0,0,.14);padding:6px;font:13px system-ui}#chmenu.on{display:block}#chmenu .mh{font:600 11px system-ui;color:#8A9096;text-transform:uppercase;letter-spacing:.05em;padding:3px 8px 5px}#chmenu button{display:flex;align-items:center;gap:6px;width:100%;border:0;background:none;text-align:left;padding:6px 8px;border-radius:6px;font:13px system-ui;color:#23272B;cursor:pointer}#chmenu button:hover{background:#F1EEE6}#chmenu button i{width:14px;font-style:normal;color:#1F5C73}#chmenu label{display:flex;gap:6px;align-items:center;padding:6px 8px;border-top:1px solid #EEE9DE;margin-top:4px;color:#3B434B;cursor:pointer}
#cfloat{position:absolute;z-index:30;display:none;font:600 12.5px system-ui;background:#23272B;color:#fff;border:0;border-radius:7px;padding:4px 10px;cursor:pointer;box-shadow:0 3px 10px rgba(0,0,0,.25)}
#chips,#chmenu{display:none!important}   /* no margin or pop-up choices any more: the side panel or nothing */
</style></head><body>
<div id=bar><span id=lockbar><button type=button class=unl id=unlock title="Edit the text (⌥⌘E)"><svg width=14 height=14 viewBox="0 0 16 16" fill=none stroke=currentColor stroke-width=1.5 aria-hidden=true><rect x=3 y=7 width=10 height=7 rx=1.5></rect><path d="M5.5 7V5a2.5 2.5 0 0 1 4.8-1"></path></svg>Edit text</button></span>
<span id=editbar><button type=button class=done id=lockb title="Lock the text again (⌥⌘E)"><svg width=14 height=14 viewBox="0 0 16 16" fill=none stroke=currentColor stroke-width=1.5 aria-hidden=true><rect x=3 y=7 width=10 height=7 rx=1.5></rect><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2"></path></svg>Done</button><span class="seg rw" role=tablist aria-label="Edit or suggest"><button type=button role=tab data-m=edit title="Edit: your typing changes the text directly">Edit</button><button type=button role=tab data-m=suggest title="Suggest: your typing becomes suggestions others accept or reject">Suggest</button></span></span><span class=mh id=mh></span><button type=button class=aa id=aa aria-pressed=true title="Show or hide the formatting tools (⇧⌘T)">Aa</button><div id=fmt><select id=style title="Paragraph style (⌘⌥1, 2, 3 for headings, ⌘⌥0 for body text)" aria-label="Paragraph style">
<option value="" disabled hidden id=stnone>—</option><option value=p>Body text</option><option value=h1>Heading 1</option><option value=h2>Heading 2</option><option value=h3>Heading 3</option><option value=quote>Block quote</option><option value=ul>Bulleted list</option><option value=ol>Numbered list</option></select></div><div id=mdtools><button type=button class=b id=mdcite title="Insert a citation from the bibliography (⌥⌘C)">+ Citation</button><button type=button class=b id=mdnote title="Add a footnote at the cursor (⌥⌘F)">+ Note</button><button type=button class=b id=mdgrk title="Mark the selected words as Ancient Greek: [words]{lang=grc}">Greek</button><button type=button class=b id=mdref title="A cross-reference: the page of a heading or marked place, or a note’s number">Ref</button><span class=fdw><button type=button class=b id=mdfoldb aria-haspopup=menu aria-expanded=false title="What the file shows in full; the rest is folded to one line">Show ▾</button><span id=mdfoldm role=menu><label><input type=checkbox id=mdnum> Line numbers</label><button type=button id=mdgo role=menuitem>Go to line… <span>⌘L</span></button><span class=fh style="margin:4px 0">Shown in full (the rest folds to one line)</span><label><input type=checkbox data-k=cm> Comment threads</label><label><input type=checkbox data-k=fn> Note texts</label><label><input type=checkbox data-k=fm> Details (front matter)</label><label><input type=checkbox data-k=refs> Reference lists</label><span class=fh>Click a folded line for its menu; double-click opens it.</span></span></span><span class="fdw tidyw"><button type=button class=b id=mdtidyb aria-haspopup=menu aria-expanded=false title="Move the note texts, and how typed quotes and dashes are kept">Tidy ▾</button><span id=mdtidym class=mdmenu role=menu><button type=button data-w=para>Note texts under their paragraphs</button><button type=button data-w=end>All note texts at the end</button><span class=fh>One line per note, no blank lines between them.</span><label><input type=checkbox id=mdplain> Plain quotes and dashes</label><span class=fh>Curly quotes and – — typed or pasted here become " ' -- ---.</span></span></span></div>
<span class=sp></span><span class=st id=st></span><span class=st id=wc></span>
<button type=button class=eye id=eye aria-pressed=false title="Show or hide open suggestions (the view only)"><svg width=15 height=15 viewBox="0 0 16 16" fill=none stroke=currentColor stroke-width=1.4 aria-hidden=true><path d="M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z"></path><circle cx=8 cy=8 r=2></circle></svg><span>Suggestions shown</span></button>
<button type=button class=aa id=sbp aria-pressed=true title="Show or hide the side panel: notes, comments, suggestions (⌥⌘\)"></button><span class=seg id=vseg><button type=button data-v=text class=on>Text</button><button type=button data-v=md>Markdown</button></span>
</div>
<div id=fwc aria-live=polite></div><div id=stale><span>This chapter was changed elsewhere (another window, Sync, or the Markdown view).</span> <button type=button class=b id=keepmine style="display:none">Keep my words</button><button type=button class=b id=reload>Reload it</button></div><div id=merged role=status>Changes made elsewhere are saved with yours. <button type=button class=b id=showmerged>Show them</button></div><div id=bibmiss role=status></div>
<div id=cpop><div class=h>Comment on “<span id=cq></span>”</div><textarea id=ctext rows=4 placeholder="Your comment…"></textarea>
<label id=cauthl><input type=checkbox id=cauth> For the author (goes into the Word file sent to the author)</label>
<div class=r><span id=cmsg class=err></span><span class=sp></span><button type=button class=b id=cx>Cancel</button><button type=button class="b pri" id=cs>Add comment</button></div></div>
<button type=button id=cfloat>💬 Comment</button>
<div id=doc><p class=empty style="max-width:36em;margin:40px auto">Loading…</p></div>
<div id=mdwrap><p class=mdnote>The whole chapter file. Click a note mark or a comment’s yellow words to jump to it and back; a folded line opens with a click. Saved with Undo, like every edit.</p><textarea id=md spellcheck=true></textarea></div>
<div id=chips role=group aria-label="What the margin shows"></div><div id=toast></div><button type=button id=backb></button><div id=sugpop role=dialog aria-label=Suggestion></div>
<script src=/static/richedit.js></script><script src=/static/mdedit.js></script><script src=/static/bibedit.js></script><script src=/static/stages.js></script><script src=/static/details.js></script><script src=/static/xref.js></script><script src=/static/xpeek.js></script><script src=/static/tabled.js></script><script src=/static/ui.js></script>
<script>
const CFG={{CFG}};if(CFG.solo)document.addEventListener('DOMContentLoaded',()=>{const l=document.getElementById('cauthl');if(l)l.style.display='none'});
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const VQ=CFG.v?('v='+encodeURIComponent(CFG.v)):'';const A=u=>u+(VQ?(u.includes('?')?'&':'?')+VQ:'');
const el=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
async function post(u,d){const r=await fetch(A(u),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:CFG.token},d))});return r.json()}
if(window.BibEd)BibEd.config({v:CFG.v||'',token:CFG.token||''});
try{document.execCommand('defaultParagraphSeparator',false,'p')}catch(e){}
/* ---- the chapter as one document. Every block of the file is one element of the page: paragraphs, headings, block
   quotes, simple lists and notes are typed into directly; the title block, comment threads and Markdown the page does
   not draw (tables, code, …) are fixed pieces that open on a click. The page saves itself a moment after typing stops:
   it sends the blocks in order and the server rewrites only what changed (comment anchors follow the words). */
let LASTKEY='',D=null,ED=null,SIG='',BODY=null,KNOWN=new WeakSet(),GONE=new WeakSet(),SENT=[],ORIG=new WeakMap(),timer=null,saving=null,again=false,STALE=false;
function status(t,cls){const s=$('#st');s.textContent=t||'';s.className='st'+(cls?' '+cls:'')}
function toast(m,uid){const t=$('#toast');t.textContent=m;t.style.display='block';
 if(uid){const b=el('button',null,'Undo');b.onclick=async()=>{const j=await post('/undo/act',{id:uid});if(j.ok){if(document.body.classList.contains('mdmode')){location.reload();return}toast('Undone');await load()}else toast(j.error||'Could not undo')};t.append(b)}
 clearTimeout(toast.h);toast.h=setTimeout(()=>t.style.display='none',uid?9000:3500)}
const search=async q=>{const x=await fetch(A('/read/cite-search?q='+encodeURIComponent(q)));return ((await x.json()).hits||[]).map(h=>Object.assign(h,h.lib?{adopt:async()=>{const j=await post('/bib/adopt',{key:h.key,lib:h.libpath});return j.ok}}:{}))};
const WHOLE=/^\{(--|\+\+)(#{1,6})([ \t]+)([^\n{}]*?)\1\}((?:[ \t]*\{>>[^\n]*?<<\})*)$/;
function inner(b){if(b.kind==='heading'){const m=/^(#{1,6})(\s+)([\s\S]*?)(\s*\{(?:[#.][^}]*|[\w-]+=[^}]*|-)\})?$/.exec(b.md);return m?{lv:m[1].length,sp:m[2],md:m[3],suf:m[4]||''}:null}
 if(b.kind==='note'){const m=/^\[\^([^\]\s]+)\]:([ \t]*)([\s\S]*)$/.exec(b.md);return m&&!/\n/.test(m[3])?{key:m[1],sp:m[2],md:m[3]}:null}return null}
// a list, with the lists inside its items: each list keeps how far it is set in (data-ind) and its marker, so it is
// given back as it was written. A line after a line break (\\) stays in its item. null: something else is in there
const LIST=/^( *)([-*+]|\d+[.)])( +)(.*)$/,isList=n=>n.nodeType===1&&(n.tagName==='UL'||n.tagName==='OL');
function listEl(md){const st=[];let root=null,last=null;
 const open=(ind,mk)=>{const ord=/\d/.test(mk),e=el(ord?'ol':'ul');e.dataset.ind=ind;e.dataset.mk=ord?mk.replace(/\d+/,''):mk;if(ord)e.start=parseInt(mk);return e};
 for(const l of md.split('\n')){const m=LIST.exec(l);
  if(!m){const pad=last&&/(\\| {2,})$/.test(last.md)?' '.repeat(last.at):null;if(pad===null||!l.startsWith(pad)||!l.slice(pad.length).trim())return null;last.md+='\n'+l.slice(pad.length);continue}
  const n=m[1].length;while(st.length&&st[st.length-1].n>n)st.pop();const top=st[st.length-1];let L;
  if(top&&top.n===n)L=top.L;
  else{if(top?n<top.at:root)return null;L=open(m[1],m[2]);if(top)last.li.append(L);else root=L}
  const num=/\d/.test(m[2])?parseInt(m[2]):null;if((num!==null)!==(L.tagName==='OL'))return null;
  if(num!==null&&L.children.length===1&&num===L.start)L.dataset.same='1';   // 1. 1. 1.: every item numbered alike
  const li=el('li');if(m[3]!==' ')li.dataset.sp=m[3];L.append(li);const at=n+m[2].length+m[3].length;
  if(top&&top.L===L)top.at=at;else st.push({n,L,at});last={li,md:m[4],at};(root._all=root._all||[]).push(last)}
 if(!root||!root._all.every(x=>RichEd.roundTrips(x.md)))return null;
 root._all.forEach(x=>{const d=el('span');ED.draw(x.md,d);x.li.prepend(...d.childNodes)});delete root._all;return root}
function liMd(li){if(![...li.children].some(isList))return ED.mdOf(li);const c=li.cloneNode(true);[...c.children].filter(isList).forEach(x=>x.remove());return ED.mdOf(c).replace(/\s+$/,'')}
function listMd(e,ind){const out=[];let k=e.start||1,least=ind.length+2;
 const inner=x=>{const own=x.dataset.ind;out.push(listMd(x,own!=null&&own.length>=least?own:ind+'    '))};
 [...e.children].forEach(x=>{if(isList(x)){inner(x);return}if(x.tagName!=='LI')return;
  const mk=(e.tagName==='OL'?(e.dataset.same?k:k++)+(e.dataset.mk||'.'):(e.dataset.mk||'-'))+(x.dataset.sp||' ');least=ind.length+mk.length;
  out.push(ind+mk+liMd(x).replace(/\n/g,'\n'+' '.repeat(least)));[...x.children].filter(isList).forEach(inner)});return out.join('\n')}
// Tab sets the item at the caret (with what is under it) one step in, under the item before it; Shift-Tab one step out
function liMove(li,out){const L=li.parentNode;const s=getSelection(),r=s.rangeCount?s.getRangeAt(0):null,keep=r&&[r.startContainer,r.startOffset,r.endContainer,r.endOffset];
 if(!out){const p=li.previousElementSibling;if(!p||p.tagName!=='LI')return;let U=[...p.children].filter(isList).pop();if(!U){U=el(L.tagName.toLowerCase());if(L.dataset.mk)U.dataset.mk=L.dataset.mk;p.append(U)}U.append(li)}
 else{const up=L.parentNode;if(!up||up.tagName!=='LI')return;const rest=[];while(li.nextElementSibling)rest.push(li.parentNode.removeChild(li.nextElementSibling));
  if(rest.length){let U=[...li.children].filter(isList).pop();if(!U){U=el(L.tagName.toLowerCase());if(L.dataset.mk)U.dataset.mk=L.dataset.mk;li.append(U)}U.append(...rest)}
  up.after(li);if(!L.children.length)L.remove()}
 if(keep)try{s.setBaseAndExtent(...keep)}catch(e){}dirty();syncStyle();relayout()}
function make(b){
 if(b.kind==='hidden')return null;
 if(b.kind==='comment')return commentMark(b);
 if(b.kind==='front')return front(b);
 let e=null;
 if(['para','heading','source'].includes(b.kind)&&WHOLE.test(b.md)){const m=WHOLE.exec(b.md),t='{'+m[1]+m[4]+m[1]+'}'+m[5];   // a whole heading suggested away (or in): the heading, its words in red (green)
  if(RichEd.roundTrips(t)){e=el('h'+Math.min(m[2].length,4));e.dataset.lv=m[2].length;e.dataset.sp=m[3];e.dataset.whole='1';ED.draw(t,e)}}
 else if(b.kind==='para'&&!/\n\s*\n/.test(b.md)){e=el('p');ED.draw(b.md,e)}
 else if(b.kind==='heading'){const h=inner(b);if(h&&RichEd.roundTrips(h.md)){e=el('h'+Math.min(h.lv,4));e.dataset.lv=h.lv;e.dataset.sp=h.sp;if(h.suf)e.dataset.suf=h.suf;ED.draw(h.md,e)}}
 else if(b.kind==='note'||(b.kind==='source'&&b.what==='notes'))e=noteBlock(b);
 else if(b.kind==='source'&&b.bib)return bibph(b);
 else if(b.kind==='source'&&b.what==='quote'&&/^> /.test(b.md)&&!/\n/.test(b.md)){const t=b.md.slice(2);if(RichEd.roundTrips(t)){e=el('blockquote');ED.draw(t,e)}}
 // a quotation of several paragraphs (and line breaks): a paragraph each inside the quotation, typed into like any other
 else if(b.kind==='source'&&b.what==='quote'&&b.md.split('\n').every(l=>/^>/.test(l))){
  // each paragraph keeps how its lines begin, "> " or ">", so it is saved as it was written
  const ps=b.md.split('\n>\n').map(x=>{const L=x.split('\n'),pf=/^> /.test(L[0])?'> ':'>';return L.every(l=>l.startsWith(pf)&&!(pf==='>'&&/^> /.test(l)))?{pf,t:L.map(l=>l.slice(pf.length)).join('\n')}:null});
  if(ps.every(x=>x&&x.t&&RichEd.roundTrips(x.t))){e=el('blockquote');e.className='mq';ps.forEach(x=>{const p=el('p');p.dataset.pf=x.pf;ED.draw(x.t,p);e.append(p)})}}
 else if(b.kind==='source'&&b.what==='list'&&(b.inlist||!/^ /.test(b.md))){e=listEl(b.md);if(e&&e.dataset.ind)e.style.marginLeft=(1.6*Math.max(1,Math.round(e.dataset.ind.length/4)))+'em'}   // set in: it goes on from the list before it
 if(e&&toMd(e).replace(/\\\]/g,']')!==b.md.replace(/\\\]/g,']'))e=null;   // anything the page cannot give back exactly stays as Markdown text (\] and ] count as the same)
 if(!e)return source(b);
 e.dataset.n=b.n;e.dataset.sig=b.sig;KNOWN.add(e);ORIG.set(e,b.md);return e}
// a block of footnote texts: one note, or several one after another. A note the editor can give back exactly is typed
// into; one it cannot (several paragraphs, unusual Markdown) is drawn as it reads and opens as Markdown on a click.
const DEFRE=/^\[\^([^\]\s]+)\]:([ \t]*)(.*)$/;
function noteBlock(b){const L=b.md.split('\n'),defs=[];for(const l of L){const m=DEFRE.exec(l);if(m)defs.push({key:m[1],sp:m[2],md:m[3],raw:l});else if(defs.length){defs[defs.length-1].md+='\n'+l;defs[defs.length-1].raw+='\n'+l}else return null}
 if(!defs.length)return null;const one=d=>{if(!/\n/.test(d.md)&&RichEd.roundTrips(d.md)){const n=el('div','fnote');n.dataset.key=d.key;n.dataset.sp=d.sp;ED.draw(d.md,n);return n}return roNote(d)};
 if(defs.length===1&&b.kind==='note')return one(defs[0]);const g=el('div','fgrp');defs.forEach(d=>g.append(one(d)));return g}
function roNote(d){const n=el('div','fnote ro');n.contentEditable='false';n.dataset.key=d.key;n._md=d.raw;n.title='This note has more than one paragraph or special Markdown: click to edit it as Markdown';
 const draw=()=>{n.innerHTML='';const m=DEFRE.exec(n._md.split('\n')[0]);const body=(m?m[3]:'')+'\n'+n._md.split('\n').slice(1).join('\n');ED.draw(body.replace(/\s*\n\s*/g,' ').trim(),n)};draw();
 n.addEventListener('click',e=>{if(n.classList.contains('open')||e.target.closest('.rfn'))return;const r=n.getBoundingClientRect();if(document.body.classList.contains('wfm')&&e.clientY-r.top<17)return;
  e.stopPropagation();n.classList.add('open');n.innerHTML='';const t=el('textarea');t.value=n._md;t.style.cssText='width:100%;box-sizing:border-box;font:12.5px/1.5 ui-monospace,Menlo,monospace;min-height:120px;border:1px solid #9CC0CD;border-radius:6px;padding:6px';
  const ok=el('button',null,'Done');ok.type='button';ok.style.cssText='margin-top:4px;font:12px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:6px;padding:2px 10px;cursor:pointer';n.append(t,ok);t.focus();layout();
  t.oninput=e2=>{e2.stopPropagation();n._md=t.value.replace(/\s+$/,'');dirty()};t.onkeydown=e2=>{e2.stopPropagation();if(e2.key==='Escape'||(e2.key==='Enter'&&(e2.metaKey||e2.ctrlKey))){e2.preventDefault();ok.click()}};
  ok.onclick=e2=>{e2.stopPropagation();n.classList.remove('open');draw();numberNotes();dirty()}});return n}
function fixed(b,cls){const w=el('div','wfix '+cls);w.contentEditable='false';w.dataset.n=b.n;w.dataset.sig=b.sig;KNOWN.add(w);ORIG.set(w,b.md);return w}
function editRaw(w,b,draw){w.classList.add('open');w.innerHTML='';const t=el('textarea');t.value=w._md!=null?w._md:b.md;t.spellcheck=true;w.append(t);
 const r=el('div','r');const ok=el('button',null,'Done');ok.type='button';r.append(ok);w.append(r);t.style.height=Math.min(560,Math.max(110,t.scrollHeight+6))+'px';t.focus();
 t.oninput=()=>{w._md=t.value.replace(/\s+$/,'');dirty()};t.onkeydown=e=>{e.stopPropagation();if(e.key==='Escape'||(e.key==='Enter'&&(e.metaKey||e.ctrlKey))){e.preventDefault();ok.click()}};
 ok.onclick=e=>{e.stopPropagation();w.classList.remove('open');w.innerHTML='';draw()}}
function front(b){const w=fixed(b,'front');const draw=()=>{const y=w._md!=null?w._md:b.md;const st=(STAGES||[]).find(x=>x.id===(((/^status:\s*["']?([\w-]+)/m).exec(y)||[])[1]||''));
  w.append(Details.summaryCard(y.replace(/^---\n?|\n?---\s*$/g,''),{stage:st,onDetails:f=>openDetails(f),onYaml:()=>{if(!w.classList.contains('open')){w.innerHTML='';editRaw(w,b,draw)}}}))};
 w._draw=()=>{w.classList.remove('open');w.innerHTML='';draw()};
 draw();w.classList.toggle('bare',!!w.querySelector('.dt-row.bare')&&!w.querySelector('.dt-ab,.dt-pv'));w.title='The chapter’s details: click to edit them';w.onclick=e=>{if(!w.classList.contains('open')&&!e.target.closest('button'))openDetails()};return w}
// the chapter's details window (the same one as on the Details page); what was typed is saved first, the text reloads after
let STAGES=null;fetch(A('/stages')).then(r=>r.json()).then(j=>{STAGES=j.stages||[];const f=BODY&&BODY.querySelector('.wfix.front');if(f&&!f.classList.contains('open')){const b=D.blocks.find(x=>x.kind==='front');if(b){const n=front(b);f.replaceWith(n)}}}).catch(()=>{});
async function openDetails(focus){if(!(await save()))return;Details.config({v:CFG.v||'',token:CFG.token});Details.chapter(CFG.chapter,{focus:typeof focus==='string'?focus:'',onSaved:()=>{load();try{parent.refreshShell&&parent.refreshShell()}catch(e){}}})}
// where a reference list is printed (an empty ::: {#refs…} block): what it will list, and a way to see it
function bibph(b){const w=fixed(b,'bibph');const x=b.bib;w._b=b;
 const draw=()=>{w.innerHTML='';const what=x.kind==='keyword'?'The works cited in this chapter with the keyword “'+x.keyword+'”':x.kind==='rest'?'Every other work cited in this chapter':'Every work cited in this chapter';
  const i=el('span','bi','📚'),d=el('div'),t=el('b',null,what),n=el('span','bn',x.count?x.count+(x.count===1?' entry':' entries'):'none yet');
  const h=el('div','bh');h.append(x.count||x.kind!=='keyword'?'The list is made when the Word file or PDF is built. ':'With nothing to list, this section and its heading are left out. ');
  const a=el('a',null,'See the list in Read →');a.onclick=e=>{e.preventDefault();e.stopPropagation();seeBib(w)};const m=el('a',null,'Edit as Markdown');m.onclick=e=>{e.preventDefault();e.stopPropagation();editRaw(w,b,draw)};
  const c=el('a',null,'Change what is listed…');c.onclick=e=>{e.preventDefault();e.stopPropagation();bibChooser(w)};
  h.append(a,' · ',c,' · ',m);d.append(t,n,h);w.append(i,d)};
 w._draw=()=>{w.classList.remove('open');draw()};
 draw();w.title='Where the reference list is printed';return w}
// no reference-list block in the chapter: pandoc lists every cited work at the end. A card says so, under the
// Bibliography heading (or at the end), and offers lists by keyword instead.
function autoBib(){const I=D.bibinfo;if(!I||I.lists||!I.cited)return;
 const w=el('div','wfix bibph auto');w.contentEditable='false';
 const draw=()=>{w.innerHTML='';const d=el('div');const t=el('b',null,'Every work cited in this chapter, in one list');const n=el('span','bn',I.cited+(I.cited===1?' entry':' entries'));
  const h=el('div','bh');h.append('Listed here automatically when the Word file or PDF is made. ');
  const a=el('a',null,'See the list in Read →');a.onclick=e=>{e.preventDefault();e.stopPropagation();seeBib(w)};
  const c=el('a',null,'Separate lists by keyword…');c.onclick=e=>{e.preventDefault();e.stopPropagation();bibChooser(w)};
  h.append(a,' · ',c);d.append(t,n,h);w.append(el('span','bi','📚'),d)};draw();w._redraw=draw;
 const hs=[...BODY.children].filter(e=>/^H[1-6]$/.test(e.tagName)&&BIBH.test(e.textContent.trim()));const hd=hs[hs.length-1];
 if(hd)hd.after(w);else{const nh=BODY.querySelector(':scope>.notes-h');if(nh)nh.before(w);else BODY.append(w)}}
const BIBH=/^(bibliography|references|works cited|literature|sources)$/i;
// what the reference list shows: every cited work in one list, or one list for a keyword and one for everything else
function bibChooser(w){if(w.querySelector('.bch'))return;const I=D.bibinfo||{keywords:[],cited:0};
 const lists=[...BODY.querySelectorAll(':scope>.bibph:not(.auto)')];const kwCard=lists.find(x=>x._b&&x._b.bib&&x._b.bib.kind==='keyword');
 const split=!!kwCard;const cur=split?kwCard._b.bib.keyword:(I.keywords[0]||[''])[0];
 const p=el('div','bch');const nm=(k)=>k?k.charAt(0).toUpperCase()+k.slice(1)+(/s$/.test(k)?'':' Sources'):'';
 p.innerHTML='<div class=bq>What the reference list shows</div><label><input type=radio name=bm value=all> Every work cited in this chapter, in one list</label>'+
  '<label><input type=radio name=bm value=kw> Two lists: works with a keyword first, then everything else</label>'+
  '<div class=bkw><label>Keyword <select></select></label><label>First heading <input class=h1></label><label>Second heading <input class=h2></label></div>'+
  '<p class=bx>Keywords come from the <code>keywords</code> field of each entry in the .bib (Zotero tags arrive there). A list with nothing in it is left out together with its heading.</p>'+
  '<div class=br><span class=err></span><span class=sp></span><button type=button class=no>Cancel</button><button type=button class=ok>Apply</button></div>';
 const sel=p.querySelector('select');(I.keywords||[]).forEach(([k,n,t])=>{const o=el('option',null,k+' — '+n+' cited here, '+t+' in the .bib');o.value=k;sel.append(o)});
 if(!I.keywords.length){const o=el('option',null,'no entry in the .bib has keywords yet');o.value='';sel.append(o);sel.disabled=true}
 sel.value=cur||sel.value;const h1=p.querySelector('.h1'),h2=p.querySelector('.h2');
 const prevH=c=>{let h=c&&c.previousElementSibling;while(h&&h.classList.contains('cmk'))h=h.previousElementSibling;return h&&/^H[1-6]$/.test(h.tagName)?h:null};
 h1.value=split&&prevH(kwCard)?prevH(kwCard).textContent.trim():nm(sel.value);const restCard=lists.find(x=>x._b&&x._b.bib&&x._b.bib.kind==='rest');
 h2.value=restCard&&prevH(restCard)?prevH(restCard).textContent.trim():(sel.value==='primary'?'Secondary Sources':'Other Works');
 sel.onchange=()=>{h1.value=nm(sel.value);if(!restCard)h2.value=sel.value==='primary'?'Secondary Sources':'Other Works'};
 const radios=[...p.querySelectorAll('input[type=radio]')];radios[split?1:0].checked=true;const sync=()=>p.querySelector('.bkw').style.display=radios[1].checked?'':'none';radios.forEach(r=>r.onchange=sync);sync();
 p.querySelectorAll('input,select').forEach(x=>{x.addEventListener('keydown',e=>e.stopPropagation());x.addEventListener('input',e=>e.stopPropagation())});
 p.addEventListener('mousedown',e=>e.stopPropagation());p.addEventListener('click',e=>e.stopPropagation());
 p.querySelector('.no').onclick=()=>{p.remove();layout()};
 p.querySelector('.ok').onclick=async()=>{const kw=radios[1].checked;if(kw&&!sel.value){p.querySelector('.err').textContent='No keyword to use';return}
  const src=md=>{const x=el('div','wfix src');x.contentEditable='false';x._new=true;x._md=md;return x};
  // the main heading the lists go under, and its level
  let main=[...BODY.children].filter(e=>/^H[1-6]$/.test(e.tagName)&&BIBH.test(e.textContent.trim())).pop();
  const lv=main?+(main.dataset.lv||main.tagName[1]):1;const sub='#'.repeat(Math.min(6,lv+1))+' ';const suf=main&&main.dataset.suf?main.dataset.suf:' {.unnumbered}';
  // take out what is there now: the list blocks and the headings right above them
  lists.forEach(c=>{const h=prevH(c);if(h&&h!==main)h.remove();c.remove()});w.isConnected&&w.classList.contains('auto')&&w.remove();
  const add=[];if(!main){add.push(src('# Bibliography {.unnumbered}'))}
  if(kw){const id=sel.value.replace(/[^\w-]+/g,'-');add.push(src(sub+(h1.value.trim()||nm(sel.value))+suf),src('::: {#refs_'+id+'}\n:::'),src(sub+(h2.value.trim()||'Other Works')+suf),src('::: {#refs_'+(sel.value==='primary'?'secondary':'other')+' .rest}\n:::'))}
  else add.push(src('::: {#refs}\n:::'));
  let at=main;if(at){add.forEach(x=>{at.after(x);at=x})}else{const nh=BODY.querySelector(':scope>.notes-h');add.forEach(x=>nh?nh.before(x):BODY.append(x))}
  if(!(await save()))return;await load();toast(kw?'Two reference lists: “'+sel.value+'” first, then the rest':'One reference list of every cited work')};
 w.append(p);layout()}
async function seeBib(w){let h=w.previousElementSibling;while(h&&!/^H[1-6]$/.test(h.tagName))h=h.previousElementSibling;
 window._goto=h?{key:MDEd.keyOf(h.textContent,false),top:BARH()}:null;await window.__flush();rwSwitch('review')}
function source(b){const w=fixed(b,'src');
 // a quotation the editor cannot type into (several paragraphs, line breaks): typeset as on the page; a click opens its Markdown
 const quote=md=>{if(b.what!=='quote'||!/^>/.test(md))return null;const lines=md.split('\n');if(!lines.every(l=>/^>/.test(l)))return null;
  const q=el('blockquote');lines.map(l=>l.replace(/^> ?/,'')).join('\n').split(/\n[ \t]*\n/).forEach(par=>{const p=el('p');
   par.split('\n').forEach((ln,i,all)=>{const hard=/\\$|  $/.test(ln);const s=el('span');ED.draw(ln.replace(/\\$/,'').trim(),s);p.append(s);if(i<all.length-1)p.append(hard?el('br'):document.createTextNode(' '))});q.append(p)});
  // a line ending in \ or two spaces is a line break; any other line ending is a space
  return q};
 if(b.what==='rule'){w.classList.add('rule');w.append(el('hr'));w.title='A rule: click for Remove';w.onclick=e=>{e.stopPropagation();rulePop(w)};return w}
 if(b.what==='comment'){w.className='wfix hcm';const k=el('span','rraw rcmt');k.dataset.raw=b.md;k.textContent=RichEd.dashes(cmtText(k)).replace(/\s+/g,' ');k.title='A comment in the file, not printed: click to read it';w.append(k);return w}
 const draw=()=>{const md=w._md!=null?w._md:b.md;let q=null;try{q=quote(md)}catch(e){q=null}
  w.classList.toggle('qv',!!q);if(q){w.append(q);return}
  // a pipe table: edited as a table (tabled.js); its bar's Markdown button opens the text as before
  w.classList.remove('tv');w._tab=null;
  if(b.what==='table'&&window.TabEd&&TabEd.parse(md)){w.classList.add('tv');w._tab=TabEd.mount(w,md,{draw:(m,e)=>ED.draw(m,e),mdOf:e=>ED.mdOf(e),
   onChange:(m,step)=>{w._md=m;if(step)histStep(dirty);else dirty()},onRemove:()=>tableCut(w),onMarkdown:()=>{w.classList.remove('tv');w.innerHTML='';editRaw(w,b,draw)},locked:()=>document.body.classList.contains('locked')||RO});return}
  // the opening or closing line of a ::: block whose text is typed in between
  w.classList.remove('pv');w.classList.toggle('fence',/^:{3,}[^\n]*$/.test(md));if(w.classList.contains('fence')){w.textContent=/^:+\s*$/.test(md)?'End of block':'Block '+md.replace(/^:+\s*|\s*:*$/g,'').replace(/^\{|\}$/g,'');return}
  w.classList.toggle('toc',TOCB.test(md));if(w.classList.contains('toc')){w.classList.add('pv');w._heads=null;tocDraw(w,md);return}
  if(b.what!=='notes'){w.classList.add('pv');shown(md,h=>{if(w.classList.contains('open')||(w._md!=null?w._md:b.md)!==md)return;w.innerHTML='';
   if(h){const d=el('div','pvb');d.append(h);w.append(d);w.title='Shown as it prints: click to edit its Markdown'}else{w.classList.remove('pv');raw(md)}relayout()});if(!w.firstChild)w.append(el('span','empty',md.replace(/\s+/g,' ').slice(0,300)));return}
  raw(md)};
 const raw=md=>{
  w.append(el('span','lab',{list:'List',table:'Table',div:'Block',code:'Code',html:'HTML',math:'Formula',figure:'Picture',terms:'Definitions',notes:'Notes',quote:'Quotation'}[b.what]||'Markdown'),document.createTextNode(md))};
 w._draw=()=>{w.classList.remove('open','qv','fence');w.innerHTML='';draw()};
 draw();if(w.classList.contains('tv')){w.onclick=e=>e.stopPropagation();return w}if(!w.title)w.title=b.what==='quote'?'A quotation of several paragraphs: click to edit it as Markdown':'Kept as Markdown text: click to edit';w.onclick=e=>{const a=e.target.closest('a[href]');if(a)e.preventDefault();
  if(a&&w.classList.contains('toc')){const h=xrLocal(a.getAttribute('href'));if(h){scrollTo({top:Math.max(0,scrollY+h.getBoundingClientRect().top-BARH()-18),behavior:'smooth'});return}}
  if(!w.classList.contains('open')){w.classList.remove('qv','fence');editRaw(w,b,draw)}};return w}
// ::: {#contents}: the contents list as it prints, made from the headings on the page (contents.lua) and made again when one changes
const TOCB=/^:{3,}[ \t]*\{[^}\n]*#contents(?![\w-])[^}\n]*\}/;let TOCT=0;
function tocDraw(w,md){setTimeout(()=>{if(!w.isConnected||w.classList.contains('open')||(w._md!=null?w._md:ORIG.get(w)||md)!==md)return;
 const hs=[...BODY.children].filter(e=>/^H[1-6]$/.test(e.tagName)).map(toMd).join('\n\n');if(w._heads===hs)return;w._heads=hs;
 shown(md+'\n\n'+hs,h=>{if(w.classList.contains('open')||w._heads!==hs)return;w.innerHTML='';if(h){const d=el('div','pvb');d.append(h);w.append(d)}else w.append(el('span','empty','Contents: made from the headings'));
  w.title='The contents, made from the headings. Click a line to go there; click beside it to edit what is added to the list';relayout()})},0)}
function tocSync(){clearTimeout(TOCT);TOCT=setTimeout(()=>{if(BODY)BODY.querySelectorAll('.wfix.toc').forEach(w=>tocDraw(w,w._md!=null?w._md:ORIG.get(w)))},700)}
// how blocks read that cannot be typed into: asked from the app together, once each (render_blocks)
const SHOWN=new Map();let SHQ=[];
function shown(md,f){if(SHOWN.has(md)){f(shownEl(SHOWN.get(md)));return}SHQ.push([md,f]);if(SHQ.length===1)setTimeout(async()=>{const Q=SHQ;SHQ=[];const it=[...new Set(Q.map(x=>x[0]))];let j=null;
 try{j=await post('/write/render',{chapter:CFG.chapter,items:JSON.stringify(it)})}catch(e){}if(j&&j.ok)it.forEach((m,i)=>SHOWN.set(m,j.html[i]));Q.forEach(([m,g])=>g(shownEl(SHOWN.get(m)||'')))},0)}
function shownEl(h){const d=new DOMParser().parseFromString(h||'','text/html');d.querySelectorAll('script,iframe,object,embed,form,style,link').forEach(x=>x.remove());
 d.querySelectorAll('*').forEach(x=>[...x.attributes].forEach(a=>{if(/^on/i.test(a.name)||a.name==='id'||/^\s*javascript:/i.test(a.value))x.removeAttribute(a.name)}));
 if(!d.body.textContent.trim()&&!d.body.querySelector('img,hr,table'))return null;const f=document.createDocumentFragment();f.append(...d.body.childNodes);return f}
// $…$ in the text, set as a formula
function mathDraw(){BODY.querySelectorAll('.rmath').forEach(k=>{if(k._m)return;k._m=1;shown(k.dataset.raw,h=>{const p=h&&h.querySelector('math');if(p){k.innerHTML='';k.append(p)}})})}
function rulePop(w){if(document.body.classList.contains('locked'))return;const p=$('#sugpop');p.innerHTML='';w.classList.add('on');const r=el('div','r'),x=el('button',null,'Remove rule');x.type='button';x.onclick=()=>{p.style.display='none';w.remove();dirty();relayout()};r.append(x);p.append(r);popAt(p,w,()=>w.classList.remove('on'))}
function popAt(p,k,off){const q=k.getBoundingClientRect();p.style.display='block';p.style.left=Math.max(8,Math.min(q.left+scrollX,innerWidth-p.offsetWidth-12))+'px';p.style.top=(q.bottom+scrollY+6)+'px';
 const h=e=>{if(!p.contains(e.target)&&!k.contains(e.target)){off();document.removeEventListener('mousedown',h,true)}};document.addEventListener('mousedown',h,true)}
function commentMark(b){const w=fixed(b,'cmk'+(b.c&&b.c.resolved?' resd':''));const c=b.c||{};const bt=el('button','cmb'+(c.resolved?' res':''),'');bt.type='button';bt.setAttribute('aria-label','Comment'+(c.replies?' and '+c.replies+(c.replies>1?' replies':' reply'):''));if(c.replies)bt.dataset.n=1+c.replies;
 bt.title=(c.who||'Comment')+': '+(c.text||'');bt.onclick=e=>{e.stopPropagation();const on=!w.classList.contains('pop');closeCards();if(on){w.classList.add('pop');cardOn(w,true)}};w._b=b;w.append(bt,card(b,w));return w}
// the thread as a card, as in Read: who and what; clicked, the whole thread with Reply, Resolve and Open in Read
function card(b,w){const c=b.c||{};const d=el('div','cc'+(c.resolved?' res':''));const E=c.entries||[];
 const head=(x,first)=>{const h=el('div','who');h.append(el('b',null,x.who||'Comment'),el('i',null,x.when||''),el('span','sp'));
  if(first){if(c.author)h.append(el('span','tag','for the author'));if(c.resolved)h.append(el('span','tag','resolved'))}return h};
 if(E.length){d.append(head(E[0],true),el('div','tx',RichEd.dashes(E[0].text)));E.slice(1).forEach(x=>{const r=el('div','rp');r.append(head(x),el('div','tx',RichEd.dashes(x.text)));d.append(r)});
  if(E.length>1)d.append(el('div','nrep',(E.length-1)+(E.length>2?' replies':' reply')))}
 else d.append(head({who:c.who},true),el('div','tx',RichEd.dashes(c.text)));
 const act=el('div','act'),err=el('span','err');const lk=(t,f)=>{const x=el('span',null,t);x.onclick=e=>{e.stopPropagation();f()};return x};
 const run=async(action,extra)=>{err.textContent='';if(!(await save()))return;const j=await post('/read/comment',Object.assign({chapter:CFG.chapter,idx:b.idx,sig:c.csig,action},extra||{}));
  if(!j.ok){err.textContent=j.error||'Not saved';return}await load();toast(action==='reply'?'Reply added':action==='resolve'?'Resolved':action==='delete'?'Comment deleted':'Reopened',j.undo)};
 act.append(lk('Reply',()=>{if(d.querySelector('textarea'))return;const ta=el('textarea');ta.placeholder='Reply… (⌘↩ sends)';const r=el('div','act');r.style.display='flex';
   r.append(el('span','sp'),lk('Cancel',()=>{ta.remove();r.remove();layout()}),lk('Send',()=>{const t=ta.value.trim();if(!t){ta.focus();return}run('reply',{text:t})}));
   ta.onkeydown=e=>{e.stopPropagation();if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();r.lastChild.click()}else if(e.key==='Escape'){e.preventDefault();r.children[1].click()}};
   ta.oninput=e=>e.stopPropagation();act.after(ta,r);ta.focus();layout()}),
  lk(c.resolved?'Reopen':'Resolve',()=>run(c.resolved?'unresolve':'resolve')),
  lk('Open in Read',()=>{location.href=A('/read/'+encodeURIComponent(CFG.chapter)+'?c='+b.idx)}),el('span','sp'),err,
  Object.assign(lk('Delete',async()=>{if(await ask('Delete this comment thread, with its replies? You can undo it right afterwards, or from Saved versions.','Delete'))run('delete')}),{className:'del2'}));
 d.append(act);d.addEventListener('mousedown',e=>{if(!e.target.closest('textarea'))e.preventDefault()});
 d.onclick=e=>{e.stopPropagation();if(!d.classList.contains('on')){closeCards(w);cardOn(w,true)}};return d}
function cardOn(w,on){const d=w.querySelector('.cc');if(!d)return;d.classList.toggle('on',on);CMON=on?w:(CMON===w?null:CMON);paintAnchors();layout()}
function closeCards(except){$$('.cmk').forEach(w=>{if(w===except)return;w.classList.remove('pop');const d=w.querySelector('.cc');if(d&&d.classList.contains('on')){d.classList.remove('on');const t=d.querySelector('textarea');if(t){t.nextSibling&&t.nextSibling.remove();t.remove()}}});if(CMON!==except)CMON=null;paintAnchors();layout()}
let CMON=null;
// the words a comment is on, found in its paragraph (as Read underlines them)
function hostOf(w){const c=(w._b&&w._b.c)||{};return (c.note&&BODY.querySelector('.fnote[data-key="'+CSS.escape(c.note)+'"]'))||(w._para&&w._para.isConnected?w._para:w._host)}
function anchorOf(w){const c=(w._b&&w._b.c)||{};const host=hostOf(w);if(!c.anchor||!host||!host.isConnected)return null;
 const norm1=t=>t.replace(/[\u2018\u2019]/g,"'").replace(/[\u201C\u201D]/g,'"').replace(/\s/g,' ').replace(/[\ud800-\udfff]/g,'?'),norm=t=>norm1(t).replace(/ +/g,' ');
 const nodes=[],tw=document.createTreeWalker(host,NodeFilter.SHOW_TEXT,{acceptNode:n=>n.parentElement.closest('.rfn,.rci')?NodeFilter.FILTER_REJECT:NodeFilter.FILTER_ACCEPT});let n,all='';
 while((n=tw.nextNode())){nodes.push([n,all.length]);all+=n.nodeValue}
 // one space for several (a citation between two spaces is left out); map: where each letter of hay is in all
 let hay='';const map=[];[...norm1(all)].forEach((c,i)=>{if(c===' '&&hay.endsWith(' '))return;hay+=c;map.push(i)});let q=norm(c.anchor.replace(/\[\^[^\]]*\]|\[@[^\]]*\]/g,'').replace(/\.\.\.|…/g,'\u0000')).trim();
 let parts=q.split('\u0000').map(x=>x.trim()).filter(Boolean);if(!parts.length)return null;
 let a=hay.indexOf(parts[0]);if(a>=0&&c.occ>1){const lo=hay.toLowerCase(),p0=parts[0].toLowerCase();let k=lo.indexOf(p0);for(let o=1;o<c.occ&&k>=0;o++){const k2=lo.indexOf(p0,k+1);if(k2<0)break;k=k2}if(k>=0)a=k}
 if(a<0&&parts[0].length>24)a=hay.indexOf(parts[0].slice(0,24));if(a<0)return null;
 let z=a+parts[0].length;if(parts.length>1){const k=hay.indexOf(parts[parts.length-1],z);if(k>=0)z=k+parts[parts.length-1].length}
 const at=i=>{for(let j=nodes.length-1;j>=0;j--)if(nodes[j][1]<=i)return [nodes[j][0],Math.min(i-nodes[j][1],nodes[j][0].nodeValue.length)];return null};
 const s=at(map[a]),e=at(map[z-1]+1);if(!s||!e)return null;const r=document.createRange();try{r.setStart(s[0],s[1]);r.setEnd(e[0],e[1])}catch(x){return null}return r}
function paintAnchors(){if(!window.CSS||!CSS.highlights||!window.Highlight||!BODY)return;const on=[],off=[];
 if(!document.body.classList.contains('wch'))$$('#doc .cmk').forEach(w=>{const c=(w._b&&w._b.c)||{};const r=anchorOf(w);w._r=r;if(!r||(c.resolved&&w!==CMON))return;(w===CMON?on:off).push(r)});   // a resolved thread keeps its place (bubble, card), lit only while open
 CSS.highlights.set('vecm',new Highlight(...off));CSS.highlights.set('vecmon',new Highlight(...on))}
// ---- a block element back into its Markdown
// words typed in a quotation but outside its paragraphs (the caret can land between them) go into the paragraph before
function mqFix(q){let last=null;[...q.childNodes].forEach(n=>{if(n.nodeType===1&&/^(P|DIV)$/.test(n.tagName)){last=n;return}
 if(n.nodeType===3&&!n.nodeValue.replace(/\u200b/g,'').trim()){n.remove();return}
 if(!last){last=el('p');q.insertBefore(last,n)}last.append(n)})}
function toMd(e){const t=e.tagName;
 if(/^H[1-6]$/.test(t)){const hs='#'.repeat(+(e.dataset.lv||t[1])),sp=e.dataset.sp||' ',md=ED.mdOf(e);
  if(e.dataset.whole&&/^\{(--|\+\+)[^{}]*(--|\+\+)\}(\s*\{>>[^\n]*?<<\})*$/.test(md))return md.replace(/^\{(--|\+\+)/,x=>x+hs+sp);   // still the whole heading: {--## Words--}
  return hs+sp+md+(e.dataset.suf||'')}
 if(t==='BLOCKQUOTE'&&e.classList.contains('mq'))mqFix(e);
 if(t==='BLOCKQUOTE'){const q=x=>{const pf=(x.dataset&&x.dataset.pf)||'> ';return pf+ED.mdOf(x).replace(/\n/g,'\n'+pf)};const ps=[...e.children].filter(x=>/^(P|DIV)$/.test(x.tagName));return ps.length?ps.map(q).join('\n>\n'):q(e)}
 if(t==='UL'||t==='OL')return listMd(e,e.dataset.ind||'');
 if(e.classList.contains('ro'))return e._md;
 if(e.classList.contains('fnote'))return '[^'+e.dataset.key+']:'+(e.dataset.sp||' ')+ED.mdOf(e);
 if(e.classList.contains('fgrp'))return [...e.children].filter(x=>x.classList.contains('fnote')).map(toMd).join('\n');
 return ED.mdOf(e)}
// ---- what the page sends: every block in order
function tidy(){[...BODY.childNodes].forEach(n=>{if(n.nodeType===3&&!n.nodeValue.trim())n.remove()});
 // a comment thread stays right after the paragraph it is on (Return in that paragraph puts the new one after it)
 BODY.querySelectorAll(':scope>.cmk').forEach(w=>{const h=w._host;if(!h||h.parentNode!==BODY){let p=w.previousElementSibling;while(p&&p.classList.contains('wfix'))p=p.previousElementSibling;w._host=p;return}
  let at=h;while(at.nextElementSibling&&at.nextElementSibling!==w&&at.nextElementSibling.classList.contains('cmk')&&at.nextElementSibling._host===h)at=at.nextElementSibling;
  if(at.nextElementSibling!==w)at.after(w)});
 // a block that undo brought back after the page was saved without it: its number in the file is another block's by now, so it goes in as new
 [...BODY.children].forEach(e=>{if(e.dataset.n!=null&&GONE.has(e)){if(e.classList.contains('src')){e._md=mdNow(e);e._new=true}delete e.dataset.n;delete e.dataset.sig}});
 const seen=new Set();[...BODY.children].forEach(e=>{if(e.dataset.n!=null&&(!KNOWN.has(e)||seen.has(e.dataset.n))){delete e.dataset.n;delete e.dataset.sig}if(e.dataset.n!=null)seen.add(e.dataset.n)})}
function items(){tidy();const out=[],els=[];
 [...BODY.children].forEach(e=>{if(e.classList.contains('wfix')){if(e._new&&e._md&&e.dataset.n==null){out.push({md:e._md});els.push([e,e._md]);return}if(!KNOWN.has(e))return;const it={n:+e.dataset.n};if(e._md!=null&&e._md!==ORIG.get(e))it.md=e._md;out.push(it);els.push([e,it.md!=null?it.md:ORIG.get(e)]);return}
  if(e.classList.contains('notes-h'))return;const md=(e.classList.contains('fnote')&&!e.classList.contains('ro')&&!ED.mdOf(e).trim())?'':toMd(e).replace(/\s+$/,'');
  /* \] and ] are the same text: a paragraph that only differs there is left as it is in the file */
  if(e.dataset.n!=null){const it={n:+e.dataset.n},o=ORIG.get(e),same=o!=null&&md.replace(/\\\]/g,']')===o.replace(/\\\]/g,']');if(!same)it.md=md;out.push(it);els.push([e,same?o:md])}
  else if(md.trim()){out.push({md});els.push([e,md])}});
 return {out,els}}
function dirty(){if(STALE)return;tocSync();if(!UNDOING)hist();status('');clearTimeout(timer);timer=setTimeout(save,900)}
// ---- undo and redo (⌘Z, ⇧⌘Z, Edit menu): the app's own history of the text, since the page changes the text
// itself (note numbers, marks) and the web view's own undo then loses its place. Typing within a second is one step.
let UNDO=[],REDO=[],CUR=null,LASTH=0,UNDOING=false;
function caretAt(){const s=getSelection();if(!s.rangeCount||!BODY.contains(s.anchorNode))return null;const b=topOf(s.anchorNode);if(!b)return null;
 const r=document.createRange();r.selectNodeContents(b);r.setEnd(s.anchorNode,s.anchorOffset);return {i:[...BODY.children].indexOf(b),o:r.toString().length}}
// the Markdown of a fixed piece (a table, a picture, ...) as it is on the page now
function mdNow(n){return n._md!=null?n._md:n.classList.contains('wfix')?ORIG.get(n):undefined}
function snap(){const ns=[...BODY.children];return {ns,h:ns.map(n=>n.classList.contains('wfix')?null:n.innerHTML),c:ns.map(n=>n.className),md:ns.map(mdNow),sel:caretAt()}}
function hist(force){if(!BODY)return;const now=Date.now();if(!CUR)CUR=snap();else{if(force||now-LASTH>1000){UNDO.push(CUR);if(UNDO.length>200)UNDO.shift();REDO=[]}CUR=snap()}LASTH=now}
function histStep(f){LASTH=0;f();LASTH=0}   // a change that is one undo step of its own, however soon it follows another
function histReset(){UNDO=[];REDO=[];CUR=snap();LASTH=0}
function restoreSnap(S,from){UNDOING=true;const y0=scrollY;try{
 // where the step changed the text: the first paragraph that differs, and in it the end of the changed words
 let ci=-1,t0='';if(from){for(let i=0;i<S.ns.length;i++){if(S.ns[i]!==from.ns[i]||S.h[i]!==from.h[i]||S.md[i]!==from.md[i]){ci=i;t0=S.ns[i].textContent;break}}if(ci<0&&from.ns.length!==S.ns.length)ci=Math.min(S.ns.length,from.ns.length)-1}
 [...BODY.children].forEach(c=>{if(!S.ns.includes(c))c.remove()});
 S.ns.forEach((n,i)=>{if(BODY.children[i]!==n)BODY.insertBefore(n,BODY.children[i]||null);if(S.h[i]!=null&&n.innerHTML!==S.h[i])n.innerHTML=S.h[i];if(!n._draw&&n.className!==S.c[i])n.className=S.c[i];if(S.md[i]!==undefined&&S.md[i]!==mdNow(n)){n._md=S.md[i];if(n._draw)n._draw()}});
 // the step was in a table: the caret goes to the cell it changed
 const tb=ci>=0&&BODY.children[ci],k=tb&&tb._tab?from.ns.indexOf(tb):-1;
 let at=S.sel;if(ci>=0&&BODY.children[ci]){const t1=BODY.children[ci].textContent;let p=0;while(p<t0.length&&p<t1.length&&t0[p]===t1[p])p++;let q=0;while(q<t0.length-p&&q<t1.length-p&&t0[t0.length-1-q]===t1[t1.length-1-q])q++;at={i:ci,o:Math.max(p,t1.length-q)}}
 scrollTo(scrollX,y0);
 if(tb&&tb._tab){tb._tab.goTo(k>=0?from.md[k]:null);const q=tb.getBoundingClientRect();if(q.bottom<70||q.top>innerHeight-40)scrollBy(0,q.top-innerHeight/2)}
 else if(at){if(document.activeElement!==BODY)BODY.focus({preventScroll:true});const b=BODY.children[at.i];if(b){let left=at.o;const w=document.createTreeWalker(b,NodeFilter.SHOW_TEXT);let t,done=false,r=document.createRange();
  while((t=w.nextNode())){if(left<=t.length){r.setStart(t,left);r.collapse(true);done=true;break}left-=t.length}
  if(!done){r.selectNodeContents(b);r.collapse(false)}const s=getSelection();s.removeAllRanges();s.addRange(r);
  /* the page stays where it is unless the changed place is out of sight */
  let rr=r.getClientRects()[0];if(!rr){const e=r.startContainer.nodeType===1?r.startContainer:r.startContainer.parentElement;rr=e.getBoundingClientRect()}
  if(rr.top<70||rr.bottom>innerHeight-40)scrollBy(0,rr.top-innerHeight/2)}}
 numberNotes();words();relayout();dirty()}finally{UNDOING=false;NS=noteState()}}
function undoStep(){if(!BODY||document.body.classList.contains('locked'))return;const now=snap();if(!UNDO.length){toast('Nothing to undo');return}
 const S=UNDO.pop();REDO.push(now);restoreSnap(S,now);CUR=snap();LASTH=0}
function redoStep(){if(!BODY||document.body.classList.contains('locked'))return;if(!REDO.length){toast('Nothing to redo');return}
 const now=snap();const S=REDO.pop();UNDO.push(now);restoreSnap(S,now);CUR=snap();LASTH=0}
function histKeys(e){if(!(e.metaKey||e.ctrlKey)||e.altKey||e.code!=='KeyZ')return;e.preventDefault();e.stopPropagation();if(e.shiftKey)redoStep();else undoStep()}
function histInput(e){if(e.inputType==='historyUndo'){e.preventDefault();undoStep()}else if(e.inputType==='historyRedo'){e.preventDefault();redoStep()}}
// ⌘Z while nothing on the page has the focus (after a click beside the text, a button or a closed window)
function histAway(e){const t=e.target;if(e.defaultPrevented||!BODY||document.body.classList.contains('mdmode')||(t&&t.closest&&t.closest('input,textarea,select,[contenteditable=true]')))return;histKeys(e)}
// the app (or, on the web, the connection) is gone for a moment: the words stay in the window and are sent again until they arrive
let AWAY=false;function noAnswer(again){if(!AWAY)toast('Not saved: the app did not answer. Your words are still here; it keeps trying.');AWAY=true;return setTimeout(again,4000)}
addEventListener('beforeunload',e=>{let d=0;try{d=top.__desktop}catch(x){}if(AWAY&&!d)e.preventDefault()});   // the desktop window asks through __flush instead
async function save(){clearTimeout(timer);if(STALE||!BODY)return true;if(saving){again=true;return saving}
 const {out,els}=items();const key=JSON.stringify(out);if(key===LASTKEY){status('Saved');return true}
 saving=(async()=>{status('Saving…');let j;try{j=await post('/write/doc',{chapter:CFG.chapter,sig:SIG,items:key,mine:MINE})}catch(e){j={ok:false,off:true}}
  if(!j.ok){status('Not saved','err');if(j.stale)staleBar(j);else if(j.off)timer=noAnswer(save);else toast(j.error||'Not saved');return false}
  AWAY=false;SIG=j.sig;mergedBar(j);LASTKEY=JSON.stringify(j.map.filter(Boolean).map(m=>({n:m.n})));
  els.forEach(([e,md],k)=>{const m=j.map[k];if(!m){delete e.dataset.n;return}e.dataset.n=m.n;e.dataset.sig=m.sig;KNOWN.add(e);ORIG.set(e,md)});const on=new Set(els.map(x=>x[0]));SENT.forEach(e=>{if(!on.has(e))GONE.add(e)});on.forEach(e=>GONE.delete(e));SENT=[...on];   // e._md stays: it may have changed while this was being saved
  status('Saved');numberNotes();words();if(j.moved&&j.moved.length)toast(j.moved.length+' comment anchor'+(j.moved.length>1?'s':'')+' moved to follow your edit',j.undo);return true})();
 const r=await saving;saving=null;if(again){again=false;return save()}return r}
// the file changed elsewhere: with yours put together (a green line), or the same words on both sides (whose to keep?)
function staleBar(j){STALE=true;const s=$('#stale');s.style.display='block';s.querySelector('span').textContent=j.clash?'The same words were changed here and elsewhere (another window, or Sync). What you typed since is not saved yet.':'This chapter was changed elsewhere (another window, Sync, or the Markdown view). What you typed since is not saved.';
 $('#keepmine').style.display=j.clash?'':'none';$('#reload').textContent=j.clash?'Use the other version':'Reload it'}
function mergedBar(j){if(j.merged)$('#merged').style.display='block'}
$('#showmerged').onclick=async()=>{const md=document.body.classList.contains('mdmode');if(!(await window.__flush()))return;$('#merged').style.display='none';
 if(md)await mdFresh();else await load()};
async function mdFresh(){const t=await (await fetch(A('/write/raw?chapter='+encodeURIComponent(CFG.chapter)))).json();const k=mde().topKey(BARH());mde().set(t.body);MDSIG=t.sig;$('#md').dataset.orig=t.body;if(k)mde().goKey(k,true)}
$('#keepmine').onclick=async()=>{const md=document.body.classList.contains('mdmode');MINE='1';STALE=false;const ok=await (md?saveMd():(LASTKEY='',save()));MINE='';if(ok){$('#stale').style.display='none';toast('Saved with your words. The other version is in Saved versions.')}};
let MINE='';
async function load(){$('#merged').style.display='none';const y=scrollY;const r=await fetch(A('/write/data?chapter='+encodeURIComponent(CFG.chapter)));D=await r.json();
 if(!D.ok){$('#doc').innerHTML='';$('#doc').append(el('p','empty',D.error));return}
 SIG=D.sig;STALE=false;$('#stale').style.display='none';build();NS=BODY?noteState():null;NSTASH.clear();scrollTo(0,y);lemFlags();bibMissing()}
// cited keys that the project's .bib lacks: a quiet strip offering to copy them from the reference libraries (the GUI's link-citations)
let BMX='';async function bibMissing(){const s=$('#bibmiss');if(!s||!BODY)return;const inMd=()=>!!MDE&&document.body.classList.contains('mdmode'),md=inMd(),keys=md?mde().missing():[];
 if(!md)BODY.querySelectorAll('.rci').forEach(c=>(c.dataset.raw||'').replace(/-?@([A-Za-z0-9_][\w:.#$%&\-+?<>~\/]*)/g,(m,k)=>{k=k.replace(/[.:;,]+$/,'');if(!(k in (D.labels||{}))&&!keys.includes(k))keys.push(k);return m}));
 const same=[...keys].sort().join(',');if(!keys.length||BMX===same){s.style.display='none';return}
 let j;try{j=await (await fetch(A('/bib/lib-find?keys='+encodeURIComponent(keys.join(','))))).json()}catch(e){return}if(!j||!j.ok||md!==inMd())return;
 const nf=Object.keys(j.found||{}),libs=[...new Set(nf.map(k=>j.found[k].lib))],n=keys.length;s.innerHTML='';
 s.append(el('b',null,n+(n>1?' cited works are':' cited work is')),document.createTextNode(' not in '+j.bib+(nf.length?' · '+(nf.length===n?(n>1?'all in ':'it is in '):nf.length+(nf.length>1?' are in ':' is in '))+libs.join(', '):'')));
 if(nf.length){const b=el('button','go',nf.length>1?'Copy '+nf.length+' into '+j.bib:'Copy it into '+j.bib);b.type='button';b.title=nf.join(', ');b.onclick=async()=>{b.disabled=true;const r=await post('/bib/adopt-many',{keys:nf.join(',')});
   if(r&&r.ok){toast((r.added.length||'No')+' entr'+(r.added.length===1?'y':'ies')+' copied into '+r.bib);BMX='';if(inMd())mde().recheck();else load()}else{b.disabled=false;toast((r&&r.error)||'Not copied')}};s.append(b)}
 else if(!j.libraries){const b=el('button',null,'Add your Zotero library…');b.type='button';b.title='App settings → Reference libraries: a .bib export of your Zotero library (Better BibTeX) that cited works can be copied from';b.onclick=()=>{let go=null;try{go=parent.__go}catch(e){}if(go)go('/app-settings#libs');else location.href='/settings'+(CFG.v?'?v='+encodeURIComponent(CFG.v):'')};s.append(b)}
 const sh=el('button',null,'Show');sh.type='button';let at=0;sh.onclick=()=>{if(inMd()){mde().showMissing();return}const m=[...BODY.querySelectorAll('.rci.miss')];if(!m.length)return;const c=m[at++%m.length];c.scrollIntoView({block:'center',behavior:'smooth'});c.classList.add('flash');setTimeout(()=>c.classList.remove('flash'),1200)};s.append(sh);
 const x=el('button','x','×');x.type='button';x.title='Hide until the next change';x.onclick=()=>{BMX=same;s.style.display='none'};s.append(x);
 s.style.display='block'}
function build(){const host=$('#doc');host.innerHTML='';KNOWN=new WeakSet();GONE=new WeakSet();ORIG=new WeakMap();
 ED=RichEd.mount(host,{md:'',labels:D.labels,imgUrl:s=>/^([a-z][\w+.-]*:|\/)/i.test(s)?s:A('/project-file?path='+encodeURIComponent(s)),multi:true,allowNote:false,search,fnLabel:k=>'*',
  editEntry:(k,done)=>BibEd.modal({key:k,onSaved:r=>setTimeout(async()=>{if(r&&r.recited&&r.recited.n){await load();return}if(done)await done();bibMissing()},450)}),newEntry:(q,done)=>BibEd.modal({new:true,q:q||'',onSaved:r=>done(r.key)})});
 BODY=ED.body;BODY.innerHTML='';BODY.dataset.ph='Start writing…';
 const fmt=$('#fmt');fmt.querySelectorAll('.rbar').forEach(x=>x.remove());fmt.append(ED.bar);
 // iA Writer's order: Body · Heading ▾ · List ▾ · Quote | Bold … Superscript | Link · Footnote · Citation · Table. A
 // cross-reference, a comment and a language are in the right-click menu
 const blk=(icon,title,fn,caret)=>{const b=ED.button({icon,caret},title,fn);b.dataset.blk=icon;ED.lead.append(b);return b};
 const keep=()=>{const s=getSelection();if(s.rangeCount&&BODY.contains(s.anchorNode))$('#style')._r=s.getRangeAt(0).cloneRange()};
 const style=v=>{const r=$('#style')._r;if(r&&!BODY.contains(getSelection().anchorNode)){const s=getSelection();s.removeAllRanges();s.addRange(r)}setStyle(v);syncStyle()};
 const cur=()=>styleOf(curBlock());
 blk('body','Body text (⌥⌘0)',()=>style('p'));
 const bh=blk('heading','Heading (⌥⌘1, 2, 3)',()=>{keep();const v=cur();RichEd.popMenu(bh,[{label:'Body text',on:v==='p',key:'⌥⌘0',fn:()=>style('p')},null,{label:'Heading 1',on:v==='h1',key:'⌥⌘1',style:'font-weight:650;font-size:16px',fn:()=>style('h1')},{label:'Heading 2',on:v==='h2',key:'⌥⌘2',style:'font-weight:650;font-size:14.5px',fn:()=>style('h2')},{label:'Heading 3',on:v==='h3',key:'⌥⌘3',style:'font-weight:650',fn:()=>style('h3')}])},true);
 const bl=blk('list','List',()=>{keep();const v=cur();RichEd.popMenu(bl,[{label:'Bulleted list',on:v==='ul',fn:()=>style(v==='ul'?'p':'ul')},{label:'Numbered list',on:v==='ol',fn:()=>style(v==='ol'?'p':'ol')}])},true);
 blk('quote','Block quotation',()=>style(cur()==='quote'?'p':'quote'));
 ED.lead.append(el('span','sep'));
 const ci=ED.bar.querySelector('button[data-fmt=cite]');const nb=ED.button({icon:'note'},'Footnote (⌥⌘F): one at the cursor',newNote);nb.dataset.fmt='fn';ci.before(nb);
 const tb=ED.button({icon:'table'},'Table: a new one at the cursor',()=>table());ci.after(tb);
 let notesH=false,HOST=null,PARA=null;
 let lst=false;D.blocks.forEach(b=>{b.inlist=lst;if(!['comment','hidden'].includes(b.kind)&&b.what!=='comment')lst=b.what==='list'||(lst&&/^ {2}/.test(b.md))});
 D.blocks.forEach((b,ix)=>{if(b.kind==='note'&&!notesH&&D.blocks.slice(ix).every(x=>['note','comment','hidden'].includes(x.kind))){const h=el('div','notes-h wfix','Notes');h.contentEditable='false';BODY.append(h);notesH=true}
  const e=make(b);if(!e)return;if(e.classList.contains('cmk')){e._host=HOST;e._para=PARA}
  else if(!e.classList.contains('wfix')||(e.classList.contains('src')&&!e.classList.contains('rule'))){HOST=e;if(!e.classList.contains('fnote')&&!e.classList.contains('fgrp'))PARA=e}BODY.append(e)});
 if(!BODY.children.length||![...BODY.children].some(e=>!e.classList.contains('wfix')))BODY.append(el('p'));
 autoBib();
 if(!notesH&&BODY.querySelector('.fnote')){const h=el('div','notes-h wfix','Notes');h.contentEditable='false';BODY.append(h)}
 SENT=[...BODY.children];mathDraw();numberNotes();words();LASTKEY=JSON.stringify(items().out);sugCards();applyView(VW);histReset();
 BODY.addEventListener('input',()=>{noteSync();dirty();syncStyle();relayout()});
 BODY.addEventListener('click',e=>{const f=e.target.closest('.rfn');if(f){e.preventDefault();e.stopPropagation();toNote(f.dataset.key,f);return}
  // three clicks: the whole paragraph, past note marks and citations
  if(e.detail>=3){const b=e.target.closest('.fnote')||topOf(e.target);if(b&&!b.classList.contains('wfix')&&!b.classList.contains('fgrp')){const r=document.createRange();r.selectNodeContents(b);const s=getSelection();s.removeAllRanges();s.addRange(r);e.preventDefault()}}},true);
 BODY.addEventListener('mousedown',e=>{const n=e.target.classList&&e.target.classList.contains('fnote')?e.target:null;if(!n)return;const r=n.getBoundingClientRect();
  const onNum=document.body.classList.contains('wfm')?e.clientY-r.top<17&&e.clientX-r.left<40:e.clientX-r.left<parseFloat(getComputedStyle(n).paddingLeft);
  if(onNum){e.preventDefault();toMark(n)}else if(n.classList.contains('col'))n.classList.remove('col')});
 BODY.addEventListener('mouseup',ev=>{if(ev.target.closest&&ev.target.closest('.cmk'))return;setTimeout(()=>{const s=getSelection();if(!s.isCollapsed||!s.rangeCount)return;
  const w=$$('#doc .cmk').find(w=>w._r&&w._r.isPointInRange&&(()=>{try{return w._r.isPointInRange(s.anchorNode,s.anchorOffset)&&!w._r.collapsed}catch(x){return false}})());
  if(w){const pop=document.body.classList.contains('wcp');closeCards(w);if(pop)w.classList.add('pop');cardOn(w,true)}else if(CMON||BODY.querySelector('.cmk.pop'))closeCards()},0)});
 BODY.addEventListener('keydown',histKeys,true);BODY.addEventListener('beforeinput',histInput,true);BODY.addEventListener('keydown',keys);BODY.addEventListener('paste',tablePaste,true);BODY.addEventListener('beforeinput',sugInput);
 BODY.addEventListener('click',e=>{const k=e.target.closest&&e.target.closest('.rcmt');if(k){e.preventDefault();e.stopPropagation();cmtPop(k)}},true);
 BODY.addEventListener('click',e=>{const a=e.target.closest&&e.target.closest('a[data-url^="#"]');if(!a||e.metaKey||e.ctrlKey)return;e.preventDefault();e.stopPropagation();xrPop(a)},true);
 BODY.addEventListener('click',e=>{const x=e.target.closest&&e.target.closest('ins.sug,del.sug');if(!x||!getSelection().isCollapsed||document.body.classList.contains('locked'))return;
  const c=document.body.classList.contains('wcm')&&$$('#sgcol .sgc').find(c=>c._g.els.includes(x));if(c)sugSel(c._g,false);else sugPop(x)});if(!build.once){build.once=1;document.addEventListener('selectionchange',caretKeep);document.addEventListener('keydown',histAway);document.addEventListener('selectionchange',syncStyle)}}
// ---- as in Word: deleting a note's mark deletes its text, and deleting a note's text (the whole note) deletes its mark.
// Cut and paste: the text is kept aside while the mark is gone and comes back with the pasted mark.
let NS=null;const NSTASH=new Map();
function noteState(){const m=new Set(),f=new Map();BODY.querySelectorAll('.rfn').forEach(c=>m.add(c.dataset.key));BODY.querySelectorAll('.fnote').forEach(n=>f.set(n.dataset.key,n));return {m,f}}
function noteSync(){if(!BODY||UNDOING)return;const now=noteState();if(!NS){NS=now;return}
 NS.m.forEach(k=>{if(!now.m.has(k)){const n=now.f.get(k);if(n){NSTASH.set(k,n);n.remove();now.f.delete(k)}}});
 NS.f.forEach((n,k)=>{if(!now.f.has(k)&&!NSTASH.has(k)&&now.m.has(k)){BODY.querySelectorAll('.rfn').forEach(c=>{if(c.dataset.key===k)c.remove()});now.m.delete(k)}});
 now.m.forEach(k=>{if(!NS.m.has(k)&&!now.f.has(k)&&NSTASH.has(k)){const n=NSTASH.get(k);NSTASH.delete(k);const last=[...BODY.querySelectorAll('.fnote')].pop();if(last)last.after(n);else BODY.append(n);now.f.set(k,n)}});
 NS=now;numberNotes()}
function numberNotes(){if(!BODY)return;xrAtoms();const num={};let k=0;BODY.querySelectorAll('.rfn').forEach(c=>{const key=c.dataset.key;if(!(key in num))num[key]=++k;c.textContent=num[key]});
 const has=new Set([...BODY.querySelectorAll('.fnote')].map(n=>n.dataset.key));BODY.querySelectorAll('.rfn').forEach(c=>{const no=!has.has(c.dataset.key);c.classList.toggle('nodef',no);if(no)c.title='This mark has no note text';else if(c.title==='This mark has no note text')c.removeAttribute('title')});
 BODY.querySelectorAll('.fnote').forEach(n=>{n.dataset.num=num[n.dataset.key]||'·';n.classList.toggle('orph',!(n.dataset.key in num));n.style.order=10000+(num[n.dataset.key]||9999)});
 BODY.querySelectorAll('a[data-url^="#fn-"]').forEach(a=>{const k=a.dataset.url.slice(4);if(k in num){a.dataset.fnum=num[k];a.title='Note '+num[k]+' (the number is filled in for Word and the PDF)'}else delete a.dataset.fnum});
 layout()}
// ---- copy and paste keep the formatting: the clipboard carries the Markdown of the selection (and the text of any
// notes it marks) as well as plain text. A pasted note mark is a real note again: cut + paste moves the note,
// copy + paste makes a new note with the same text. Pasted into a note, the formatting is kept and marks are left out.
// From other apps (Word, Pages, a web page): bold, italics, superscript, strike-through and web links are kept.
function clipSel(){const s=getSelection();if(!BODY||!s.rangeCount||s.isCollapsed)return null;const r=s.getRangeAt(0);if(!BODY.contains(r.commonAncestorContainer))return null;
 const a=topOf(r.startContainer),b=topOf(r.endContainer);if(!a||a!==b||a.classList.contains('wfix')||a.classList.contains('ro'))return null;   // one paragraph or note
 let frag=r.cloneContents();   // a selection inside bold (italics, a link…) keeps it
 for(let n=r.commonAncestorContainer;n&&n!==a;n=n.parentNode){if(n.nodeType===1&&(/^(B|STRONG|I|EM|SUP|S|STRIKE|MARK|A)$/.test(n.tagName)||n.classList.contains('rlang'))){const c=n.cloneNode(false);c.append(frag);frag=c}}
 const w=el('p');w.append(frag);const md=ED.mdOf(w).trim();if(!md)return null;
 const notes={};w.querySelectorAll('.rfn').forEach(c=>{const k=c.dataset.key;const n=[...BODY.querySelectorAll('.fnote')].find(x=>x.dataset.key===k);if(n&&!n.classList.contains('ro'))notes[k]=ED.mdOf(n)});
 return {md,notes,text:s.toString()}}
function clipOut(e,cut){const c=clipSel();if(!c)return;e.preventDefault();e.stopImmediatePropagation();
 e.clipboardData.setData('text/plain',c.text);e.clipboardData.setData('text/x-ve-md',JSON.stringify({md:c.md,notes:c.notes}));
 if(cut&&!document.body.classList.contains('locked'))document.execCommand('delete')}
document.addEventListener('copy',e=>{if(BODY&&BODY.contains(e.target))clipOut(e,false)},true);
document.addEventListener('cut',e=>{if(BODY&&BODY.contains(e.target))clipOut(e,true)},true);
// formatted text from another app, as one paragraph's worth of Markdown ('' when it has no formatting or several paragraphs)
function htmlMd(html){const doc=new DOMParser().parseFromString(html,'text/html');const BL=/^(P|DIV|LI|H[1-6]|BLOCKQUOTE|TR|TD|PRE)$/;
 if([...doc.body.querySelectorAll('*')].filter(x=>BL.test(x.tagName)&&x.textContent.trim()).filter(x=>![...x.querySelectorAll('*')].some(y=>BL.test(y.tagName)&&y.textContent.trim())).length>1)return '';
 let fmt=false;const walk=(src,dst)=>src.childNodes.forEach(n=>{if(n.nodeType===3){dst.append(n.nodeValue.replace(/\s*\n\s*/g,' '));return}if(n.nodeType!==1||/^(STYLE|SCRIPT|HEAD|TITLE|META)$/.test(n.tagName))return;
  const st=n.style||{},tg=n.tagName,fw=st.fontWeight;let into=dst;const wrap=t=>{const x=el(t);into.append(x);into=x;fmt=true};
  if((tg==='B'||tg==='STRONG')?!(fw==='normal'||+fw<600):(fw==='bold'||+fw>=600))wrap('b');
  if(tg==='I'||tg==='EM'||st.fontStyle==='italic')wrap('i');
  if(tg==='SUP'||st.verticalAlign==='super')wrap('sup');
  if(tg==='S'||tg==='STRIKE'||/line-through/.test(st.textDecoration||''))wrap('s');
  if(tg==='A'&&/^https?:\/\//i.test(n.getAttribute('href')||'')){const x=el('a');x.dataset.url=n.getAttribute('href');into.append(x);into=x;fmt=true}
  if(tg==='BR'){into.append(' ');return}walk(n,into)});
 const w=el('p');walk(doc.body,w);return fmt?ED.mdOf(w).replace(/\s+/g,' ').trim():''}
document.addEventListener('paste',e=>{if(!BODY||!BODY.contains(e.target)||document.body.classList.contains('locked'))return;
 const b=curBlock();if(!b||b.classList.contains('wfix')||b.classList.contains('ro'))return;const inNote=b.classList.contains('fnote')||b.classList.contains('fgrp');
 const raw=e.clipboardData&&e.clipboardData.getData('text/x-ve-md');let j=null;if(raw){try{j=JSON.parse(raw)}catch(_){}}
 if(!j){const h=e.clipboardData&&e.clipboardData.getData('text/html');const md=h&&htmlMd(h);if(!md)return;j={md,notes:{}}}
 e.preventDefault();e.stopImmediatePropagation();let md=j.md;
 if(inNote)md=md.replace(/\[\^[^\]\s]+\]/g,'');            // no notes inside a note
 else{const marks=new Set([...BODY.querySelectorAll('.rfn')].map(x=>x.dataset.key)),texts=new Map([...BODY.querySelectorAll('.fnote')].map(n=>[n.dataset.key,n]));
  const used=new Set([...marks,...texts.keys()]);const fresh=()=>{let k=1;while(used.has('n'+k))k++;used.add('n'+k);return 'n'+k};
  const add=(k,t)=>{const n=noteBlock({kind:'note',md:'[^'+k+']: '+(t||'')});if(!n)return;if(!BODY.querySelector('.notes-h')){const h=el('div','notes-h wfix','Notes');h.contentEditable='false';BODY.append(h)}
   const last=[...BODY.querySelectorAll('.fnote')].pop();if(last)last.after(n);else BODY.append(n);texts.set(k,n)};
  const map={};
  md=md.replace(/\[\^([^\]\s]+)\]/g,(m,k)=>{if(k in map)return '[^'+map[k]+']';
   if(!marks.has(k)&&(NSTASH.has(k)||texts.has(k))){map[k]=k;return m}            // cut and pasted: the same note comes back
   const nk=marks.has(k)||texts.has(k)?fresh():k;map[k]=nk;                        // copied (or from another chapter): a new note with the same text
   const src=texts.get(k)||NSTASH.get(k);add(nk,src&&!src.classList.contains('ro')?ED.mdOf(src):(j.notes||{})[k]);return '[^'+nk+']'})}
 const s=getSelection();if(s.rangeCount&&!s.isCollapsed)document.execCommand('delete');
 ED.insertMd(md);BODY.dispatchEvent(new Event('input',{bubbles:true}))},true);
function words(){if(!BODY)return;const t=[...BODY.children].filter(e=>!e.classList.contains('wfix')).map(e=>e.textContent).join(' ');words.n=wcount(t);selWords()}
function wcount(t){return (t.match(/[\p{L}\p{N}]+(?:['’.-][\p{L}\p{N}]+)*/gu)||[]).length}
function selWords(){const wc=$('#wc');if(!wc||words.n==null)return;const s=getSelection();let k=0;
 if(s&&!s.isCollapsed&&s.rangeCount&&BODY&&BODY.contains(s.getRangeAt(0).commonAncestorContainer))k=wcount(s.toString());
 wc.textContent=k?k.toLocaleString('en-US')+' of '+words.n.toLocaleString('en-US')+' words':words.n.toLocaleString('en-US')+' words';wc.title=k?'Words in the selection, of the whole text':'';const f=$('#fwc');if(f)f.textContent=wc.textContent}
document.addEventListener('selectionchange',()=>{clearTimeout(selWords.t);selWords.t=setTimeout(selWords,120)});
// ---- paragraph style
function topOf(n){while(n&&n.parentNode!==BODY)n=n.parentNode;return n&&n.nodeType===1?n:null}
function curBlock(){const s=getSelection();if(!s.rangeCount||!BODY.contains(s.anchorNode))return null;return topOf(s.anchorNode)}
function styleOf(b){if(!b)return '';const t=b.tagName;if(/^H[1-6]$/.test(t))return 'h'+(b.dataset.lv||t[1]);return {BLOCKQUOTE:'quote',UL:'ul',OL:'ol'}[t]||(b.classList.contains('wfix')||b.classList.contains('fnote')||b.classList.contains('fgrp')?'':'p')}
function syncStyle(){const b=curBlock();const s=$('#style');const v=styleOf(b);s.disabled=!v;
 if(ED&&ED.bar){const m={body:v==='p',heading:/^h/.test(v),list:v==='ul'||v==='ol',quote:v==='quote'};ED.bar.querySelectorAll('button[data-blk]').forEach(x=>{x.classList.toggle('on',!!m[x.dataset.blk]);x.disabled=!v;if(x.dataset.blk==='heading')RichEd.headLevel(x,m.heading?+v[1]:0)})}
 if(v)s.value=v;else{$('#stnone').textContent=!b?'—':(b.classList.contains('fnote')||b.classList.contains('fgrp'))?'Footnote':b.classList.contains('front')?'Title block':'—';s.value=''}
 activeNote()}
function caretIn(b){const s=getSelection();if(!s.rangeCount)return 0;const r=document.createRange();r.selectNodeContents(b);r.setEnd(s.anchorNode,s.anchorOffset);return r.toString().length}
function caretTo(b,off){const w=document.createTreeWalker(b,NodeFilter.SHOW_TEXT);let n,left=off;while((n=w.nextNode())){if(left<=n.length){const r=document.createRange();r.setStart(n,left);r.collapse(true);const s=getSelection();s.removeAllRanges();s.addRange(r);return}left-=n.length}
 const r=document.createRange();r.selectNodeContents(b);r.collapse(false);const s=getSelection();s.removeAllRanges();s.addRange(r)}
function adopt(from,to){if(from.dataset.n!=null&&KNOWN.has(from)){to.dataset.n=from.dataset.n;to.dataset.sig=from.dataset.sig;KNOWN.add(to);ORIG.set(to,ORIG.get(from))}}
function setStyle(v){const b=curBlock();if(!b||!styleOf(b)||styleOf(b)===v)return;const off=caretIn(b);let parts;
 if(isList(b)){if(v==='ul'||v==='ol'){const L=el(v);L.append(...b.childNodes);adopt(b,L);b.replaceWith(L);caretTo(L,off);dirty();syncStyle();return}   // the lists inside stay as they are
  parts=[...b.querySelectorAll('li')];parts.forEach(p=>[...p.children].filter(isList).forEach(x=>x.remove()))}else parts=[b];
 const mk=()=>{if(v==='quote')return el('blockquote');if(v==='ul'||v==='ol')return el(v);if(v[0]==='h'){const h=el(v);h.dataset.lv=v[1];return h}return el('p')};
 let first=null;
 if(v==='ul'||v==='ol'){const L=mk();parts.forEach(p=>{const li=el('li');while(p.firstChild)li.append(p.firstChild);L.append(li)});first=L;adopt(b,L);b.replaceWith(L)}
 else{const made=parts.map(p=>{const e=mk();while(p.firstChild)e.append(p.firstChild);return e});first=made[0];adopt(b,first);b.replaceWith(...made)}
 caretTo(first,off);dirty();syncStyle()}
$('#style').onmousedown=e=>{const s=getSelection();if(s.rangeCount&&BODY&&BODY.contains(s.anchorNode))$('#style')._r=s.getRangeAt(0).cloneRange()};
$('#style').onchange=e=>{const r=$('#style')._r;if(r){const s=getSelection();s.removeAllRanges();s.addRange(r)}setStyle(e.target.value);BODY.focus({preventScroll:true})};
function keys(e){if(e.key==='Enter'&&!e.metaKey){const s=getSelection();const x=s.anchorNode&&(s.anchorNode.nodeType===1?s.anchorNode:s.anchorNode.parentElement);if(x&&x.closest('.fnote')){e.preventDefault();toast('A note is one paragraph here; for more, use the Markdown view');return}}
 // Shift-Return: a line break kept in the Markdown (a backslash at the end of the line), not a bare newline that prints as a space
 if(e.key==='Enter'&&e.shiftKey&&!e.metaKey&&!e.altKey&&EMODE!=='suggest'){const s=getSelection();const x=s.anchorNode&&(s.anchorNode.nodeType===1?s.anchorNode:s.anchorNode.parentElement);
  if(x&&BODY&&BODY.contains(x)&&!x.closest('.fnote,.wfix,h1,h2,h3,h4,h5,h6')){e.preventDefault();
   // the caret between two paragraphs of a quotation: at the end of the one before
   if(x.matches('blockquote.mq')&&s.anchorNode===x){const p=x.childNodes[Math.max(0,s.anchorOffset-1)];if(p&&p.nodeType===1){const r=document.createRange();r.selectNodeContents(p);r.collapse(false);s.removeAllRanges();s.addRange(r)}}
   document.execCommand('insertHTML',false,'<br data-br="\\\n">\u200b');return}}
 if(e.key==='Tab'&&!e.metaKey&&!e.altKey&&!e.ctrlKey){const s=getSelection();const x=s.anchorNode&&(s.anchorNode.nodeType===1?s.anchorNode:s.anchorNode.parentElement);const li=x&&x.closest('li');
  if(li&&BODY.contains(li)&&!li.closest('.wfix')){e.preventDefault();if(EMODE==='suggest')toast('A list’s levels cannot be suggested: switch to Edit for that');else liMove(li,e.shiftKey);return}}
 // three hyphens alone in a paragraph, then Return: a rule
 if(e.key==='Enter'&&!e.metaKey&&!e.shiftKey&&EMODE!=='suggest'){const p=curBlock();if(p&&p.tagName==='P'&&/^-{3,}$/.test(ED.mdOf(p).trim())){e.preventDefault();
  const w=source({kind:'source',what:'rule',md:'---'});w._new=true;w._md='---';if(p.dataset.n!=null&&KNOWN.has(p)){w._new=false;adopt(p,w)}else delete w.dataset.n;const n=el('p');n.append(el('br'));p.replaceWith(w,n);caretTo(n,0);dirty();return}}
 if(e.metaKey&&e.altKey&&/^Digit[0-3]$/.test(e.code)){e.preventDefault();setStyle(e.code==='Digit0'?'p':'h'+e.code[5]);return}
 if(e.metaKey&&e.altKey&&e.code==='KeyM'){e.preventDefault();openComment();return}
 // Backspace right after a table, or Delete right before it: the table is chosen first, and a second press removes it
 if((e.key==='Backspace'||e.key==='Delete')&&!e.metaKey&&!e.altKey&&!e.ctrlKey){const s=getSelection(),b=curBlock();if(!b||!s.isCollapsed||b.classList.contains('wfix'))return;const back=e.key==='Backspace';
  let x=back?b.previousElementSibling:b.nextElementSibling;while(x&&x.classList.contains('cmk'))x=back?x.previousElementSibling:x.nextElementSibling;if(!x||!x._tab)return;
  const r=document.createRange();r.selectNodeContents(b);if(back)r.setEnd(s.anchorNode,s.anchorOffset);else r.setStart(s.anchorNode,s.anchorOffset);
  if(r.toString().replace(/\u200b/g,'')||r.cloneContents().querySelector('.rfn,.rci,.rraw,img'))return;e.preventDefault();x._tab.select()}}
// ---- footnotes: the mark in the text, the note at the end
function toNote(key,from){const n=[...BODY.querySelectorAll('.fnote')].find(x=>x.dataset.key===key);if(!n){toast('This note has no text yet: it is not in the file');return}
 n.classList.remove('col');const margin=document.body.classList.contains('wfm');
 if(!margin){n.scrollIntoView({block:'center',behavior:'smooth'});backTo(from,'↑ Back to the text')}
 else{const r=n.getBoundingClientRect();if(r.top<BARH()||r.bottom>innerHeight)n.scrollIntoView({block:'center',behavior:'smooth'})}
 caretTo(n,1e9);BODY.focus({preventScroll:true});n.classList.add('flash');setTimeout(()=>n.classList.remove('flash'),1200);activeNote()}
function toMark(n){const k=n.dataset.key;const m=[...BODY.querySelectorAll('.rfn')].find(x=>x.dataset.key===k);if(!m){toast('This note is no longer marked in the text');return}
 const r=m.getBoundingClientRect();if(r.top<BARH()||r.bottom>innerHeight)m.scrollIntoView({block:'center',behavior:'smooth'});
 if(!document.body.classList.contains('wfm'))backTo(n,'↓ Back to note '+(n.dataset.num||''));
 const s=getSelection(),rr=document.createRange();rr.setStartAfter(m);rr.collapse(true);s.removeAllRanges();s.addRange(rr);m.classList.add('on');setTimeout(()=>activeNote(),1400)}
function backTo(elm,label){const b=$('#backb');if(!elm){b.style.display='none';return}b.textContent=label;b.style.display='block';
 b.onclick=()=>{b.style.display='none';elm.scrollIntoView({block:'center',behavior:'smooth'});if(elm.classList.contains('rfn')){const s=getSelection(),r=document.createRange();r.setStartAfter(elm);r.collapse(true);s.removeAllRanges();s.addRange(r)}else caretTo(elm,1e9)};
 clearTimeout(backTo.h);backTo.h=setTimeout(()=>b.style.display='none',9000)}
// the note with the caret, and its mark in the text, are shown as one
function activeNote(){if(!BODY)return;const s=getSelection();let n=null;if(s.rangeCount&&BODY.contains(s.anchorNode)){const x=s.anchorNode.nodeType===1?s.anchorNode:s.anchorNode.parentElement;n=x&&x.closest('.fnote')}
 BODY.querySelectorAll('.fnote.on').forEach(x=>{if(x!==n)x.classList.remove('on')});BODY.querySelectorAll('.rfn.on').forEach(x=>{if(!n||x.dataset.key!==n.dataset.key)x.classList.remove('on')});
 if(n){const was=n.classList.contains('on');n.classList.add('on');BODY.querySelectorAll('.rfn').forEach(x=>{if(x.dataset.key===n.dataset.key)x.classList.add('on')});if(!was)layout()}}
function newNote(){const s=getSelection();if(!s.rangeCount||!BODY.contains(s.anchorNode)){toast('Put the cursor where the note mark goes');return}
 const b=topOf(s.anchorNode);if(!b||b.classList.contains('wfix')||b.classList.contains('fnote')){toast('Notes go in the text, not in a note');return}
 const used=new Set([...BODY.querySelectorAll('.rfn,.fnote')].map(x=>x.dataset.key));let k=1;while(used.has('n'+k))k++;const key='n'+k;
 const chip=el('span','rfn','*');chip.contentEditable='false';chip.dataset.key=key;const r=s.getRangeAt(0);r.collapse(false);r.insertNode(chip);
 if(!BODY.querySelector('.notes-h')){const h=el('div','notes-h wfix','Notes');h.contentEditable='false';BODY.append(h)}
 const n=el('div','fnote');n.dataset.key=key;n.dataset.sp=' ';n.append(el('br'));BODY.append(n);numberNotes();n.scrollIntoView({block:'center'});caretTo(n,0);dirty()}
// ---- (the old thread panel under a paragraph; the cards above replace it)
async function thread(b,w){document.querySelectorAll('.cmk.open').forEach(x=>{if(x!==w)close1(x)});if(w.classList.contains('open')){close1(w);return}
 const c=b.c||{};w.classList.add('open');const d=el('div','cm');w.append(d);
 const top=el('div','th');top.append(el('span','q',c.anchor?'On “'+c.anchor+'”':'On the chapter'));if(c.author)top.append(el('span','tag','for the author'));if(c.resolved)top.append(el('span','tag','resolved'));d.append(top);
 (c.entries||[]).forEach((x,i)=>{const m=el('div','msg'+(i?' rep':''));m.append(el('b',null,x.who),el('span','w',x.when?' · '+x.when:''));const t=el('div','tx');t.textContent=RichEd.dashes(x.text);m.append(t);d.append(m)});
 const ta=el('textarea');ta.rows=2;ta.placeholder='Reply…';d.append(ta);
 const r=el('div','r');const err=el('span','err');const bt=(t,cl,f)=>{const x=el('button','b'+(cl?' '+cl:''),t);x.type='button';x.onclick=e=>{e.stopPropagation();f()};return x};
 const act=async(action,extra)=>{err.textContent='';if(!(await save()))return;const j=await post('/read/comment',Object.assign({chapter:CFG.chapter,idx:b.idx,sig:c.csig,action},extra||{}));
  if(!j.ok){err.textContent=j.error||'Not saved';return}await load();toast(action==='reply'?'Reply added':action==='resolve'?'Resolved':'Reopened',j.undo)};
 r.append(err,el('span','sp'),bt('Open in Review','',()=>{location.href=A('/read/'+encodeURIComponent(CFG.chapter)+'?c='+b.idx)}),
  bt(c.resolved?'Reopen':'Resolve','',()=>act(c.resolved?'unresolve':'resolve')),bt('Close','',()=>close1(w)),
  bt('Reply','pri',()=>{const t=ta.value.trim();if(!t){ta.focus();return}act('reply',{text:t})}));d.append(r);
 ta.onkeydown=e=>{e.stopPropagation();if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();r.lastChild.click()}else if(e.key==='Escape'){e.preventDefault();close1(w)}};
 d.onclick=e=>e.stopPropagation();setTimeout(()=>ta.focus(),0)}
function close1(w){w.classList.remove('open');const d=w.querySelector('.cm');if(d)d.remove()}
// ---- a comment on the selected words (a REVIEW block in the file, like every comment)
let CSEL=null;
function selInfo(){const s=getSelection();if(!BODY||!s||s.isCollapsed||!s.rangeCount)return null;const r=s.getRangeAt(0);
 const a=topOf(r.startContainer),b=topOf(r.endContainer);if(!a||a!==b||a.classList.contains('wfix'))return null;
 const d=document.createElement('div');d.appendChild(r.cloneContents());d.querySelectorAll('.rfn').forEach(x=>x.remove());
 const t=d.textContent.replace(/\s+/g,' ').trim();if(t.length<2)return null;const ph=t.slice(0,200);return {blk:a,phrase:ph,occ:occBefore(a,r,ph),rect:r.getBoundingClientRect()}}
// which time the selected words occur in their paragraph (1 = the first): the comment keeps it as "(2)" after the phrase
function occNorm(s){return s.replace(/[\u2018\u2019\u201b\u2032]/g,"'").replace(/[\u201c\u201d\u201e\u2033]/g,'"').replace(/\s/g,' ').toLowerCase()}
function occBefore(blk,r,ph){try{const q=document.createRange();q.setStart(blk,0);q.setEnd(r.startContainer,r.startOffset);const d=document.createElement('div');d.appendChild(q.cloneContents());
 d.querySelectorAll('.rfn').forEach(x=>x.remove());const pre=occNorm(d.textContent).replace(/ +$/,'')+(/\s$/.test(d.textContent)?' ':''),w=occNorm(ph),all=pre+w;let n=0,k=-1;while((k=all.indexOf(w,k+1))>=0&&k<=pre.length)n++;return Math.max(1,n)}catch(e){return 1}}
function cfloat(){const f=$('#cfloat');f.style.display='none';return;   // no floating button: Comment is in the right-click menu (and ⌥⌘M)
 const i=selInfo();if(!i||document.body.classList.contains('mdmode')){f.style.display='none';return}
 f.style.left=Math.max(8,Math.min(innerWidth-120,i.rect.right-50))+'px';f.style.top=(scrollY+i.rect.top-34)+'px';f.style.display='block'}
document.addEventListener('mouseup',()=>setTimeout(cfloat,10));document.addEventListener('keyup',e=>{if(e.key==='Shift')setTimeout(cfloat,10)});
async function openComment(){const i=selInfo();if(!i){toast('Select the words the comment is about first');return}
 CSEL=i;$('#cfloat').style.display='none';const p=$('#cpop');$('#cq').textContent=i.phrase;$('#ctext').value='';$('#cmsg').textContent='';
 p.style.display='block';p.style.left=Math.max(8,Math.min(innerWidth-430,i.rect.left))+'px';p.style.top=Math.min(innerHeight-230,i.rect.bottom+8)+'px';$('#ctext').focus()}
$('#cfloat').onmousedown=e=>e.preventDefault();$('#cfloat').onclick=openComment;
$('#cx').onclick=()=>{$('#cpop').style.display='none';CSEL=null};
$('#cs').onclick=async()=>{if(!CSEL)return;const t=$('#ctext').value.trim();if(!t){$('#cmsg').textContent='Write something first';return}
 if(!(await save())){$('#cmsg').textContent='The text could not be saved first';return}
 const b=CSEL.blk;if(b.dataset.n==null){$('#cmsg').textContent='Save the paragraph first (type a little more), then try again';return}
 const j=await post('/write/comment',{chapter:CFG.chapter,n:b.dataset.n,sig:b.dataset.sig,phrase:CSEL.phrase,occ:CSEL.occ||1,text:t,author:$('#cauth').checked?'1':''});
 if(!j.ok){$('#cmsg').textContent=j.error||'not saved';return}$('#cpop').style.display='none';CSEL=null;toast('Comment added',j.undo);await load()};
$('#ctext').addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();$('#cs').click()}if(e.key==='Escape'){e.stopPropagation();$('#cx').click()}});
$('#reload').onclick=()=>{STALE=false;$('#stale').style.display='none';if(document.body.classList.contains('mdmode'))mdFresh();else load()};
function rwSwitch(to){try{const h=window._goto||whereAmI();if(h)sessionStorage.setItem('ve-pos',JSON.stringify(Object.assign(h,{ch:CFG.chapter,from:'write',t:Date.now()})))}catch(e){}try{if(window.parent!==window&&window.parent.openChapter){window.parent.openChapter(CFG.chapter,to);return}}catch(e){}location.href=(to==='write'?'/write/':'/read/')+encodeURIComponent(CFG.chapter)+(CFG.v?'?v='+encodeURIComponent(CFG.v):'')}
// ---- locked or not, and Edit or Suggest. The Text view opens unlocked (Read is the locked Text view); the Markdown view can be locked here.
let EMODE='edit';try{EMODE=localStorage.getItem('ve-emode')==='suggest'?'suggest':'edit'}catch(e){}
const RO=new URLSearchParams(location.search).get('ro')==='1';
function setEMode(m){EMODE=m;try{localStorage.setItem('ve-emode',m)}catch(e){}$$('#editbar .rw button').forEach(b=>{const on=b.dataset.m===m;b.classList.toggle('on',on);b.setAttribute('aria-selected',on)});modeHint()}
// the formatting row scrolls sideways when the window is narrow; a plain mouse wheel scrolls it too
(()=>{const f=$('#fmt');if(!f)return;const edge=()=>{f.classList.toggle('more-l',f.scrollLeft>2);f.classList.toggle('more-r',f.scrollLeft+f.clientWidth<f.scrollWidth-2)};
 f.addEventListener('scroll',edge,{passive:true});f.addEventListener('wheel',e=>{if(f.scrollWidth>f.clientWidth&&Math.abs(e.deltaY)>Math.abs(e.deltaX)){f.scrollLeft+=e.deltaY;e.preventDefault()}},{passive:false});
 addEventListener('resize',edge);try{new ResizeObserver(edge).observe(f)}catch(e){}setTimeout(edge,300);setTimeout(edge,1500)})();
// Aa: the formatting tools in the bar, shown or put away (remembered); the keyboard shortcuts work either way
// the formatting bar (Aa): hidden at first; shown or hidden, it stays so in every window and after a restart
function aaSet(on,quiet){document.body.classList.toggle('nofmt',!on);const b=$('#aa');if(b)b.setAttribute('aria-pressed',on);try{localStorage.setItem('ve-aa',on?'1':'0')}catch(e){}
 if(!quiet)post('/prefs/ui',{key:'aa',value:on?'1':'0'}).catch(()=>{})}
(()=>{const u=(CFG.ui||{}).aa;aaSet(u==='1',true);const b=$('#aa');if(b)b.onclick=()=>aaSet(document.body.classList.contains('nofmt'));
 document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.shiftKey&&!e.altKey&&e.code==='KeyT'){e.preventDefault();aaSet(document.body.classList.contains('nofmt'))}})})();
function modeHint(){const L=document.body.classList.contains('locked'),md=document.body.classList.contains('mdmode');
 document.body.classList.toggle('sugm',!L&&EMODE==='suggest'&&!md);
 $('#mh').textContent=L?'':EMODE==='suggest'?(md?'What you type is written as a suggestion':'What you type shows as suggestions'):md?'The Markdown view edits the file directly':'';
 $('#md').readOnly=L}
$$('#editbar .rw button').forEach(b=>b.onclick=()=>setEMode(b.dataset.m));
async function lockText(){if(document.body.classList.contains('mdmode')){if(!(await saveMd()))return;document.body.classList.add('locked');modeHint();return}
 await window.__flush();rwSwitch('review')}
function unlockText(){document.body.classList.remove('locked');modeHint();if(document.body.classList.contains('mdmode'))$('#md').focus()}
$('#lockb').onclick=lockText;$('#unlock').onclick=unlockText;
window.__toggleLock=()=>{if(document.body.classList.contains('locked'))unlockText();else lockText()};
document.addEventListener('keydown',e=>{if(e.metaKey&&e.altKey&&e.code==='KeyE'&&!(()=>{try{return parent!==window&&parent.__desktop}catch(x){return false}})()){e.preventDefault();window.__toggleLock()}});
setEMode(EMODE);
// ---- Suggest: typing becomes [words]{.tracked-ins}, deleting marks [words]{.tracked-del}; both open to Accept or Reject
const today=()=>{const d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')};
// a suggestion is CriticMarkup signed by its author: {++new words++}{>>@Name 2026-12-06<<}
const ME=String(CFG.me||'Editor').replace(/[<>{}]/g,'');const sugA=()=>'{>>@'+ME+' '+today()+'<<}';
const mine=e=>!!(e&&e.dataset&&e.dataset.a!=null&&RichEd.sigOf(e.dataset.a).who===ME);
function sugEl(k){const e=el(k==='ins'?'ins':'del','sug');e.dataset.a=sugA(k);if(k==='del')e.contentEditable='false';return e}
function upTo(n,sel){n=n&&(n.nodeType===1?n:n.parentElement);return n&&n.closest(sel)}
function sugInsert(txt){const s=getSelection();const r=s.getRangeAt(0);let n=r.startContainer,o=r.startOffset;
 const inIns=upTo(n,'ins.sug');if(inIns&&mine(inIns)&&n.nodeType===3){n.insertData(o,txt);r.setStart(n,o+txt.length);r.collapse(true);s.removeAllRanges();s.addRange(r);return}
 // right after one of my own insertions: carry on in it
 const prev=n.nodeType===3?(o===0?n.previousSibling:null):n.childNodes[o-1];
 if(prev&&prev.nodeType===1&&prev.tagName==='INS'&&mine(prev)){let t=prev.lastChild;if(!t||t.nodeType!==3){t=document.createTextNode('');prev.append(t)}t.appendData(txt);r.setStart(t,t.length);r.collapse(true);s.removeAllRanges();s.addRange(r);return}
 const e=sugEl('ins');const t=document.createTextNode(txt);e.append(t);
 if(inIns){inIns.after(e)}else r.insertNode(e);
 const q=document.createRange();q.setStart(t,t.length);q.collapse(true);s.removeAllRanges();s.addRange(q)}
function sugDelete(r,back){const a=topOf(r.startContainer),b=topOf(r.endContainer);
 if(!a||a!==b||a.classList.contains('wfix')){toast('In Suggest, delete within one paragraph at a time');return}
 const f=r.extractContents();
 f.querySelectorAll('ins.sug').forEach(x=>{if(mine(x))x.remove();else{while(x.firstChild)x.before(x.firstChild);x.remove()}});   // my own suggested words simply go
 f.querySelectorAll('del.sug').forEach(x=>{while(x.firstChild)x.before(x.firstChild);x.remove()});
 const s=getSelection();
 if(!f.textContent.length&&!f.querySelector('.rfn,.rci')){s.removeAllRanges();s.addRange(r);return}
 const d=sugEl('del');d.append(f);r.insertNode(d);
 // join a neighbouring deletion of mine
 const pv=d.previousSibling,nx=d.nextSibling;
 if(pv&&pv.nodeType===1&&pv.tagName==='DEL'&&mine(pv)){while(d.firstChild)pv.append(d.firstChild);d.remove();return place(pv)}
 if(nx&&nx.nodeType===1&&nx.tagName==='DEL'&&mine(nx)){while(d.lastChild)nx.prepend(d.lastChild);d.remove();return place(nx)}
 place(d);
 function place(x){const q=document.createRange();if(back)q.setStartBefore(x);else q.setStartAfter(x);q.collapse(true);s.removeAllRanges();s.addRange(q)}}
function sugInput(e){if(EMODE!=='suggest'||document.body.classList.contains('locked')||document.body.classList.contains('mdmode'))return;
 const t=e.inputType,s=getSelection();if(!s.rangeCount)return;
 if(/^insert(Text|ReplacementText|FromPaste|FromDrop|FromYank)$/.test(t)){
  let txt=e.data!=null?e.data:(e.dataTransfer?e.dataTransfer.getData('text/plain'):'');if(txt==null)return;e.preventDefault();txt=txt.replace(/\s*\n\s*/g,' ');
  if(!s.isCollapsed)sugDelete(s.getRangeAt(0),false);if(txt)sugInsert(txt);dirty();relayout();return}
 if(/^delete/.test(t)){e.preventDefault();const back=/Backward/.test(t);
  if(s.isCollapsed)s.modify('extend',back?'backward':'forward',/Word/.test(t)?'word':/Line/.test(t)?'lineboundary':'character');
  if(!s.isCollapsed){const r=s.getRangeAt(0);
   // backspacing into my own suggestion just takes the letter away
   const ins=upTo(r.startContainer,'ins.sug');if(ins&&mine(ins)&&ins.contains(r.endContainer)){r.deleteContents();if(!ins.textContent)ins.remove()}
   else sugDelete(r,back)}
  dirty();relayout();return}
 if(t==='insertParagraph'||t==='insertLineBreak'){e.preventDefault();toast('A new paragraph cannot be suggested: switch to Edit for that');return}
 if(/^format/.test(t)){e.preventDefault();toast('Formatting changes the text directly: switch to Edit for that')}}
// ---- Suggest in the Markdown view: the same suggestions, written out as CriticMarkup with my signature
//   typing          -> {++words++}{>>@Me date<<}   (typing on inside my own addition just adds to it)
//   over a selection-> {~~old~>new~~}{>>@Me date<<}
//   deleting        -> {--old--}{>>@Me date<<}     (backspacing on grows my own deletion; inside my own addition it just deletes)
const reE=x=>x.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
const MYSIG=()=>new RegExp('^\\{>>@'+reE(ME)+' \\d{4}-\\d{2}-\\d{2}<<\\}');
const CRIT=/\{\+\+|\+\+\}|\{--|--\}|\{~~|~~\}|~>|\{>>|<<\}/;
function mdMine(v,a,b){   // a..b inside my own {++…++} or the new half of my own {~~…~>…~~}: ordinary typing there is fine
 const o1=v.lastIndexOf('{++',a),o2=v.lastIndexOf('{~~',a),o=Math.max(o1,o2);if(o<0)return false;
 const add=o===o1,close=add?'++}':'~~}',c=v.indexOf(close,b);if(c<0)return false;
 const head=v.slice(o+3,a);if(head.includes('\n\n')||head.includes(close)||(!add&&!head.includes('~>')))return false;
 if(CRIT.test(v.slice(a,b))||v.slice(b,c).includes('\n\n'))return false;
 return MYSIG().test(v.slice(c+3))}
function mdSuggest(e){const ta=$('#md');if(EMODE!=='suggest'||document.body.classList.contains('locked')||!document.body.classList.contains('mdmode'))return;
 const t=e.inputType;if(/^history/.test(t))return;
 const v=ta.value,a=ta.selectionStart,b=ta.selectionEnd,sig=sugA();
 {const l0=v.lastIndexOf('\n',a-1)+1,l1=v.indexOf('\n',b);if(v.slice(l0,l1<0?v.length:l1).includes('\u2063')){e.preventDefault();toast('That line is folded: open it first (double-click), then suggest');return}}
 const put=(text,from,to,caret)=>{e.preventDefault();ta.setRangeText(text,from,to,'end');ta.setSelectionRange(caret,caret);ta.dispatchEvent(new Event('input'))};
 if(t==='insertParagraph'||t==='insertLineBreak'){if(mdMine(v,a,b))return;e.preventDefault();toast('A new paragraph cannot be suggested: switch to Edit for that');return}
 if(/^insert(Text|ReplacementText|FromPaste|FromDrop|FromYank)$/.test(t)){
  let txt=e.data!=null?e.data:(e.dataTransfer?e.dataTransfer.getData('text/plain'):'');if(!txt)return;
  if(mdMine(v,a,b))return;
  if(a!==b){const old=v.slice(a,b);if(CRIT.test(old)||old.includes('\n\n')){e.preventDefault();toast('Select words within one paragraph, outside other suggestions');return}
   const m='{~~'+old+'~>'+txt+'~~}'+sig;put(m,a,b,a+m.length-3-sig.length);return}
  // right after my own addition: carry on in it
  const before=v.slice(0,a),m0=before.match(new RegExp('\\+\\+\\}\\{>>@'+reE(ME)+' \\d{4}-\\d{2}-\\d{2}<<\\}$'));
  if(m0){const at=a-m0[0].length;e.preventDefault();ta.setRangeText(txt,at,at,'end');ta.setSelectionRange(at+txt.length,at+txt.length);ta.dispatchEvent(new Event('input'));return}
  const m='{++'+txt+'++}'+sig;put(m,a,a,a+3+txt.length);return}
 if(/^delete/.test(t)){
  let x=a,y=b;if(x===y){if(/Backward/.test(t))x=Math.max(0,a-1);else y=Math.min(v.length,b+1)}
  if(x===y)return;
  if(mdMine(v,x,y))return;
  const old=v.slice(x,y);
  if(CRIT.test(old)||old.includes('\n')){e.preventDefault();toast(old.includes('\n')?'In Suggest, delete within one paragraph at a time':'That is part of a suggestion: accept or reject it in the Text view');return}
  // backspacing just before my own deletion: the letter joins it
  const after=v.slice(y),m1=after.match(new RegExp('^\\{--([^\\n]*?)--\\}\\{>>@'+reE(ME)+' \\d{4}-\\d{2}-\\d{2}<<\\}'));
  if(m1&&/Backward/.test(t)&&a===b){const m='{--'+old+m1[1]+'--}'+sig;put(m,x,y+m1[0].length,x);return}
  const m='{--'+old+'--}'+sig;put(m,x,y,/Backward/.test(t)&&a===b?x:x+m.length);return}}
$('#md').addEventListener('beforeinput',mdSuggest);
// ---- the right-click menu, in both views: what the Insert menu has, plus Greek and Suggest. ⇧-right-click gives the
// web view's own menu (spelling suggestions).
function markGreek(){if(document.body.classList.contains('mdmode')){$('#mdgrk').click();return}
 const s=getSelection();if(!ED)return;if((!s.rangeCount||s.isCollapsed)&&!ED.langAt()){toast('Select the Greek words first');return}ED.markLang(ED.langAt()==='grc'?'':'grc')}
// the languages a chapter offers: its own (lang: in the front matter) and the project's, then the usual ones
function markLangMenu(anchor){const cur=ED.langAt();RichEd.popMenu(anchor,RichEd.langItems(CFG.langs||[],cur,c=>{ctxHide();if(!ED.markLang(c))toast('Select the words first')},async()=>{ctxHide();
  const c=await (window.askText?askText('The language’s code (BCP 47), for example grc, la, he, syc, ar, de','','Mark'):Promise.resolve(prompt('Language code')));if(c&&/^[A-Za-z]{2,3}(-[A-Za-z0-9]+)*$/.test(c.trim()))ED.markLang(c.trim());else if(c)toast('That is not a language code')}),{sub:true})}
(()=>{const st=document.createElement('style');st.textContent=
 '#ctx{position:fixed;z-index:60;display:none;min-width:230px;background:rgba(250,249,246,.98);border:1px solid #D6CFC0;border-radius:9px;box-shadow:0 10px 30px rgba(0,0,0,.18);padding:5px;font:13.5px system-ui;color:#23272B}'+
 '#ctx button{display:flex;width:100%;border:0;background:none;text-align:left;padding:4px 10px;border-radius:5px;font:inherit;color:inherit;cursor:default}#ctx button:hover:not(:disabled){background:#1F5C73;color:#fff}#ctx button:disabled{color:#A9AEB3}'+
 '#ctx button span{margin-left:auto;padding-left:18px;color:#8A9096}#ctx button:hover span{color:#DCE9EE}#ctx hr{border:0;border-top:1px solid #E3DED3;margin:4px 6px}#ctx .h{font-size:11.5px;color:#8A9096;padding:3px 10px 1px}'+
 '#mdgrk,[data-fmt=lang],#mdref,.refb{display:none!important}'+
 // locked (reading): the buttons that change the file go, and what the view shows stays (Show ▾)
 'body.locked #mdtools{opacity:1;pointer-events:auto}body.locked #mdtools>.b,body.locked #mdtools .tidyw{display:none}';document.head.append(st)})();
const CTX=document.createElement('div');CTX.id='ctx';CTX.setAttribute('role','menu');document.body.append(CTX);
const subClose=()=>document.querySelectorAll('.rmenu.sub').forEach(m=>m.close?m.close():m.remove());function ctxHide(){CTX.style.display='none';subClose()}
// the CriticMarkup suggestion around a place in the Markdown, with its signature: {a, b, accept, reject, who}
function sugAt(v,p){const l0=v.lastIndexOf('\n',p-1)+1,l1=v.indexOf('\n',p),line=v.slice(l0,l1<0?v.length:l1);
 const re=/\{\+\+([\s\S]*?)\+\+\}|\{--([\s\S]*?)--\}|\{~~([\s\S]*?)~>([\s\S]*?)~~\}/g;let m;
 while((m=re.exec(line))){const a=l0+m.index;let b=a+m[0].length;const sg=/^\{>>([^<]*)<<\}/.exec(line.slice(m.index+m[0].length));if(sg)b+=sg[0].length;
  if(p<a||p>b)continue;
  const acc=m[1]!=null?m[1]:m[2]!=null?'':m[4],rej=m[1]!=null?'':m[2]!=null?m[2]:m[3];
  return {a,b,accept:acc,reject:rej,who:sg?sg[1].replace(/^@/,'').replace(/\s+\d{4}-\d\d-\d\d$/,''):''}}
 return null}
function mdDecide(x,ok){const ta=$('#md');ta.setRangeText(ok?x.accept:x.reject,x.a,x.b,'start');ta.setSelectionRange(x.a,x.a);ta.dispatchEvent(new Event('input'));toast(ok?'Suggestion accepted':'Suggestion rejected')}
function ctxShow(e){if(e.shiftKey||document.body.classList.contains('locked'))return;
 const md=document.body.classList.contains('mdmode');const inMd=md&&e.target.closest('.mde');const inText=!md&&BODY&&BODY.contains(e.target);if(!inMd&&!inText)return;
 e.preventDefault();CTX.innerHTML='';
 let sel='';if(md){const ta=$('#md');sel=ta.value.slice(ta.selectionStart,ta.selectionEnd)}else{const s=getSelection();sel=s.rangeCount?s.toString():''}
 const add=(label,key,fn,off)=>{const b=document.createElement('button');b.type='button';b.setAttribute('role','menuitem');b.textContent=label;if(key){const k=document.createElement('span');k.textContent=key;b.append(k)}
  b.disabled=!!off;b.onmousedown=x=>x.preventDefault();b.onmouseenter=subClose;b.onclick=()=>{ctxHide();fn()};CTX.append(b);return b};
 const hr=()=>CTX.append(document.createElement('hr'));
 add('Cut','⌘X',()=>document.execCommand('cut'),!sel);add('Copy','⌘C',()=>document.execCommand('copy'),!sel);
 add('Paste','⌘V',async()=>{try{const t=await navigator.clipboard.readText();if(md){mde().insert(t)}else document.execCommand('insertText',false,t)}catch(x){toast('Press ⌘V to paste')}});hr();
 if(!md)add('Comment','⌥⌘M',()=>openComment(),!sel);
 add('Footnote','⌥⌘F',()=>window.__insert('note'));add('Citation…','⌥⌘C',()=>window.__insert('cite'));add('Cross-reference…','⌥⌘R',()=>xref());hr();
 if(md)add('Mark as Ancient Greek','⌥⌘G',markGreek,!sel);
 else{const ml=document.createElement('button');ml.type='button';ml.setAttribute('role','menuitem');ml.textContent='Mark language';const k=document.createElement('span');k.textContent='▸';ml.append(k);ml.disabled=!sel&&!(ED&&ED.langAt());
  ml.onmousedown=x=>x.preventDefault();ml.onmouseenter=ml.onclick=()=>{if(!ml.disabled)markLangMenu(ml)};CTX.append(ml)}
 hr();
 if(md){const ta=$('#md'),x=sugAt(ta.value,ta.selectionStart);if(x){add('Accept suggestion'+(x.who?' by '+x.who:''),'',()=>mdDecide(x,true));add('Reject suggestion','',()=>mdDecide(x,false));hr()}
  const fk=foldKinds();[['cm','Comment threads'],['fm','Front matter'],['fn','Footnote text'],['refs','Reference lists']].forEach(([k,l])=>add((fk[k]?'✓ ':'')+'Fold '+l.toLowerCase(),'',()=>{const o=foldKinds();o[k]=!o[k];localStorage.setItem('ve-mdfold',JSON.stringify(o));$$('#mdfoldm input[data-k]').forEach(i=>i.checked=!o[i.dataset.k]);mde().fold(o)}));hr();
  add('Go to line…','⌘L',goLine);add((MDEd.lineNumbers()?'✓ ':'')+'Line numbers','',()=>{$('#mdnum').checked=MDEd.lineNumbers(!MDEd.lineNumbers())});
  add('Note texts under their paragraphs','',()=>tidyNotes('para'));add('All note texts at the end','',()=>tidyNotes('end'));add((localStorage.getItem('ve-mdplain')==='1'?'✓ ':'')+'Plain quotes and dashes','',()=>{const on=localStorage.getItem('ve-mdplain')!=='1';localStorage.setItem('ve-mdplain',on?'1':'0');$('#mdplain').checked=on});hr()}
 add('Spelling and style…','⌘;',()=>{try{if(parent!==window&&parent.go){parent.go('/spelling');return}}catch(x){}location.href=A('/spelling')});
 add((EMODE==='suggest'?'✓ ':'')+'Suggest changes','',()=>setEMode(EMODE==='suggest'?'edit':'suggest'));
 const h=document.createElement('div');h.className='h';h.textContent='⇧-right-click: spelling suggestions for a word';CTX.append(h);
 CTX.style.display='block';const w=CTX.offsetWidth,ht=CTX.offsetHeight;
 CTX.style.left=Math.min(e.clientX,innerWidth-w-8)+'px';CTX.style.top=Math.min(e.clientY,innerHeight-ht-8)+'px'}
document.addEventListener('contextmenu',ctxShow);
document.addEventListener('keydown',e=>{if(e.metaKey&&e.altKey&&e.code==='KeyR'&&!(()=>{try{return parent!==window&&parent.__desktop}catch(x){return false}})()){e.preventDefault();xref()}});
document.addEventListener('keydown',e=>{if(e.metaKey&&e.altKey&&e.code==='KeyG'&&!(()=>{try{return parent!==window&&parent.__desktop}catch(x){return false}})()){e.preventDefault();markGreek()}});
document.addEventListener('mousedown',e=>{if(!CTX.contains(e.target)&&!e.target.closest('.rmenu'))ctxHide()});
document.addEventListener('keydown',e=>{if(e.key==='Escape')ctxHide()});addEventListener('scroll',ctxHide,true);addEventListener('blur',ctxHide);
// a suggestion clicked: who, when, Accept or Reject (one, or all of them)
// a comment written in the text as {>>…<<} (not tied to a suggestion) or as a plain <!-- … -->: read it, or remove it
function cmtText(k){const r=k.dataset.raw||'',m=/^\{>>([\s\S]*?)<<\}$/.exec(r)||/^\s*<!--([\s\S]*?)-->\s*$/.exec(r);return m?m[1].replace(/-->\s*<!--/g,'\n').trim():''}
function cmtRemove(k){cmtCut(k);dirty();relayout()}
function cmtCut(k){const w=k.closest('.hcm');if(w){w.remove();return}const n=k.nextSibling,p=k.previousSibling;if(n&&n.nodeType===3&&p&&p.nodeType===3&&/ $/.test(p.nodeValue)&&/^ /.test(n.nodeValue))n.nodeValue=n.nodeValue.slice(1);k.remove()}
// "Make it a comment": the {>>…<<} becomes a REVIEW thread on the word after it (or before it, at the end of a
// paragraph), a plain <!-- … --> one on the words before it, and between paragraphs on the last words of the paragraph
// (or heading) above; in a note, on the word before the note's number in the text
function cmtAnchor(k){const top=x=>{while(x&&x.parentNode!==BODY)x=x.parentNode;return x};const fn=k.closest('.fnote'),hc=k.closest('.hcm'),plain=/^\s*<!--/.test(k.dataset.raw||'');let above=true;
 if(hc){const ok=x=>x&&!x.classList.contains('wfix')&&!/^(fnote|fgrp)/.test(x.className)&&x.dataset.n!=null&&x.textContent.trim();let p=hc.previousElementSibling;while(p&&!ok(p))p=p.previousElementSibling;if(!p){above=false;p=hc.nextElementSibling;while(p&&!ok(p))p=p.nextElementSibling}if(!p)return null;k=p}
 const at=hc?null:fn?BODY.querySelector('.rfn[data-key="'+CSS.escape(fn.dataset.key)+'"]'):k;if(!at&&!hc)return null;const blk=hc?k:top(at);if(!blk||blk.dataset.n==null)return null;
 const txt=(a,b)=>{const q=document.createRange();if(a)q.setStartAfter(a);else q.setStart(blk,0);if(b)q.setEndBefore(b);else q.setEnd(blk,blk.childNodes.length);const d=document.createElement('div');d.appendChild(q.cloneContents());d.querySelectorAll('.rfn,.rcmt,.rci').forEach(x=>x.remove());d.querySelectorAll('li').forEach(x=>x.prepend(' '));return d.textContent};
 const W=/[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu,pre=txt(null,at),count=(s,w)=>{s=occNorm(s);w=occNorm(w);let n=0,i=-1;while((i=s.indexOf(w,i+1))>=0)n++;return n};
 // a word, or up to three when the first is short ("the" alone would be a weak anchor)
 const take=(s,back)=>{const M=[...s.matchAll(W)];if(back)M.reverse();if(!M.length)return '';let ph='';
  for(let j=0;j<Math.min(3,M.length);j++){ph=back?s.slice(M[j].index,M[0].index+M[0][0].length):s.slice(M[0].index,M[j].index+M[j][0].length);if(ph.replace(/[^\p{L}\p{N}]/gu,'').length>=6)break}
  return ph.replace(/\s+/g,' ')};
 const bk=()=>{const pv=take(pre,true);return pv?{blk,phrase:pv,occ:count(pre,pv)}:null};if(plain&&!fn&&above){const b=bk();if(b)return b}
 const nx=fn?'':hc?take(pre,false):take(txt(at,null),false);if(nx&&hc)return {blk,phrase:nx,occ:1};if(nx)return {blk,phrase:nx,occ:count(pre,nx)+1};
 return bk()||{blk,phrase:'',occ:1}}
// the text loses the old comment and the thread is added in one step, so one Undo brings the old comment back
async function cmtPromote(k,t,drop){t=t||cmtText(k);if(!(await save())){toast('The text could not be saved');return}const a=cmtAnchor(k),from=topOf(k);if(!a||!from||from.dataset.n==null){toast('Save the paragraph first, then try again');return}
 const en=from.dataset.n,esig=from.dataset.sig;if(drop)drop();else cmtCut(k);const ebody=from.isConnected?toMd(from).replace(/\s+$/,''):'';
 const j=await post('/write/comment',{chapter:CFG.chapter,n:a.blk.dataset.n,sig:a.blk.dataset.sig,phrase:a.phrase,occ:a.occ,text:t,author:'',en,esig,ebody});
 if(!j.ok){toast(j.error||'The comment was not added');await load();return}toast('Made it a comment'+(a.phrase?' on “'+a.phrase+'”':''),j.undo);await load()}
// a suggestion's own note: long ones fold to four lines with "Show all"; "Make it a comment" moves it into a REVIEW thread
function noteBox(text,g,after){const n=el('div','snote',RichEd.dashes(text));const f=el('div','nlinks');
 requestAnimationFrame(()=>{if(n.scrollHeight>n.clientHeight+2){const s=el('a',null,'Show all');s.onclick=e=>{e.stopPropagation();n.classList.toggle('full');s.textContent=n.classList.contains('full')?'Show less':'Show all';after&&after()};f.prepend(s)}});
 if(!document.body.classList.contains('locked')){const m=el('a',null,'Make it a comment');m.title='Turn the note into a comment thread (with replies and Resolve) beside these words';m.onclick=e=>{e.stopPropagation();$('#sugpop').style.display='none';
  cmtPromote(g.els[g.els.length-1],text,()=>{g.els.forEach(x=>{x.dataset.a=(x.dataset.a||'').replace(/[ \t]*\{>>(?!@)[\s\S]*?<<\}$/,'');x.classList.remove('hasnote')})})};f.append(m)}
 return [n,f]}
function cmtPop(k){const p=$('#sugpop');p.innerHTML='';$$('.rcmt.on').forEach(x=>x.classList.remove('on'));k.classList.add('on');
 p.append(el('div','w','Markdown comment in the text'),el('div','snote'+(/^\s*<!--/.test(k.dataset.raw||'')?' htm':''),RichEd.dashes(cmtText(k))));const r=el('div','r');
 if(!document.body.classList.contains('locked')){const b=el('button','','Remove');b.type='button';b.title='Delete this comment from the text';b.onclick=()=>{p.style.display='none';cmtRemove(k)};
  const c=el('button','ok','Make it a comment');c.type='button';c.title='Turn it into a comment thread (with replies and Resolve) on the word next to it';c.onclick=()=>{p.style.display='none';cmtPromote(k)};r.append(c,b)}
 p.append(r);popAt(p,k,()=>k.classList.remove('on'))}
function sugPop(x){const p=$('#sugpop');const ins=x.tagName==='INS';p.innerHTML='';
 const grp=sugGroups().find(y=>y.els.includes(x))||{els:[x]},two=grp.els.length===2;   // a deletion and the words that replace it: one decision
 if(grp.els.length>1)sugSel(grp,false,true);
 const g=RichEd.sigOf(grp.els[grp.els.length-1].dataset.a);
 p.append(el('div','w',(two?'Suggested replacement':ins?'Suggested addition':'Suggested deletion')+(g.who?' by '+g.who:'')+(g.date?', '+g.date:'')));if(g.note)p.append(...noteBox(g.note,grp));
 const r=el('div','r');const b=(t,c,f)=>{const k=el('button',c,t);k.type='button';k.onclick=()=>{f();p.style.display='none';dirty();relayout()};return k};
 r.append(b('Accept','ok',()=>grp.els.forEach(y=>decide(y,true))),b('Reject','',()=>grp.els.forEach(y=>decide(y,false))));p.append(r);
 const n=sugGroups().length;if(n>1){const a=el('div','all','All '+n+' in this chapter:');const l=(t,v)=>{const k=el('a',null,t);k.onclick=()=>{BODY.querySelectorAll('ins.sug,del.sug').forEach(y=>decide(y,v));p.style.display='none';dirty();relayout()};return k};a.append(l('Accept all',true),l('Reject all',false));p.append(a)}
 const q=x.getBoundingClientRect();p.style.display='block';p.style.left=Math.max(8,Math.min(q.left+scrollX,innerWidth-p.offsetWidth-12))+'px';p.style.top=(q.bottom+scrollY+6)+'px'}
// ---- suggestion cards in the margin (one per suggestion; a deletion and the words that replace it are one card)
function sugGroups(){const out=[];const all=[...BODY.querySelectorAll('ins.sug,del.sug')];
 all.forEach(x=>{const prev=out[out.length-1];if(prev&&x.tagName==='INS'&&prev.els.length===1&&prev.els[0].tagName==='DEL'&&prev.els[0].nextSibling===x&&prev.els[0].dataset.a===x.dataset.a){prev.els.push(x);return}out.push({els:[x]})});return out}
let SGON=null;
function sugCards(){let col=$('#sgcol');const host=BODY&&BODY.parentNode;if(!host)return;if(!col||col.parentNode!==host){col&&col.remove();col=el('div');col.id='sgcol';host.append(col)}
 col.innerHTML='';const G=BODY.querySelectorAll('ins.sug,del.sug').length?sugGroups():[];document.body.classList.toggle('hassug',G.length>0);
 col.style.display=document.body.classList.contains('wcm')?'':'none';
 G.forEach(g=>{const a=g.els[0];const w=RichEd.sigOf(a.dataset.a);const c=el('div','sgc');c._g=g;
  const who=el('div','who');const inn=a.closest('.fnote');who.append(el('b',null,w.who||'Suggestion'),el('span',null,(inn?'Note '+(inn.dataset.num||'')+(w.date?' · ':''):'')+(w.date||'')));
  const what=el('div','what');const q=t=>'“'+(t.length>90?t.slice(0,88)+'…':t)+'”';
  if(g.els.length===2){what.append('Replace ',el('del',null,q(g.els[0].textContent)),' with ',el('ins',null,q(g.els[1].textContent)))}
  else if(a.tagName==='INS')what.append('Add ',el('ins',null,q(a.textContent)));else what.append('Delete ',el('del',null,q(a.textContent)));
  const r=el('div','r');const b=(t,cl,yes)=>{const k=el('button',cl,t);k.type='button';k.onclick=e=>{e.stopPropagation();g.els.forEach(x=>decide(x,yes));SGON=null;dirty();relayout()};return k};
  r.append(b('Accept','ok',true),b('Reject','',false));c.append(who,what);
  const nw=RichEd.sigOf(g.els[g.els.length-1].dataset.a).note;if(nw)c.append(...noteBox(nw,g,()=>{try{layout()}catch(e){}}));c.append(r);
  c.onclick=()=>sugSel(g,true);c.onmousedown=e=>e.preventDefault();col.append(c);g.card=c});
 if(SGON){const k=G.find(g=>g.els[0]===SGON.els[0]);if(k)sugSel(k,false,true);else SGON=null}}
function sugSel(g,scroll,quiet){SGON=g;BODY.querySelectorAll('.sug.on').forEach(x=>x.classList.remove('on'));$$('#sgcol .sgc').forEach(c=>c.classList.toggle('on',c._g===g));g.els.forEach(x=>x.classList.add('on'));
 if(scroll){const r=g.els[0].getBoundingClientRect();if(r.top<BARH()||r.bottom>innerHeight)g.els[0].scrollIntoView({block:'center',behavior:'smooth'})}if(!quiet)layout()}
// the margin's filter: All, Comments, Notes, Suggestions (remembered, the same in Read)
let FLT='all';try{FLT=localStorage.getItem('ve-flt')||'all'}catch(e){}
function chips(){const c=$('#chips'),B=document.body;const has={cm:!!(BODY&&BODY.querySelector('.cmk')),fn:!!(BODY&&BODY.querySelector('.fnote')),sg:B.classList.contains('hassug')};
 const kinds=[['all','All'],['cm','Comments'],['fn','Notes'],['sg','Suggestions']].filter(k=>k[0]==='all'||has[k[0]]);
 const inM=k=>k==='cm'?B.classList.contains('wcm'):k==='fn'?B.classList.contains('wfm'):true;
 if((!has[FLT]||!inM(FLT))&&FLT!=='all'&&!B.classList.contains('wsp'))FLT='all';['cm','fn','sg'].forEach(k=>B.classList.toggle('flt-'+k,FLT===k));
 const show=(kinds.length>1||VW.place!=='side')&&!B.classList.contains('mdmode')&&!B.classList.contains('wsp');c.classList.toggle('on',show);if(!show)return;
 // a chip filters the margin; Comments and Notes also say, on hover, where they go (as in Read)
 c.innerHTML='';kinds.forEach(([k,t])=>{const b=el('button',(FLT===k?'on':'')+(inM(k)?'':' off'),t);b.type='button';b.setAttribute('aria-pressed',FLT===k);
  if(k==='cm'||k==='fn'){b.append(el('span','cv','▾'));b.setAttribute('aria-haspopup','menu');b.addEventListener('mouseenter',()=>{if(!window.NARROW)chipMenu(b,k)});b.addEventListener('mouseleave',()=>chipMenu.t=setTimeout(()=>chipMenu(null),260))}
  b.onclick=()=>{if(!inM(k)){chipMenu(b,k);return}FLT=k;try{localStorage.setItem('ve-flt',k)}catch(e){}chips();layout()};c.append(b)});
 const vb=el('button','vw','View ▾');vb.type='button';vb.title='Where notes and comments go';vb.onclick=()=>placeMenu(vb);c.append(vb);
 const r=BODY.getBoundingClientRect();c.style.left=(B.classList.contains('wm')?r.right+12:r.right-c.offsetWidth)+'px';c.style.top=BARH()+'px'}
function chipMenu(btn,k){let m=$('#chmenu');clearTimeout(chipMenu.t);if(!btn){if(m)m.classList.remove('on');return}
 if(!m){m=el('div');m.id='chmenu';m.setAttribute('role','menu');document.body.appendChild(m);m.addEventListener('mouseenter',()=>clearTimeout(chipMenu.t));m.addEventListener('mouseleave',()=>chipMenu.t=setTimeout(()=>chipMenu(null),260))}
 const opts=k==='fn'?[['margin','In the margin'],['end','At the end'],['hidden','Hidden']]:[['margin','In the margin'],['popup','Pop-up on click'],['hidden','Hidden']];
 const cur=VW[k];m.innerHTML='';m.append(el('div','mh',k==='fn'?'Notes':'Comments'));
 opts.forEach(([v,t])=>{const a=el('button',cur===v?'on':'');a.type='button';a.setAttribute('role','menuitemradio');a.setAttribute('aria-checked',cur===v);a.append(el('i',null,cur===v?'✓':''),t);if(v==='margin'&&window.NARROW){a.disabled=true;a.title='The window is too narrow for a margin';a.append(' (window too narrow)')}
  a.onclick=e=>{e.stopPropagation();const o={};o[k]=v;try{localStorage.setItem('ve-review',JSON.stringify(Object.assign({},VW,o)))}catch(x){}applyView(o);chipMenu(null)};m.append(a)});
 if(k==='cm'){const l=el('label');l.innerHTML='<input type=checkbox> Show resolved';l.firstChild.checked=VW.res==='1';l.firstChild.onchange=e=>{const o={res:e.target.checked?'1':'0'};try{localStorage.setItem('ve-review',JSON.stringify(Object.assign({},VW,o)))}catch(x){}applyView(o)};m.append(l)}
 const r=btn.getBoundingClientRect();m.style.left=Math.min(r.left,innerWidth-240)+'px';m.style.top=(r.bottom+4)+'px';m.classList.add('on')}
let NOSUG=false;try{NOSUG=localStorage.getItem('ve-nosug')==='1'}catch(e){}
function eye(){document.body.classList.toggle('nosug',NOSUG);$('#eye').setAttribute('aria-pressed',NOSUG);$('#eye span').textContent=NOSUG?'Suggestions hidden':'Suggestions shown'}
$('#eye').onclick=()=>{NOSUG=!NOSUG;try{localStorage.setItem('ve-nosug',NOSUG?'1':'0')}catch(e){}eye();layout()};eye();
function decide(x,yes){const keep=(x.tagName==='INS')===yes,h=x.parentNode;if(keep){while(x.firstChild)x.before(x.firstChild)}x.remove();
 if(h&&h.dataset&&h.dataset.whole&&!h.textContent.trim())h.remove()}   // a whole heading deleted (or its addition rejected): the heading goes
document.addEventListener('mousedown',e=>{if(!e.target.closest('#sugpop'))$('#sugpop').style.display='none'});
// the window's View options (text size, line length) are the same as in Read
let VW={fn:'margin',cm:'margin',res:'0',size:'m',width:'m',place:'side'};try{if(sessionStorage.getItem('ve-cxall')==='open')document.body.classList.add('cxopen')}catch(e){}try{Object.assign(VW,JSON.parse(localStorage.getItem('ve-review')||'{}'))}catch(e){}
function applyView(o){VW=Object.assign(VW,o||{});o=VW;try{sbpDraw()}catch(e){}const fs={s:16.5,m:18.5,l:20.5}[o.size]||18.5,col={n:32,m:36,w:41}[o.width]||36;document.documentElement.style.setProperty('--fs',fs+'px');document.documentElement.style.setProperty('--col',col+'em');document.documentElement.style.setProperty('--mdch',{n:72,m:84,w:100}[o.width]||84);
 // too narrow for the panel beside the text (as in Read): no comments, and its button says why
 const narrow=innerWidth<Math.min(col,24)*fs+64+(   // the lines may get shorter to make room, down to 24em
  parseInt(getComputedStyle(document.documentElement).getPropertyValue('--rpw'))||300)+44+32;window.NARROW=narrow;const F=document.body.classList.contains('focus')||document.body.classList.contains('sbs'),side=o.place!=='hidden'&&!narrow&&!F;document.body.classList.toggle('wsp',side);
 // one place for notes and comments: the side panel, shown or hidden (Dec 17: no margin, no pop-ups). The
 // notes' text is always at the foot of the text; with the panel hidden (or no room for it) comments are not shown
 const fn='end',cm=side?'popup':'hidden';

 const b=document.body,hasN=!!(BODY&&BODY.querySelector('.fnote')),hasC=!!(BODY&&BODY.querySelector('.cmk'));
 b.classList.toggle('wfm',fn==='margin');b.classList.toggle('wfe',fn==='end');b.classList.toggle('wfh',fn==='hidden');
 b.classList.toggle('wcm',cm==='margin');b.classList.toggle('wcp',cm==='popup');b.classList.toggle('wch',cm==='hidden');
 b.classList.toggle('wm',(fn==='margin'&&hasN)||(cm==='margin'&&hasC));b.classList.toggle('wnores',o.res!=='1');
 if(BODY&&fn!=='margin')BODY.querySelectorAll('.fnote,.cmk').forEach(x=>{if(x.classList.contains('fnote')||cm!=='margin')x.style.top=''});
 paintAnchors();layout()}
// notes and comment cards in the margin: each beside its mark or its words, none on top of another
function layout(){if(!BODY||!BODY.offsetHeight)return;const B=document.body,its=[];const br=BODY.getBoundingClientRect();const y0=e=>e.getBoundingClientRect().top-br.top;
 if(B.classList.contains('wfm')){const first={};BODY.querySelectorAll('.rfn').forEach(r=>{if(!(r.dataset.key in first))first[r.dataset.key]=r});
  BODY.querySelectorAll('.fnote').forEach(n=>{const m=first[n.dataset.key];its.push({e:n,y:m?y0(m)-4:null,on:n.classList.contains('on')})})}
 const col=$('#sgcol');if(col&&B.classList.contains('wcm')){col.style.display='';col.style.left=(BODY.offsetLeft+BODY.offsetWidth+12)+'px';col.style.top=BODY.offsetTop+'px';
  [...col.children].forEach(c=>{if(!c.offsetHeight)return;const r=c._g.els[0].getBoundingClientRect();its.push({e:c,y:r.top-br.top-4,on:SGON===c._g})})}else if(col)col.style.display='none';
 if(B.classList.contains('wcm'))BODY.querySelectorAll(':scope>.cmk').forEach(w=>{if(!w.offsetHeight)return;const r=w._r&&w._r.startContainer&&w._r.startContainer.isConnected?w._r:null;
  its.push({e:w,y:r&&r.getClientRects().length?r.getClientRects()[0].top-br.top-4:(hostOf(w)&&hostOf(w).isConnected?y0(hostOf(w)):null),on:w===CMON})});
 if(B.classList.contains('wcp'))popPlace();
 panelDraw();chips();if(!its.length){BODY.style.minHeight='';return}
 let last=0;its.forEach(i=>{if(i.y==null)i.y=last;last=i.y});its.sort((a,b)=>a.y-b.y);
 const h=its.map(i=>i.e.offsetHeight),G=8,top=new Array(its.length);let k=its.findIndex(i=>i.on);
 let bot=0;its.forEach((i,j)=>{top[j]=Math.max(i.y,bot);bot=top[j]+h[j]+G});
 if(k>=0&&top[k]>its[k].y+30){top[k]=its[k].y;for(let j=k-1;j>=0;j--)top[j]=Math.min(top[j],top[j+1]-h[j]-G);bot=top[k]+h[k]+G;for(let j=k+1;j<its.length;j++){top[j]=Math.max(its[j].y,bot);bot=top[j]+h[j]+G}}
 its.forEach((i,j)=>{i.e.style.top=Math.max(0,top[j])+'px'});BODY.style.minHeight=Math.max(0,bot-60)+'px'}
// pop-up mode: each thread's bubble in the left margin on the line of its words (side by side when two share a line),
// and its card, when open, just under those words
function popPlace(){const line={},bl=BODY.getBoundingClientRect().left;
 BODY.querySelectorAll('.cmk').forEach(w=>{const bt=w.querySelector('.cmb');if(!bt||!w.offsetParent)return;const wr=w.getBoundingClientRect();
  const r=w._r&&w._r.startContainer&&w._r.startContainer.isConnected?w._r:null;const rs=r?r.getClientRects():[];const h=hostOf(w);
  const ar=rs.length?rs[0]:(h&&h.isConnected?h.getBoundingClientRect():null);if(!ar)return;
  const key=Math.round(ar.top/4),n=line[key]=(line[key]||0)+1;
  bt.style.top=(ar.top-wr.top+Math.max(0,(Math.min(ar.height,30)-20)/2))+'px';bt.style.left=(bl-wr.left+4-(n-1)*25)+'px';
  const d=w.querySelector('.cc');if(d&&w.classList.contains('pop')){const last=rs.length?rs[rs.length-1]:ar,cw=Math.min(330,innerWidth-24);
   d.style.top=(last.bottom-wr.top+6)+'px';d.style.left=Math.max(8-wr.left,Math.min(innerWidth-cw-12,ar.left-20)-wr.left)+'px'}})}
// ---- notes and comments in a panel beside the text (the default, as in a facing translation): one list, filtered by the
// chips; a comment opens beside its words, a note is found at its mark. View ▾ moves them to the margin, pop-ups or nowhere
function placeOf(){return VW.place==='hidden'?'hidden':'side'}
function setView(o){try{localStorage.setItem('ve-review',JSON.stringify(Object.assign({},VW,o)))}catch(x){}applyView(o)}
function sidePanel(on){if(on===undefined&&placeOf()!=='hidden'&&window.NARROW){toast('The window is too narrow for the side panel: make it wider, or hide the sidebar');return}if(on===undefined)on=placeOf()==='hidden';setView({place:on?'side':'hidden'});sbpDraw()}
function sbpDraw(){const b=document.getElementById('sbp');if(!b)return;if(!b.firstChild)b.innerHTML=RichEd.icon('comment');b.setAttribute('aria-pressed',placeOf()!=='hidden')}
document.getElementById('sbp').onclick=()=>sidePanel();sbpDraw();
function placeMenu(btn){
 RichEd.popMenu(btn,[{label:'Show resolved comments',on:VW.res==='1',fn:()=>setView({res:VW.res==='1'?'0':'1'})},null,{label:'Remove resolved comments…',off:![...BODY.querySelectorAll('.cmk')].some(w=>w._b&&w._b.c&&w._b.c.resolved),fn:purge}])}
// every resolved thread out of the file in one undoable step (counted after saving: typing can change what a thread is on)
async function purge(){if(!(await save()))return;const c=await post('/read/comment',{chapter:CFG.chapter,action:'purge',dry:'1'});if(!c.ok||!c.n){toast(c.error||'No resolved comments');return}
 if(!(await ask('Remove '+(c.n===1?'the resolved comment':'the '+c.n+' resolved comments')+' from this '+(CFG.paper?'paper':'chapter')+'? Replies go too. Open comments stay.','Remove')))return;
 const j=await post('/read/comment',{chapter:CFG.chapter,action:'purge',sig:c.sig});if(!j.ok){toast(j.error||'Not saved');return}
 await load();toast(j.n===1?'Resolved comment removed':j.n+' resolved comments removed',j.undo)}
let PNON=null;
// a note's text for its card: suggested words as ins/del, a {>>comment<<} in italics, other chips as their text
function noteText(nt,out){const walk=(n,o)=>{n.childNodes.forEach(c=>{if(c.nodeType===3){o.append(c.nodeValue);return}if(c.nodeType!==1)return;
 if(c.matches('ins.sug,del.sug')){const k=el(c.tagName.toLowerCase());walk(c,k);o.append(k);const nw=RichEd.sigOf(c.dataset.a).note;if(nw&&c.tagName==='INS'||nw&&!(c.nextSibling&&c.nextSibling.matches&&c.nextSibling.matches('ins.sug')))o.append(el('span','rcm',' ['+nw+'] '));return}
 if(c.classList.contains('rraw')){const r=c.dataset.raw||'',m=/^\{>>([\s\S]*?)<<\}$/.exec(r)||/^<!--([\s\S]*?)-->$/.exec(r);o.append(m?el('span','rcm',' ['+m[1].trim()+'] '):r);return}
 if(c.classList.contains('rci')||c.classList.contains('rfn')){o.append(c.textContent);return}walk(c,o)})};walk(nt,out)}
function panelDraw(){const B=document.body;let P=$('#wside');if(!B.classList.contains('wsp')||!BODY||B.classList.contains('mdmode')){wwire();return}
 if(!P){P=el('aside');P.id='wside';P.setAttribute('aria-label','Notes and comments');P.innerHTML='<div class=sf></div><div class=sl></div><div class=sfoot>Select words and right-click → Comment (⌥⌘M).</div>';document.body.append(P);window.veGrip&&veGrip(P,'ve-rpw','left',220,600);
  P.querySelector('.sl').addEventListener('scroll',()=>wwire())}
 P.style.top=($('#bar')?$('#bar').getBoundingClientRect().bottom:40)+'px';
 const its=[],pos=n=>n&&n.isConnected?n:null;
 BODY.querySelectorAll('.cmk').forEach(w=>{const c=(w._b&&w._b.c)||{};if(c.resolved&&VW.res!=='1')return;its.push({k:'cm',e:w,at:pos(w._r&&w._r.startContainer)||hostOf(w)||w})});
 BODY.querySelectorAll('.rcmt').forEach(k=>{const fn=k.closest('.fnote');its.push({k:/^\s*<!--/.test(k.dataset.raw||'')?'cm':'sg',e:k,at:k,inl:1,inNote:!!fn,fnk:fn})});   /* CriticMarkup comments ({>>…<<}) count as suggestions */
 const first={};BODY.querySelectorAll('.rfn').forEach(r=>{if(!(r.dataset.key in first))first[r.dataset.key]=r});
 BODY.querySelectorAll('.fnote').forEach(n=>its.push({k:'fn',e:n,at:first[n.dataset.key]||n}));
 if(!B.classList.contains('nosug'))(()=>{const g=$$('#sgcol .sgc');return g.length?g:$$('#wside .sgc')})().forEach(c=>{if(c._g&&c._g.els[0]&&c._g.els[0].isConnected){const x=c._g.els[0],fn=x.closest('.fnote');its.push({k:'sg',e:c,at:fn?(first[fn.dataset.key]||fn):x,inNote:!!fn})}});
 its.forEach(i=>{if(i.fnk)i.at=first[i.fnk.dataset.key]||i.fnk}); its.sort((a,b)=>a.at===b.at?0:(a.at.compareDocumentPosition(b.at)&Node.DOCUMENT_POSITION_FOLLOWING?-1:1));
 const n={cm:0,fn:0,sg:0};its.forEach(i=>n[i.k]++);if(FLT!=='all'&&!n[FLT])FLT='all';
 if(FLT==='sg'&&its.some(i=>i.inNote)&&its.some(i=>i.k==='sg'&&!i.inNote)){const nn=its.filter(i=>i.inNote);its.splice(0,its.length,...its.filter(i=>!i.inNote),{k:'sg',e:el('div','sgh','In the notes'),at:null},...nn)}  // the text's suggestions first, then the notes'
 const sf=P.querySelector('.sf');sf.innerHTML='';[['all','All'],['cm','Comments'],['fn','Notes'],['sg','Suggestions']].filter(([k])=>k==='all'||n[k]).forEach(([k,t])=>{const b=el('button',FLT===k?'on':'',t);b.type='button';b.onclick=()=>{FLT=k;try{localStorage.setItem('ve-flt',k)}catch(e){}panelDraw()};sf.append(b)});
 sf.append(el('span','sp'));const vb=el('button','vw','View ▾');vb.type='button';vb.title='Show resolved comments';vb.onclick=()=>placeMenu(vb);sf.append(vb);
 const L=P.querySelector('.sl'),y=L.scrollTop;const fa=document.activeElement,keepTa=fa&&fa.tagName==='TEXTAREA'&&L.contains(fa)?[fa,fa.selectionStart,fa.selectionEnd]:null;L.innerHTML='';const short=t=>t.length>60?t.slice(0,58)+'…':t;
 its.filter(i=>FLT==='all'||FLT===i.k).forEach(i=>{
  if(i.k==='sg'&&!i.inl){L.append(i.e);return}
  if(i.inl){const k=i.e,d=el('div','pc cm inl'+(k.classList.contains('on')?' on':''));d.append(el('div','k','Markdown comment in the text'),el('div','tx',RichEd.dashes(cmtText(k))));
   if(!document.body.classList.contains('locked')){const rb=el('button','ed','Remove');rb.type='button';rb.onmousedown=e=>e.preventDefault();rb.onclick=e=>{e.stopPropagation();cmtRemove(k)};
    const mb=el('button','ed','Make it a comment');mb.type='button';mb.onmousedown=e=>e.preventDefault();mb.onclick=e=>{e.stopPropagation();cmtPromote(k)};const ac=el('span','acts');ac.append(mb,rb);d.querySelector('.k').append(ac)}   // the two actions go under the label together when the panel is narrow
   d._m=k;d.onmousedown=e=>e.preventDefault();d.onclick=()=>{const on=k.classList.contains('on');$$('.rcmt.on').forEach(x=>x.classList.remove('on'));if(!on){k.classList.add('on');const r=k.getBoundingClientRect();if(r.top<BARH()||r.bottom>innerHeight-40)k.scrollIntoView({block:'center',behavior:'smooth'})}panelDraw()};L.append(d);return}
  if(i.k==='cm'){const w=i.e,c=(w._b&&w._b.c)||{},E=c.entries||[],f=E[0]||{who:c.who,text:c.text,when:''};const d=el('div','pc cm'+(w===CMON?' on':'')+(c.resolved?' res':''));
   d.append(el('div','k','Comment'+(c.author?' · for the author':'')+(c.resolved?' · resolved':'')));if(c.anchor)d.append(el('div','an','on “'+short(c.anchor.replace(/\s+/g,' '))+'”'));
   // the comment chosen (in the text or here): its whole thread with Reply, Resolve, Open in Read and Delete, right in the panel
   // (the same element across redraws, so a reply being typed stays)
   if(w===CMON&&w._b){if(!w._pcc){w._pcc=card(w._b,w);w._pcc.classList.add('on')}d.append(w._pcc)}
   else{w._pcc=null;const h=el('div','who');h.append(el('b',null,f.who||'Comment'),el('i',null,(f.when||'').slice(0,10)));d.append(h,el('div','tx',RichEd.dashes(f.text)));
   if(E.length>1)d.append(el('div','nrep',(E.length-1)+(E.length>2?' replies':' reply')))}
   d.onmousedown=e=>{if(!e.target.closest('textarea'))e.preventDefault()};d.onclick=()=>{const on=w===CMON;closeCards();if(!on){w.classList.add('pop');cardOn(w,true);const t=(w._r&&w._r.startContainer&&w._r.startContainer.isConnected&&w._r.startContainer.parentElement)||hostOf(w);if(t){const r=t.getBoundingClientRect();if(r.top<BARH()||r.bottom>innerHeight-40)t.scrollIntoView({block:'center',behavior:'smooth'})}}panelDraw()};
   d._w=w;L.append(d);return}
  const nt=i.e,num=nt.dataset.num||'·';const d=el('div','pc fn'+(PNON===nt?' on':''));const kh=el('div','k');kh.append(el('span',null,'Note '+num+(nt.classList.contains('orph')?' · its mark is gone':'')));
  if(!document.body.classList.contains('locked')){const eb=el('button','ed','Edit ↓');eb.type='button';eb.title='Go to this note at the end of the text and edit it there';eb.onmousedown=e=>e.preventDefault();eb.onclick=e=>{e.stopPropagation();PNON=nt;panelDraw();toNote(nt.dataset.key,first[nt.dataset.key]||null)};kh.append(eb)}d.append(kh);
  const tx=el('div','tx');noteText(nt,tx);if(!tx.textContent.trim())tx.textContent='(empty)';d.append(tx);
  d.onmousedown=e=>e.preventDefault();d.onclick=()=>{PNON=PNON===nt?null:nt;const m=first[nt.dataset.key];if(PNON&&m){const r=m.getBoundingClientRect();if(r.top<BARH()||r.bottom>innerHeight-40)m.scrollIntoView({block:'center',behavior:'smooth'})}panelDraw()};
  d.ondblclick=()=>{nt.scrollIntoView({block:'center',behavior:'smooth'});const r=document.createRange();r.selectNodeContents(nt);r.collapse(false);const s=getSelection();s.removeAllRanges();s.addRange(r)};d.title='Click: find its mark. Edit ↓ (or double-click): edit the note';
  d._n=nt;d._m=m0(nt);L.append(d)});
 if(!L.children.length)L.append(el('div','none',FLT==='all'?'No notes or comments yet.':'None here.'));
 L.scrollTop=y;if(keepTa&&keepTa[0].isConnected){keepTa[0].focus({preventScroll:true});try{keepTa[0].setSelectionRange(keepTa[1],keepTa[2])}catch(e){}}const on=L.querySelector('.pc.on');if(on){const r=on.getBoundingClientRect(),lr=L.getBoundingClientRect();if(r.top<lr.top||r.bottom>lr.bottom)on.scrollIntoView({block:'nearest'})}
 wwire()}
function m0(nt){return BODY.querySelector('.rfn[data-key="'+CSS.escape(nt.dataset.key)+'"]')}
// "N open comments" clicked in the sidebar while editing: the panel with the comments, the first open one chosen (as cmGo in Read)
window.__cmGo=()=>{if(!BODY||document.body.classList.contains('mdmode'))return false;const w=[...BODY.querySelectorAll('.cmk')].find(w=>!((w._b&&w._b.c)||{}).resolved);if(!w)return false;
 FLT='cm';if(VW.place==='hidden'&&innerWidth>=760)setView({place:'side'});closeCards();w.classList.add('pop');cardOn(w,true);
 const t=(w._r&&w._r.startContainer&&w._r.startContainer.isConnected&&w._r.startContainer.parentElement)||hostOf(w);if(t)t.scrollIntoView({block:'center',behavior:'smooth'});panelDraw();return true};
// the line from the chosen card to its words (or its note mark)
function wwire(){let s=$('#wwire');const P=$('#wside');const card=P&&document.body.classList.contains('wsp')&&P.querySelector('.pc.on,.sgc.on');
 let rs=null,col='#C9A227';if(card&&card._w){const w=card._w;const r=w._r&&w._r.startContainer&&w._r.startContainer.isConnected?w._r:null;rs=r?[...r.getClientRects()].filter(x=>x.width>0):null}
 else if(card&&card._m){rs=[card._m.getBoundingClientRect()];col='#1F5C73'}
 else if(card&&card._g&&card._g.els.length){const x=card._g.els[card._g.els.length-1];rs=x.isConnected?[...x.getClientRects()].filter(r=>r.width>0):null;col='#2E7D4F'}   // a suggestion: from the end of its words
 if(!card||!rs||!rs.length){if(s)s.innerHTML='';return}
 const L=P.querySelector('.sl').getBoundingClientRect(),cr=card.getBoundingClientRect(),R=rs[rs.length-1];if(R.bottom<BARH()||R.top>innerHeight||cr.bottom<L.top+4||cr.top>L.bottom-4){if(s)s.innerHTML='';return}
 if(!s){s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.id='wwire';s.setAttribute('aria-hidden','true');document.body.append(s)}
 const x0=R.right+2,y1=R.top+R.height/2,x2=cr.left,y2=Math.max(L.top+8,Math.min(L.bottom-8,cr.top+Math.min(cr.height/2,28))),xm=Math.max(x0+10,x2-30);
 s.innerHTML='<path d="M'+x0+' '+y1+'H'+xm+'L'+(x2-6)+' '+y2+'H'+x2+'" fill="none" stroke="'+col+'" stroke-width="1.4" stroke-opacity=".7"/><circle cx="'+x0+'" cy="'+y1+'" r="2.6" fill="'+col+'"/>'}
addEventListener('scroll',()=>wwire(),true);addEventListener('resize',()=>wwire());
let relayH=0;function relayout(){cancelAnimationFrame(relayH);relayH=requestAnimationFrame(()=>{numberLinks();paintAnchors();sugCards();layout()})}
function numberLinks(){}
addEventListener('resize',()=>applyView());
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&(CMON||(BODY&&BODY.querySelector('.cmk.pop')))){closeCards()}});
addEventListener('message',e=>{if(e.origin!==location.origin||!e.data)return;const d=e.data;if(d.view)applyView(d.view);
 if('focus' in d){document.body.classList.toggle('focus',!!d.focus);applyView({});selWords()}
 if(d.cxall){document.body.classList.toggle('cxopen',d.cxall==='open');try{sessionStorage.setItem('ve-cxall',d.cxall)}catch(x){}layout()}
 if(d.xall&&BODY){const ns=[...BODY.querySelectorAll('.fnote')];const close=d.xall==='close'||(d.xall===1&&!ns.some(n=>n.classList.contains('col')));ns.forEach(n=>n.classList.toggle('col',close));layout()}});
// the window's Insert and View menus (desktop app) reach the editor through these
window.__flush=async()=>{const ok=await(document.body.classList.contains('mdmode')?saveMd():save());return ok&&!STALE};
window.__insert=function(k){if(k==='markdown'){const b=[...document.querySelectorAll('#vseg button')].find(x=>!x.classList.contains('on'));b&&b.click();return true}
 if(k==='xref'){xref();return true}if(k==='table'){table();return true}if(k==='grc'){markGreek();return true}if(k==='suggest'){setEMode(EMODE==='suggest'?'edit':'suggest');toast(EMODE==='suggest'?'Suggest: what you type becomes a suggestion':'Edit: what you type changes the text');return true}
 if(document.body.classList.contains('mdmode')){if(k==='cite'){mdCite();return true}if(k==='note'){mdNote();return true}toast('Switch back to Text to add a comment');return true}
 if(k==='note'){newNote();return true}if(k==='comment'){openComment();return true}
 if(k==='cite'&&ED){ED.citation();return true}
 return false};
// leaving the page (another mode, another chapter) keeps what was typed
window.addEventListener('pagehide',()=>{if(document.body.classList.contains('mdmode')&&MDE&&mde().value()!==$('#md').dataset.orig){clearTimeout(mdTimer);
  const b=new URLSearchParams({token:CFG.token,chapter:CFG.chapter,sig:MDSIG,body:mde().value()}).toString();
  fetch(A('/write/all'),{method:'POST',keepalive:b.length<60000,headers:{'Content-Type':'application/x-www-form-urlencoded'},body:b}).catch(()=>{});return}
 if(!BODY||STALE)return;clearTimeout(timer);const {out}=items();if(JSON.stringify(out)===LASTKEY)return;
 navigator.sendBeacon(A('/write/doc'),new URLSearchParams({token:CFG.token,chapter:CFG.chapter,sig:SIG,items:JSON.stringify(out)}))});
document.addEventListener('keydown',async e=>{if((e.metaKey||e.ctrlKey)&&!e.altKey&&!e.shiftKey&&e.key.toLowerCase()==='s'){e.preventDefault();await window.__flush();try{if(parent!==window)parent.postMessage({saveversion:1},location.origin);else toast('Saved')}catch(x){}}});
// ---- the whole file as Markdown
let MDSIG='';
document.querySelectorAll('#vseg button').forEach(b=>b.onclick=async()=>{const md=b.dataset.v==='md';
 if(md===document.body.classList.contains('mdmode'))return;
 if(!md&&document.body.classList.contains('locked')){rwSwitch('review');return}
 const fromRead=md&&window._mdGo,here=fromRead||whereAmI();window._mdGo=null;
 if(md){if(!(await save()))return;const t=await (await fetch(A('/write/raw?chapter='+encodeURIComponent(CFG.chapter)))).json();mde().fold(foldKinds());mde().set(t.body);MDSIG=t.sig;$('#md').dataset.orig=t.body}
 else if(mde().value()!==$('#md').dataset.orig){if(!(await saveMd()))return;await load()}
 else await load();
 document.body.classList.toggle('mdmode',md);modeHint();if(!md){applyView();relayout();bibMissing()}
 document.querySelectorAll('#vseg button').forEach(x=>x.classList.toggle('on',x===b));
 requestAnimationFrame(()=>goThere(here));if(fromRead){setTimeout(()=>goThere(here),300);setTimeout(()=>goThere(here),900)}});
// the Markdown view saves itself as well, a moment after typing stops (one save at a time; the newest text wins)
let mdTimer=0,mdSaving=null,mdAgain=false,MDUNDO='';
async function saveMd(){clearTimeout(mdTimer);if(!MDE)return true;if(mdSaving){mdAgain=true;return mdSaving}
 mdSaving=(async()=>{const t=mde().value();if(t===$('#md').dataset.orig){status('Saved');return true}
  status('Saving…');let j;try{j=await post('/write/all',{chapter:CFG.chapter,sig:MDSIG,body:t,mine:MINE})}catch(e){j={ok:false,off:true}}
  if(!j.ok){status('Not saved','err');if(j.stale)staleBar(j);else if(j.off)mdTimer=noAnswer(saveMd);else toast(j.error||'Not saved');return false}
  AWAY=false;if(STALE){STALE=false;$('#stale').style.display='none'}MDSIG=j.sig;mergedBar(j);MDUNDO=j.undo;$('#md').dataset.orig=t;status('Saved');if(j.comments_lost)toast(j.comments_lost+' comment thread(s) are no longer in the text',j.undo);return true})();
 const ok=await mdSaving;mdSaving=null;if(mdAgain){mdAgain=false;return saveMd()}return ok}
let MDE=null;function mde(){if(!MDE)MDE=MDEd.mount($('#md'),{plain:()=>localStorage.getItem('ve-mdplain')==='1',onInput:()=>{status('');clearTimeout(mdTimer);mdTimer=setTimeout(saveMd,900)},search,
 lacks:async ks=>{const j=await (await fetch(A('/bib/lib-find?keys='+encodeURIComponent(ks.join(','))))).json();if(!j.ok)throw 0;return ks.filter(k=>!j.have.includes(k))},onMissing:()=>{if(document.body.classList.contains('mdmode'))bibMissing()},
 editEntry:k=>BibEd.modal({key:k,onSaved:r=>setTimeout(()=>{if(r&&r.recited&&r.recited.n)location.reload();else mde().recheck()},450)})});return MDE}
// ⌘L, Show ▾ and the right-click menu: a line of the file by its number
async function goLine(){const n=parseInt(await askText('Go to line (1 to '+mde().lines()+')','','Go'),10);if(n>0)mde().goLine(n)}
window.__goLine=()=>{if(!document.body.classList.contains('mdmode'))return false;goLine();return true};
document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&!e.shiftKey&&!e.altKey&&e.key.toLowerCase()==='l'&&!document.querySelector('.ask-ov')&&window.__goLine())e.preventDefault()},true);
$('#mdgo').onclick=()=>{$('#mdfoldm').classList.remove('on');$('#mdfoldb').setAttribute('aria-expanded','false');goLine()};
// what folds in the Markdown view (remembered)
function foldKinds(){let o={cm:true,fm:true,fn:false,refs:true};try{Object.assign(o,JSON.parse(localStorage.getItem('ve-mdfold')||'{}'))}catch(e){}return o}
$('#mdnum').checked=MDEd.lineNumbers();$('#mdnum').onchange=e=>MDEd.lineNumbers(e.target.checked);
$$('#mdfoldm input[data-k]').forEach(i=>{i.checked=!foldKinds()[i.dataset.k];i.onchange=()=>{const o=foldKinds();o[i.dataset.k]=!i.checked;localStorage.setItem('ve-mdfold',JSON.stringify(o));mde().fold(o)}});
$('#mdtidyb').onclick=e=>{e.stopPropagation();const on=!$('#mdtidym').classList.contains('on');$('#mdtidym').classList.toggle('on',on);$('#mdtidyb').setAttribute('aria-expanded',on)};
$$('#mdtidym button[data-w]').forEach(b=>b.onclick=()=>{$('#mdtidym').classList.remove('on');tidyNotes(b.dataset.w)});
async function tidyNotes(w){const b={dataset:{w}};const t=mde().value();const j=await post('/write/tidy-notes',{chapter:CFG.chapter,where:w,body:t});
 if(!j.ok){toast(j.error||'Could not move the notes');return}if(!j.changed){toast('The notes are already in place');return}
 const key=mde().topKey(BARH());mde().set(j.body);if(key)mde().goKey(key,true);MDUNDO='';await saveMd();toast(b.dataset.w==='para'?'Note texts moved under their paragraphs':'Note texts moved to the end',MDUNDO)}
$('#mdplain').checked=localStorage.getItem('ve-mdplain')==='1';$('#mdplain').onchange=e=>localStorage.setItem('ve-mdplain',e.target.checked?'1':'0');
$('#mdfoldb').onclick=e=>{e.stopPropagation();const on=!$('#mdfoldm').classList.contains('on');$('#mdfoldm').classList.toggle('on',on);$('#mdfoldb').setAttribute('aria-expanded',on)};
document.addEventListener('mousedown',e=>{if(!e.target.closest('.fdw')){$('#mdfoldm').classList.remove('on');$('#mdtidym').classList.remove('on');$('#mdfoldb').setAttribute('aria-expanded','false')}});
document.addEventListener('keydown',e=>{if(e.key==='Escape'){$('#mdfoldm').classList.remove('on');$('#mdtidym').classList.remove('on')}});
// the same place in the other view: the paragraph at the top of the window (or the one with the caret), found by its first words
const BARH=()=>($('#bar')?$('#bar').getBoundingClientRect().bottom:40)+8;
function whereAmI(){if(document.body.classList.contains('mdmode')){if(!MDE)return null;const k=mde().topKey(BARH());return k?{key:k,top:BARH()}:null}
 const s=getSelection();if(s.rangeCount&&$('#doc').contains(s.anchorNode)){const b=(s.anchorNode.nodeType===1?s.anchorNode:s.anchorNode.parentElement).closest('p,h1,h2,h3,h4,li');if(b){const r=b.getBoundingClientRect();if(r.top>0&&r.bottom<innerHeight)return {key:MDEd.keyOf(b.textContent,false),top:r.top}}}
 const t=MDEd.pageTopKey($('#doc'),BARH());return t}
function goThere(h){if(h&&h.at&&BODY&&!document.body.classList.contains('mdmode')){const n=t=>t.replace(/\s+/g,' ').trim();const w=n(h.at);
  const b=[...BODY.children].find(e=>/^H[1-6]$/.test(e.tagName)&&n(e.textContent)===w)||[...BODY.children].find(e=>n(e.textContent).startsWith(w));
  if(b){scrollTo(0,scrollY+b.getBoundingClientRect().top-h.top);b.classList.add('flash');setTimeout(()=>b.classList.remove('flash'),1600);return}}
 if(!h||!h.key)return;if(document.body.classList.contains('mdmode'))mde().goKey(h.key,true,h.top);else MDEd.pageGoKey($('#doc'),h.key,h.top)}
// and between Read and Edit (another page): kept for a moment in this window's session storage
addEventListener('pagehide',()=>{try{const h=window._goto||whereAmI();if(h)sessionStorage.setItem('ve-pos',JSON.stringify(Object.assign(h,{ch:CFG.chapter,from:'write',t:Date.now()})))}catch(e){}});
function cameFrom(){const at=new URLSearchParams(location.search).get('at');if(at)return {key:MDEd.keyOf(at,false),top:BARH()+40,at};try{const p=JSON.parse(sessionStorage.getItem('ve-pos')||'null');if(p&&p.ch===CFG.chapter&&p.from!=='write'&&Date.now()-p.t<20000){sessionStorage.removeItem('ve-pos');return p}}catch(e){}return null}
function mdCite(){MDEd.citeBox($('#mdcite'),search,raw=>mde().insert(raw),(q,done)=>BibEd.modal({new:true,q:q||'',onSaved:r=>done(r.key)}))}
function mdNote(){mde().newNote()}
$('#mdcite').onclick=mdCite;$('#mdnote').onclick=mdNote;$('#mdref').onclick=()=>xref();
$('#mdgrk').onclick=()=>{const ta=$('#md'),a=ta.selectionStart,b=ta.selectionEnd;if(a===b){toast('Select the Greek words first');return}const t=ta.value.slice(a,b);
 const m=/^\[([\s\S]*)\]\{lang="?grc"?\}$/.exec(t);ta.focus();ta.setRangeText(m?m[1]:'['+t+']{lang=grc}',a,b,'select');ta.dispatchEvent(new Event('input'))};

// ---- links inside the book (xrefs.py): hovering one peeks at what it points to (a section of a facing text, with both
// sides; a heading or a marked place in any chapter); ⌘-click opens it. A lemma whose words left its section is flagged.
let XPK=null,XPT=0;
const isIn=a=>a&&a.dataset&&/^#(?!fn-)/.test(a.dataset.url||'');
function xpHide(){const p=$('#xpeek');if(p)p.classList.remove('on');XPK=null}
function lemWords(a){const h=a.closest('h1,h2,h3,h4,h5,h6');if(!h||!/lemma/.test(h.dataset.suf||''))return '';return h.textContent.replace(a.textContent,'').trim()}
function xpOpen(j){let go=null;try{go=parent.__go}catch(e){}const u=j.kind==='sec'?'/facing/'+encodeURIComponent(j.part.split('/').pop())+'?at='+encodeURIComponent(j.id):'/write/'+encodeURIComponent(j.chapter)+'?at='+encodeURIComponent(j.text||'');
 if(typeof go==='function')go(u);else location.href=A(u)}
async function xpShow(a){if(XPK===a&&$('#xpeek.on'))return;XPK=a;const id=a.dataset.url.slice(1);
 const w=lemWords(a),j=await fetch(A('/xref/peek?id='+encodeURIComponent(id)+(w?'&words='+encodeURIComponent(w):''))).then(r=>r.json()).catch(()=>null);if(XPK!==a||!j)return;
 let p=$('#xpeek');if(!p){p=el('div');p.id='xpeek';document.body.append(p);p.onmouseenter=()=>clearTimeout(XPT);p.onmouseleave=()=>{XPT=setTimeout(xpHide,250)};p.addEventListener('mousedown',e=>e.preventDefault())}
 p.innerHTML='';const k=el('div','k');p.append(k);const act=el('div','act');const btn=(t,f)=>{const b=el('button',null,t);b.type='button';b.onclick=e=>{e.stopPropagation();xpHide();f()};act.append(b)};
 if(!j.ok){k.textContent=j.error||'Not found';k.style.color='#8A2A1B'}
 else if(j.kind==='sec'){k.append(el('b',null,j.id),' in '+j.title);const two=el('div','two'),L=el('div'),R=el('div');L.lang=j.langs.left;R.lang=j.langs.right;
  XPeek.fill(L,j.blocks.left,'(no '+j.names.left+' yet)');XPeek.fill(R,j.blocks.right,'(no '+j.names.right+' yet)');two.append(L,R);p.append(two);
  btn('Open in the text →',()=>xpOpen(j));btn('Side by side',()=>sbsOpen(j))}
 else{k.append(el('b',null,j.kind==='heading'?'Heading':'Marked place'),' in '+j.where);p.append(el('div','h',RichEd.dashes(j.text||j.id)));if(j.snippet)p.append(el('div','tx',j.snippet));btn('Open →',()=>xpOpen(j))}
 if(act.children.length)p.append(act);p.classList.add('on');const r=a.getBoundingClientRect();let top=r.bottom+6;if(top+p.offsetHeight>innerHeight-10)top=Math.max(8,r.top-p.offsetHeight-6);
 p.style.top=top+'px';p.style.left=Math.max(8,Math.min(innerWidth-p.offsetWidth-10,r.left-10))+'px'}
document.addEventListener('mouseover',e=>{const a=e.target.closest&&e.target.closest('#doc a[data-url]');if(e.target.closest&&e.target.closest('#xpeek'))return;clearTimeout(XPT);
 if(isIn(a))XPT=setTimeout(()=>xpShow(a),300);else if($('#xpeek.on'))XPT=setTimeout(xpHide,300)});
document.addEventListener('click',e=>{const a=e.target.closest&&e.target.closest('#doc a[data-url]');if(!isIn(a)||!(e.metaKey||e.ctrlKey))return;e.preventDefault();e.stopPropagation();
 fetch(A('/xref/peek?id='+encodeURIComponent(a.dataset.url.slice(1)))).then(r=>r.json()).then(j=>{if(j.ok)xpOpen(j);else toast(j.error)})},true);
document.addEventListener('mousedown',e=>{if(!e.target.closest('#xpeek'))xpHide()});
function xinMark(){if(!BODY)return;BODY.querySelectorAll('a[data-url]').forEach(a=>a.classList.toggle('xin',isIn(a)&&!a.closest('[data-suf*=lemma]')))}
async function lemFlags(){xinMark();if(!BODY||!BODY.querySelector('[data-suf*=lemma]'))return;const j=await fetch(A('/commentary/check')).then(r=>r.json()).catch(()=>null);if(!j||!j.ok)return;
 BODY.querySelectorAll('[data-warn]').forEach(h=>delete h.dataset.warn);
 j.problems.filter(x=>x.chapter===CFG.chapter).forEach(x=>{const h=[...BODY.querySelectorAll('[data-suf*=lemma]')].find(h=>{const a=h.querySelector('a[data-url]');return a&&a.dataset.url==='#'+x.id&&h.textContent.includes(x.words)});
  if(h)h.dataset.warn=x.problem==='gone'?'no section '+x.id:'words not found in '+x.id})}
// Side by side: the text in a column beside the commentary, following the lemma at the top of the screen
let SBSID='';
function sbsOpen(j){let s=$('#sbs');if(!s){s=el('aside');s.id='sbs';const x=el('button','x','Close ×');x.type='button';x.onclick=()=>{document.body.classList.remove('sbs');applyView({});layout()};const f=el('iframe');f.title='The text';s.append(x,f);document.body.append(s);window.veGrip&&veGrip(s,'ve-sbw','left',320,4000,.7)}
 s.style.top=($('#bar')?$('#bar').getBoundingClientRect().bottom:40)+'px';const f=s.querySelector('iframe');const u='/facing/'+encodeURIComponent(j.part.split('/').pop())+'?embed=1';
 if(!f.src.includes(u))f.src=A(u)+'#'+encodeURIComponent(j.id);else f.contentWindow.postMessage({goto:j.id},location.origin);SBSID=j.id;document.body.classList.add('sbs');applyView({});layout()}
addEventListener('scroll',()=>{if(!document.body.classList.contains('sbs'))return;clearTimeout(sbsOpen.t);sbsOpen.t=setTimeout(()=>{const lim=innerHeight*.4;let id='';
 BODY.querySelectorAll('[data-suf*=lemma] a[data-url]').forEach(a=>{if(a.getBoundingClientRect().top<lim)id=a.dataset.url.slice(1)});
 if(id&&id!==SBSID){SBSID=id;const f=$('#sbs iframe');if(f)f.contentWindow.postMessage({goto:id},location.origin)}},150)},{passive:true});
// Insert ▸ Cross-reference… and Table…: at the caret in either view
function xref(old){const md=!old&&document.body.classList.contains('mdmode');   // old: {r: the cross-reference to replace (Change…), pre: the "Cf. " before it}
 const s0=getSelection();let R=old?old.r:(!md&&s0.rangeCount&&BODY.contains(s0.anchorNode)?s0.getRangeAt(0).cloneRange():null);   // the caret, before the picker takes the focus
 let cap=false;
 XRef.crossRef($('#bar'),async()=>md?mde().value():(await (await fetch(A('/write/raw?chapter='+encodeURIComponent(CFG.chapter)))).json()).body,t=>{if(md){mde().insert(t);return}
  if(R&&BODY.contains(R.startContainer)&&R.startContainer!==BODY){BODY.focus({preventScroll:true});if(old){if(old.pre&&/^(cf\.|see)\s/i.test(t)){R.setStart(old.pre.n,old.pre.at);cap=/^[A-Z]/.test(old.pre.s)}   // the new one brings its own "cf."
   R.deleteContents();R.collapse(true);if(cap)t=t[0].toUpperCase()+t.slice(1)}const s=getSelection();s.removeAllRanges();s.addRange(R)}
  else{toast('Click in the text where the reference goes, then try again');return}
  ED.insertMd(t);numberNotes();dirty()},{book:CFG.paper?null:A('/xref/targets'),chapter:CFG.chapter,labels:(typeof D!=='undefined'&&D&&D.labels)||{}})}
// a cross-reference in the text (a link inside the book: a note, a heading, a marked place) is one piece: the caret goes
// round it, also when it ends a note (a zero-width space after it gives the caret somewhere to stand; reading drops it).
// Clicking it offers Go there · Change… · Remove; ⌘-click still opens it.
function xrAtoms(){if(!BODY)return;BODY.querySelectorAll('a[data-url^="#"]').forEach(a=>{a.contentEditable='false';a.classList.add('xr');const n=a.nextSibling;if(!n||(n.nodeType===3&&!n.nodeValue))a.after('\u200b')})
 // a paragraph that ends in a note mark (or another piece that cannot be typed in) has nowhere after it for the caret:
 // a click in the empty space after its last line put the caret at the top right of the paragraph (Safari). A zero-width
 // space after it gives the caret its place; it is not part of the text (the editor drops it when it reads the paragraph).
 BODY.querySelectorAll('[contenteditable=false]').forEach(a=>{if(!/^(SPAN|A|DEL|INS|SUP|MARK|EM|STRONG)$/.test(a.tagName)||!a.parentElement||a.parentElement.closest('[contenteditable=false]')||!a.parentElement.closest('p,li,h1,h2,h3,h4,h5,h6,td,th'))return;
  const n=a.nextSibling;if(!n||(n.nodeType===3&&!n.nodeValue)||(n.nodeType===1&&n.tagName==='BR'))a.after('\u200b')})}
function xrRange(a){a.parentNode.normalize();const r=document.createRange();r.setStartBefore(a);r.setEndAfter(a);const t=a.previousSibling;let pre=null;   // the link and the "n. " / "p. " before it; pre: a "cf. " / "see " before that
 if(t&&t.nodeType===3){const m=/((?:cf\.|see)\s+)?((?:nn?\.|pp?\.)\s*)?$/i.exec(t.nodeValue);if(m[2])r.setStart(t,t.nodeValue.length-m[2].length);if(m[1])pre={n:t,at:m.index,s:m[1]}}
 return {r,pre}}
function xrWhat(a){const u=a.dataset.url;if(/^#fn-/.test(u))return 'Note '+(a.dataset.fnum||u.slice(4));if(/^#pg-/.test(u))return 'The marked place “'+u.slice(4)+'” (its page)';
 const h=[...BODY.querySelectorAll('h1,h2,h3,h4,h5,h6')].find(h=>h.id===u.slice(1));return h?'The heading “'+h.textContent.trim()+'”':'“'+u.slice(1)+'”'}
// what a cross-reference points to when it is in this chapter: a heading ({#id}, or the id pandoc gives its words) or a
// marked place []{#pg-KEY}; null when it is elsewhere in the book
function xrLocal(u){const id=decodeURIComponent(u.slice(1)),key=id.replace(/^(pgs|pg|pp)-/,'');if(!BODY)return null;
 const mk=[...BODY.querySelectorAll('.rraw')].find(r=>(r.dataset.raw||'').includes('{#pg-'+key+'}'))||[...BODY.querySelectorAll('.rlang.mk')].find(r=>(r.dataset.attr||'').split(/[{}\s]/).includes('#pg-'+key));if(mk)return mk;
 const seen={};for(const h of BODY.querySelectorAll('h1,h2,h3,h4,h5,h6')){const m=/#([\w:.-]+)/.exec(h.dataset.suf||'');let hid=m?m[1]:(window.XRef?XRef.autoId(h.textContent.trim()):'');
  if(hid in seen)hid=hid+'-'+(++seen[hid]);else seen[hid]=0;if(hid===id||hid===key)return h}
 return null}
function xrPop(a){const p=$('#sugpop');p.innerHTML='';xpHide();const u=a.dataset.url;
 p.append(el('div','w','Cross-reference'),el('div','snote',xrWhat(a)));const r=el('div','r');
 const b=(t,c,f)=>{const x=el('button',c,t);x.type='button';x.onclick=()=>{p.style.display='none';f()};r.append(x)};
 b('Go there','',()=>{if(/^#fn-/.test(u))toNote(u.slice(4),a);else if(xrLocal(u)){const t=xrLocal(u);t.scrollIntoView({block:'center',behavior:'smooth'});backTo(a,'↑ Back to the cross-reference')}else fetch(A('/xref/peek?id='+encodeURIComponent(u.slice(1)))).then(r=>r.json()).then(j=>{if(j.ok)xpOpen(j);else toast(j.error)})});
 if(!document.body.classList.contains('locked')){
  b('Remove','',()=>{const x=xrRange(a),R=x.r;if(x.pre)R.setStart(x.pre.n,x.pre.at);const par=R.startContainer.nodeType===3?R.startContainer.parentNode:R.startContainer;R.deleteContents();
   par.normalize();[R.startContainer].forEach(n=>{if(n.nodeType===3)n.nodeValue=n.nodeValue.replace(/([^\s\u200b])[ \u00a0\u200b]{2,}(?=\S)/g,'$1 ').replace(/ \u200b?([.,;:)])/g,'$1')});   // the spaces left either side
   numberNotes();dirty()});
  b('Change…','ok',()=>xref(xrRange(a)))}
 p.append(r);const q=a.getBoundingClientRect();p.style.display='block';p.style.left=Math.max(8,Math.min(q.left+scrollX,innerWidth-p.offsetWidth-12))+'px';p.style.top=(q.bottom+scrollY+6)+'px'}
// the last place of the caret in the text: a click in the table picker, or the menu bar, takes the caret away
let CARET=null;function caretKeep(){const s=getSelection();if(s.rangeCount&&BODY&&BODY.contains(s.anchorNode))CARET=s.getRangeAt(0).cloneRange()}
function caretBlock(){if(!CARET||!BODY.contains(CARET.startContainer))return null;const n=CARET.startContainer;return n===BODY?BODY.children[Math.min(CARET.startOffset,BODY.children.length-1)]||null:topOf(n)}
// a table at the caret: in place of an empty line (which stays below it), before a paragraph the caret is at the start of, otherwise after the paragraph
function tableAt(md){caretKeep();let b=caretBlock();
 if(b&&/\b(fnote|fgrp|notes-h)\b/.test(b.className)){const n=CARET.startContainer,f=(n.nodeType===1?n:n.parentElement).closest('.fnote'),m=f&&BODY.querySelector('.rfn[data-key="'+CSS.escape(f.dataset.key)+'"]');b=m?topOf(m):null}   // in a note: at the paragraph it is on
 if(!b){toast('Click in the text where the table goes, then try again');return false}
 const w=source({kind:'source',what:'table',md});delete w.dataset.n;delete w.dataset.sig;w._new=true;w._md=md;
 const r=document.createRange();r.selectNodeContents(b);let start=false;if(b.contains(CARET.startContainer)&&!b.classList.contains('wfix')){r.setEnd(CARET.startContainer,CARET.startOffset);start=!r.toString().replace(/\u200b/g,'')&&!r.cloneContents().querySelector('.rfn,.rci,.rraw,img')}
 histStep(()=>{if(start)b.before(w);else{let at=b;while(at.nextElementSibling&&at.nextElementSibling.classList.contains('cmk'))at=at.nextElementSibling;at.after(w);
   const x=w.nextElementSibling;if(!x||x.tagName!=='P'){const p=el('p');p.append(el('br'));w.after(p)}}   // somewhere to go on typing
  numberNotes();dirty();relayout()});return w}
function tableCut(w){if(document.body.classList.contains('locked')||!w.isConnected)return;const ok=x=>x&&!x.classList.contains('wfix')&&!/\b(fnote|fgrp)\b/.test(x.className);
 let to=w.nextElementSibling,end=0;while(to&&!ok(to))to=to.nextElementSibling;if(!to||/^H[1-6]$/.test(to.tagName)){let p=w.previousElementSibling;while(p&&!ok(p))p=p.previousElementSibling;if(p){to=p;end=1e9}}
 histStep(()=>{if(!to){to=el('p');to.append(el('br'));w.after(to)}w.remove();noteSync();numberNotes();BODY.focus({preventScroll:true});caretTo(to,end);dirty();relayout()})}
// a pipe table that is pasted (one cut or copied here, or from a Markdown file) comes in as a table
function tablePaste(e){const t=e.target&&e.target.nodeType===1?e.target:e.target&&e.target.parentElement;if(!e.clipboardData||(t&&t.closest('.wfix,.fnote'))||!window.TabEd)return;
 const x=e.clipboardData.getData('text/plain').replace(/\r\n?/g,'\n').trim();if(!/^\|/.test(x)||!TabEd.parse(x))return;e.preventDefault();e.stopPropagation();const w=tableAt(x);if(w&&w._tab)w._tab.goTo(null)}
function table(){const md=document.body.classList.contains('mdmode');
 XRef.table($('#bar'),t=>{if(md){const ta=$('#md');const p=ta.selectionEnd,v=ta.value,e=v.indexOf('\n\n',p);const at=e<0?v.length:e;ta.setSelectionRange(at,at);mde().insert('\n\n'+t+(e<0?'\n':''));return}
  const w=tableAt(t);if(w&&w._tab){w._tab.focus(0,0);toast('Table added: type in its cells; Tab and Enter move between them')}})}
if(RO)document.body.classList.add('locked');modeHint();

load().then(()=>{const p=cameFrom();if(/[?&]view=md\b/.test(location.search)){window._mdGo=p;document.querySelector('#vseg button[data-v=md]').click()}   // opened straight into Markdown: the place the Text view was at
 else if(p){setTimeout(()=>goThere(p),150);setTimeout(()=>goThere(p),700)}});
</script></body></html>"""
