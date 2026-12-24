"""reader.py --- the Read view and the Changes view: a chapter on screen with footnotes and comments as margin layers.

The chapter's markdown is rendered by pandoc with the volume's own filters and citation style; the <!-- REVIEW ... -->
comment blocks are lifted out first and passed to the page as data, so the text stays clean and the comments sit in
their own layer, like Word's review pane. Footnotes move from the foot of the page into a margin column.

Comments can be answered and resolved from the page: that writes the chapter file (a reply is one more indented
message in the block, resolving adds the [RESOLVED] flag the Word round trip already uses).

The Changes view is the same page for a pair of texts (before -> after): changed words are marked in the running text,
new/removed paragraphs are boxed, comments and notes are flagged, the reference list shows what came and went.
"""
from __future__ import annotations

import difflib
import hashlib
import html
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import paths as P

import anchors as AN
import friendly as FR
import richapi as RA
import reviewunits as RU
import undo as UN

REVIEW_RE = re.compile(r"<!--\s*REVIEW(?:-AUTHOR)?\b(?P<head>[^\n]*)\n(?P<body>.*?)-->", re.S)
ENTRY_RE = re.compile(r"^(?P<ind>\s*)-\s+\*\*(?P<who>.+?)\*\*\s*\((?P<when>[^)]*)\)\s*(?P<res>\[RESOLVED\])?\s*:\s?(?P<text>.*)$", re.I)
FROM = "markdown+smart+footnotes+fenced_divs+bracketed_spans+mark"
# the volume's own filters, in the order the Word/PDF builds use, minus the ones that only matter for those formats
# (chapter header, review comments, first-paragraph). keywordbib stands in for citeproc, and footnote-citation-brackets
# runs after it, so citations inside notes come out bare, exactly as in the exported Word file.
FILTERS = ["centered", "blockquote-indent", "fnref", "pageref", "typedbib", "keywordbib", "footnote-citation-brackets"]
_CACHE: dict = {}
MARK = {"ins": ("", ""), "del": ("", "")}


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _pandoc(args: list[str], text: str, cwd: Path, env: dict | None = None) -> str:
    r = subprocess.run(["pandoc", *args], input=text, capture_output=True, text=True, cwd=cwd, timeout=120, env=env)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-600:] or "pandoc failed")
    return r.stdout


def _yaml_value(root: Path, key: str) -> str | None:
    p = root / "project.yaml"
    m = re.search(rf"^{key}:\s*(\S+)", p.read_text(encoding="utf-8"), re.M) if p.exists() else None
    return m.group(1).strip("'\"") if m else None


# --------------------------------------------------------------------------------------------- comments ---

def parse_comments(md: str) -> tuple[str, list[dict]]:
    """(markdown with every REVIEW block replaced by a marker block, [comment, ...]). `idx` is the block's number among
    all REVIEW blocks of the file, which is how a reply or resolve finds it again."""
    out: list[dict] = []
    n = [-1]

    def sub(m: re.Match) -> str:
        n[0] += 1
        head = m["head"].strip()
        ents: list[dict] = []
        for ln in m["body"].splitlines():
            e = ENTRY_RE.match(ln)
            if e:
                ents.append({"who": e["who"], "when": e["when"], "reply": len(e["ind"]) > 0, "resolved": bool(e["res"]), "lines": [e["text"]]})
            elif ents:
                ents[-1]["lines"].append(re.sub(r"^ {1,6}", "", ln))
        if not ents:
            return m.group(0)
        a = re.search(r'anchored to:\s*"(.*)"(?:\s*\((\d+)\))?\s*$', head)
        note = re.match(r"on\s+\[\^([^\]\s]+)\]", head)
        out.append({"idx": n[0], "anchor": a.group(1) if a else "", "occ": int(a.group(2)) if a and a.group(2) else 1, "top": not a and not note, "note": note.group(1) if note else "",
                    "author_facing": m.group(0).lstrip("<!- \t").startswith("REVIEW-AUTHOR"),
                    "entries": ents, "resolved": ents[0]["resolved"], "sig": md5(m.group(0)), "raw": m.group(0)})
        return f'\n\n<div class="rvmark" data-i="{len(out) - 1}"></div>\n\n'

    return REVIEW_RE.sub(sub, md), out


_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")


def _lists_apart(text: str) -> str:
    """Pandoc starts a list only after a blank line; comments are written with list lines straight under a sentence."""
    out, prev = [], ""
    for ln in text.split("\n"):
        if _ITEM.match(ln) and prev.strip() and not _ITEM.match(prev) and not prev.startswith((" ", "\t")):
            out.append("")
        out.append(ln)
        prev = ln
    return "\n".join(out)


def _comment_html(comments: list[dict], root: Path, env: dict | None) -> None:
    for c in comments:
        for e in c["entries"]:
            body = "\n".join(e.pop("lines")).strip("\n")
            e["html"] = _pandoc(["-f", FROM, "-t", "html5"], _lists_apart(re.sub(r"(?m)^  ", "", body)), root, env)
        c.pop("raw", None)


def _git_name(root: Path) -> str:
    try:
        r = subprocess.run(["git", "config", "user.name"], cwd=root, capture_output=True, text=True, timeout=10)
        if r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    try:                                      # no Git name (a project without version history): the name in App settings
        import prefs as PF
        return PF.get().get("name") or "Editor"
    except Exception:  # noqa: BLE001
        return "Editor"


BM = '<span class="bm" data-b="%d"></span>'
BMK = '<span class="bm" data-b="%d" data-k="%s"></span>'
_PLAIN_START = re.compile(r"[A-Za-z0-9“\"'‘(\[*_\\]")
_NOT_PLAIN = ("<", ":::", "|", ">", "- ", "* ", "+ ", "```", "~~~", "---", "***", "___")


def _mark_blocks(raw: str) -> str:
    """Put an empty marker at the start of every paragraph, heading and footnote, numbered like reviewunits.parse_blocks,
    so the page can offer to edit exactly that block of the file."""
    out, fence = [], False
    for i, b in enumerate(RU.parse_blocks(raw)):
        body = b.body
        fences = len(re.findall(r"(?m)^\s*(```|~~~)", body))
        if body.strip() and not fence:
            c = RU._cls(body)
            if c == "text" and not body.startswith(_NOT_PLAIN) and _PLAIN_START.match(body) and not re.match(r"\d+[.)]\s", body):
                body = BM % i + body
            elif c == "heading" and re.match(r"#{1,6}\s", body):
                body = re.sub(r"^(#{1,6}\s+)", lambda m: m.group(1) + BM % i, body, count=1)
            elif c == "footnote":                          # notes may follow each other in one block: mark each
                body = re.sub(r"(?m)^([ \t]{0,3}\[\^([^\]\s]+)\]:[ \t]*)", lambda m: m.group(1) + BMK % (i, m.group(2)), body)
        if fences % 2:
            fence = not fence
        out.append(body + b.tail)
    return "".join(out)


def _block(S, v: dict, cid: str, n: str):
    root = Path(v["path"])
    p = P.chapter_file(root, cid)
    if not S.ID_RE.match(cid) or not p.exists():
        return None, None, "no such chapter"
    raw = p.read_bytes().decode("utf-8")
    B = RU.parse_blocks(raw)
    try:
        b = B[int(n)]
    except (ValueError, IndexError):
        return None, None, "that paragraph is no longer in the chapter; reload the page"
    if RU._cls(b.body) not in ("text", "heading", "footnote"):
        return None, None, "this block cannot be edited here"
    return p, (B, int(n)), ""


def block_get(S, v: dict, q: dict) -> dict:
    g = lambda k: (q.get(k) or [""])[0]  # noqa: E731
    p, bl, err = _block(S, v, g("chapter"), g("n"))
    if err:
        return {"ok": False, "error": err}
    B, i = bl
    c = RU._cls(B[i].body)
    if g("key"):                                       # one note out of a block that holds several
        sp = RA.def_spans(B).get(g("key"))
        if not sp or sp[0] != i:
            return {"ok": False, "error": "that note is no longer there; reload the page"}
        text = B[i].body[sp[1]:sp[2]]
        out = {"ok": True, "body": text, "sig": md5(B[i].body), "kind": "note"}
        out.update(RA.block_extras(Path(v["path"]), B, i, text))
        out["notes"] = {}
        return out
    out = {"ok": True, "body": B[i].body, "sig": md5(B[i].body), "kind": {"text": "paragraph", "heading": "heading", "footnote": "footnote"}[c]}
    out.update(RA.block_extras(Path(v["path"]), B, i))
    return out


def block_save(S, v: dict, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    p, bl, err = _block(S, v, g("chapter"), g("n"))
    if err:
        return {"ok": False, "error": err}
    B, i = bl
    if md5(B[i].body) != g("sig"):
        return {"ok": False, "error": "the chapter changed since this page was drawn; reload it first"}
    new = g("body").replace("\r\n", "\n").strip("\n")
    if g("key"):
        sp = RA.def_spans(B).get(g("key"))
        if not sp or sp[0] != i:
            return {"ok": False, "error": "that note is no longer there; reload the page"}
        if not new.strip():
            return {"ok": False, "error": "the note is empty"}
        B[i] = RU.Block(B[i].body[:sp[1]] + new + B[i].body[sp[2]:], B[i].tail)
        uid = UN.write(Path(v["path"]), p, "".join(b.body + b.tail for b in B).encode("utf-8"), f"edited a note of {g('chapter')}", g("chapter"))
        _CACHE.clear()
        return {"ok": True, "undo": uid, "moved": [], "notes_added": []}
    if not new.strip():
        return {"ok": False, "error": "the text is empty (to remove a paragraph, delete it in the chapter file)"}
    if RU._cls(B[i].body) == "footnote" and not re.match(r"\[\^[^\]]+\]:", new.lstrip()):
        return {"ok": False, "error": "a footnote has to keep its [^key]: label at the start"}
    old = B[i].body
    try:
        payload = json.loads(g("notes") or "{}")
        nsig = json.loads(g("nsig") or "{}")
    except ValueError:
        return {"ok": False, "error": "the notes could not be read; reload the page"}
    err = RA.apply_notes(B, i, payload, nsig)
    if err:
        return {"ok": False, "error": err}
    B[i] = RU.Block(new, B[i].tail)
    moved = AN.follow_edit(B, i, old, new) if RU._cls(old) in ("text", "heading") else []
    wrote = RA.add_notes(B, i, payload.get("added") or []) if RU._cls(old) != "footnote" else []
    RA.drop_notes(B, payload.get("dropped") or [])
    uid = UN.write(Path(v["path"]), p, "".join(b.body + b.tail for b in B).encode("utf-8"), f"edited a paragraph of {g('chapter')}", g("chapter"))
    _CACHE.clear()
    return {"ok": True, "undo": uid, "moved": [{"from": a, "to": b} for a, b in moved], "notes_added": wrote}


_Q = {"\u2018": "'", "\u2019": "'", "\u201b": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00a0": " "}


def _fold_sel(t: str) -> str:
    t = "".join(_Q.get(c, c) for c in t).replace("\u2026", "...")
    t = re.sub(r"-+", "-", t)
    return " ".join(t.split())


def _fold_src(src: str) -> tuple[str, list[int]]:
    """The source text as it reads on the page (markup characters dropped, quotes and dashes unified), with the
    position in `src` of each character."""
    out: list[str] = []
    pos: list[int] = []
    i = 0
    while i < len(src):
        c = src[i]
        if c in "*_\\":
            i += 1
            continue
        if c.isspace():
            if out and out[-1] != " ":
                out.append(" "); pos.append(i)
            i += 1
            continue
        c2 = _Q.get(c, c)
        if c2 == "-":
            j = i
            while j < len(src) and src[j] == "-":
                j += 1
            out.append("-"); pos.append(i)
            i = j
            continue
        if c == "\u2026":
            for _ in range(3):
                out.append("."); pos.append(i)
            i += 1
            continue
        out.append(c2); pos.append(i)
        i += 1
    return "".join(out), pos


def _find_span(src: str, sel: str):
    """Start and end in `src` of the text a reader selected on the page, or an error string. The two ends are matched
    separately, so citations and footnote marks inside the selection (which read differently in the source) are fine."""
    f, pos = _fold_src(src)
    s = _fold_sel(sel)
    if len(s) < 3:
        return "select a little more text"
    w = s.split(" ")
    head, tail = " ".join(w[:3]), " ".join(w[-3:])
    k = len(head)
    a = [m.start() for m in re.finditer(re.escape(head), f)]
    if not a:
        return "could not find that text in the paragraph's source (is it part of a citation or a formatted passage?)"
    if len(a) > 1 and len(w) <= 3:
        return "that passage occurs more than once in the paragraph; select a longer stretch"
    a0 = a[0]
    cands = [m.start() for m in re.finditer(re.escape(tail), f) if m.start() >= a0]
    if not cands:
        return "could not find the end of the selection in the source"
    want = a0 + len(s) - len(tail)
    b = min(cands, key=lambda x: abs(x - want))
    b_end = b + len(tail) - 1
    start = pos[a0]
    end = pos[b_end] + 1
    while end < len(src) and src[end] in "*_":
        end += 1                                           # keep closing emphasis marks inside the highlight
    return start, end


def highlight_save(S, v: dict, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    p, bl, err = _block(S, v, g("chapter"), g("n"))
    if err:
        return {"ok": False, "error": err}
    B, i = bl
    body = B[i].body
    if RU._cls(body) not in ("text", "footnote", "heading"):
        return {"ok": False, "error": "this block cannot be highlighted"}
    sp = _find_span(body, g("text"))
    if isinstance(sp, str):
        return {"ok": False, "error": sp}
    a, b = sp
    if body.count("==", 0, a) % 2:
        return {"ok": False, "error": "that is already inside a highlight"}
    seg = body[a:b]
    if "==" in seg:
        return {"ok": False, "error": "the selection contains a highlight already; select around it"}
    B[i] = RU.Block(body[:a] + "==" + seg + "==" + body[b:], B[i].tail)
    uid = UN.write(Path(v["path"]), p, "".join(x.body + x.tail for x in B).encode("utf-8"), f"highlighted text in {g('chapter')}", g("chapter"))
    _CACHE.clear()
    res = {"ok": True, "undo": uid}
    if g("commit") == "1":
        import imports as IM
        cid = g("chapter")
        short = re.sub(r"\s+", " ", seg).strip()
        short = short if len(short) <= 60 else short[:59] + "…"
        sha, why = IM._commit(Path(v["path"]), [P.chapter_rel(v["path"], cid)], f"Highlight in {cid}: {short}")
        res.update(commit=sha, commit_note=why)
    return res


def comment_new(S, v: dict, form: dict) -> dict:
    """A new comment thread from the Read view: the selected words of paragraph n (as Edit's Comment does)."""
    import writer as WR
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    p, bl, err = _block(S, v, g("chapter"), g("n"))
    if err:
        return {"ok": False, "error": err}
    B, i = bl
    if RU._cls(B[i].body) == "footnote":
        return {"ok": False, "error": "a comment on a note goes on its number in the text: select the words just before the number"}
    f = dict(form)
    f["n"], f["sig"] = [str(i)], [md5(B[i].body)]
    res = WR.add_comment(S, v, f)
    if res.get("ok"):
        _CACHE.clear()
    return res


def block_preview(S, v: dict, form: dict) -> dict:
    """How a paragraph or a footnote will read. A footnote is rendered as a footnote (citations there have no parentheses);
    a paragraph is rendered as running text (parentheses), with the notes it refers to shown after it."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    text = g("body").replace("\r\n", "\n")
    t = re.sub(r"^\[\^[^\]]+\]:[ \t]*", "", text.strip())
    kind = g("kind")
    back = re.compile(r'<a[^>]*class="footnote-back"[^>]*>.*?</a>', re.S)
    try:
        env = S.tool_env(root)
        if kind in ("footnote", "note"):
            h = _body(root, "x[^1]\n\n[^1]: " + t.replace("\n", "\n    ") + "\n", env)
            m = re.search(r'<li id="fn1"[^>]*>(.*?)</li>', h, re.S)
            return {"html": back.sub("", m.group(1)).strip() if m else "", "ctx": "note"}
        try:
            defs = json.loads(g("defs") or "{}")
        except ValueError:
            defs = {}
        used = [k for k in dict.fromkeys(re.findall(r"\[\^([^\]\s]+)\](?!:)", t)) if k in defs]
        md = t + ("\n\n" + "\n\n".join(f"[^{k}]: " + str(defs[k]).strip().replace("\n", "\n    ") for k in used) + "\n" if used else "")
        h = _body(root, md, env)
        notes = []
        sec = re.search(r'<(?:section|aside)[^>]*class="footnotes[^"]*"[^>]*>(.*?)</(?:section|aside)>', h, re.S)
        if sec:
            notes = [back.sub("", m.group(2)).strip() for m in re.finditer(r'<li id="fn(\d+)"[^>]*>(.*?)</li>', sec.group(1), re.S)]
        h = re.split(r'<div id="refs"|<(?:section|aside)[^>]*class="footnotes|<hr\s*/?>\s*$', h, maxsplit=1)[0]     # the reference list is not part of the paragraph
        return {"html": h.strip(), "notes": notes, "ctx": "text"}
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as ex:
        return {"error": str(ex)[-300:]}


def drop_resolved(raw: str) -> tuple[str, int, str]:
    """(the text without its resolved comment threads, how many there were, a fingerprint of them). A thread is
    resolved when its first comment is, as everywhere in the app; its replies go with it."""
    gone = {c["idx"] for c in parse_comments(raw)[1] if c["resolved"]}
    hits = [m for i, m in enumerate(REVIEW_RE.finditer(raw)) if i in gone]
    text = raw
    for m in reversed(hits):
        before, after = text[:m.start()], re.sub(r"^[ \t]+(?=\r?\n|$)", "", text[m.end():])
        line = before[before.rfind("\n") + 1:]
        if not line.strip():                               # a thread indented inside a note: its indent goes too
            before = before[:len(before) - len(line)]
        if not after.strip():
            before, after = (before.rstrip("\r\n") + "\n" if before.strip() else ""), ""
        elif before == "" or before.endswith("\n\n"):
            after = after.lstrip("\n")
            if re.match(r":{3,}[ \t]*(\n|$)", after):        # the end of a section stands right under its text
                before = before[:-1]
        elif before.endswith("\n") and after.startswith("\n"):
            after = after[1:]
        text = before + after
    return text, len(hits), md5("\0".join(m.group(0) for m in hits))


def _drop_resolved_in(S, root: Path, p: Path, cid: str, g) -> dict:
    """The "Remove resolved comments" of one chapter: with dry=1 only their number and fingerprint; otherwise they are
    taken out in one undoable step, if they are still the ones that were counted (sig)."""
    new, n, sig = drop_resolved(p.read_bytes().decode("utf-8"))
    if g("dry"):
        return {"ok": True, "n": n, "sig": sig}
    if g("sig") != sig:
        return {"ok": False, "error": "the comments changed in the meantime; try again"}
    uid = UN.write(root, p, new.encode("utf-8"), f"removed {n} resolved comment{'' if n == 1 else 's'} in {cid}", cid) if n else ""
    _CACHE.clear()
    return {"ok": True, "n": n, "undo": uid}


def comment_action(S, v: dict, form: dict) -> dict:
    """Reply to or resolve/reopen one comment block of a chapter (or, action=purge, take every resolved one out); returns what the page needs to update itself."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    p = P.chapter_file(root, cid)
    if not S.ID_RE.match(cid) or not p.exists():
        return {"ok": False, "error": "no such chapter"}
    if g("action") == "purge":
        return _drop_resolved_in(S, root, p, cid, g)
    raw = p.read_bytes().decode("utf-8")
    blocks = list(REVIEW_RE.finditer(raw))
    try:
        m = blocks[int(g("idx"))]
    except (ValueError, IndexError):
        return {"ok": False, "error": "that comment is no longer in the chapter; reload the page"}
    block = m.group(0)
    if md5(block) != g("sig"):
        return {"ok": False, "error": "the chapter changed since this page was drawn; reload it first"}
    action = g("action")
    res: dict = {"ok": True}
    if action == "reply":
        text = g("text").strip()
        if not text:
            return {"ok": False, "error": "write something first"}
        who = _git_name(root)
        when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines = text.replace("\r\n", "\n").split("\n")
        msg = f"    - **{who}** ({when}): {lines[0]}" + "".join("\n" + ("      " + l if l.strip() else "") for l in lines[1:])
        new = block[:-3].rstrip("\n") + "\n" + msg + "\n-->"
        res.update(who=who, when=when, html=_pandoc(["-f", FROM, "-t", "html5"], text, root, S.tool_env(root)))
    elif action == "delete":
        before, after = raw[:m.start()], raw[m.end():]
        if before == "" or before.endswith("\n\n"):
            after = after.lstrip("\n")
        res["undo"] = UN.write(root, p, (before + after).encode("utf-8"), f"deleted a comment thread in {cid}", cid)
        _CACHE.clear()
        return res
    elif action in ("resolve", "unresolve"):
        # a thread is resolved by its first comment, as in Word: resolving flags that one only; reopening clears
        # every flag in the thread (older files flagged each reply too)
        first = [True]

        def fix(line: str) -> str:
            e = ENTRY_RE.match(line)
            if not e:
                return line
            top, first[0] = first[0], False
            if action == "resolve" and top and not e["res"]:
                return re.sub(r"(\*\*\s*\([^)]*\))(\s*:)", r"\1 [RESOLVED]\2", line, count=1)
            if action == "unresolve" and e["res"]:
                return re.sub(r"\s*\[RESOLVED\]", "", line, count=1, flags=re.I)
            return line
        new = "\n".join(fix(l) for l in block.split("\n"))
    else:
        return {"ok": False, "error": "unknown action"}
    res["undo"] = UN.write(root, p, (raw[:m.start()] + new + raw[m.end():]).encode("utf-8"), f"{action} a comment in {cid}", cid)
    _CACHE.clear()
    res["sig"] = md5(new)
    return res


# --------------------------------------------------------------------------------------------- rendering ---

def _fn_keys(md_nocomments: str) -> list[str]:
    """Footnote names in order of first reference (pandoc numbers them that way)."""
    keys: list[str] = []
    body = re.sub(r"(?m)^\[\^[^\]]+\]:.*$", "", md_nocomments)
    for k in re.findall(r"\[\^([^\]\s]+)\]", body):
        if k not in keys:
            keys.append(k)
    return keys


_FNREF = re.compile(r"\[[^\]\n]*\](?:\(#fn-([^)\s]+)\)|\{#fn-([^}\s]+)\})")


def fnref_numbers(md: str) -> dict:
    """{note name: its number}: notes are numbered in the order they are first referred to (as fnref.lua does)."""
    t = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    t = re.sub(r"\n```.*?\n```", "\n", t, flags=re.S)
    out: dict = {}
    for m in re.finditer(r"\[\^([^\]\s]+)\](:?)", t):
        at_line_start = m.start() == 0 or t[m.start() - 1] == "\n"
        if (at_line_start and m.group(2)) or m.group(1) in out:
            continue
        out[m.group(1)] = len(out) + 1
    return out


def resolve_fnrefs(md: str) -> str:
    """`[N](#fn-KEY)` becomes the number of note KEY. fnref.lua does this in the builds, but it reads the source file,
    and the Read view gives pandoc the text on its standard input, so the numbers are filled in here."""
    if "#fn-" not in md:
        return md
    nums = fnref_numbers(md)
    return _FNREF.sub(lambda m: str(nums[m.group(1) or m.group(2)]) if (m.group(1) or m.group(2)) in nums else m.group(0), md)


CONTENTS_RE = re.compile(r"(?m)^:{3,}[ \t]*\{[^}\n]*#contents(?![\w-])[^}\n]*\}")


def contents_numbers(root: Path, md: str) -> bool:
    """Do the headings print with numbers (in the PDF; Word can differ)? For the `::: {#contents}` list of the Text
    view, whose own headings are drawn without them: Page and type, then the chapter, then the house style."""
    import templates as TP
    if re.search(r"(?mi)^numbered-headings:\s*[\"']?(false|no|off)\b", md.split("\n---", 1)[0]) and md.startswith("---"):
        return False
    try:
        ps = TP.page_setup()
        n = ps.numbered(ps.for_output(ps.read(root), "pdf").get("numbered-headings"))
        if n is None:
            n = bool(re.search(r"(?m)^number-sections:\s*true", (root / "style/defaults/pdf.yaml").read_text(encoding="utf-8")))
        return n
    except (OSError, ValueError):
        return False


def _body(root: Path, md: str, env: dict | None, csl: str | None = None) -> str:
    md = resolve_fnrefs(md)
    contents = CONTENTS_RE.search(md) and contents_numbers(root, md)     # None: no contents block
    import critic
    # a heading added or taken out as a whole, {--## Old--}, is drawn as a heading with its words marked
    md = re.sub(r"(?m)^\{(--|\+\+)(#{1,6}[ \t]+)([^\n]*?)(--|\+\+)\}[ \t]*$",
                lambda m: m.group(2) + "{" + m.group(1) + m.group(3) + m.group(4) + "}" if m.group(1) == m.group(4) else m.group(0), md)
    md = critic.to_spans(md)                     # CriticMarkup suggestions, drawn as spans the page can show
    bib, cslfile = _yaml_value(root, "bibliography"), csl or _yaml_value(root, "csl")
    args = ["-f", FROM, "-t", "html5", "--wrap=none", "--section-divs", "--mathml"]
    if bib:
        args += ["--bibliography", bib]
    if cslfile:
        args += ["--csl", cslfile]
    for f in FILTERS:
        if (root / "style/filters" / f"{f}.lua").exists():
            args += ["--lua-filter", f"style/filters/{f}.lua"]
        if f == "keywordbib" and contents is not None:                  # the app's own copy when the project has none yet
            own = root / "style/filters/contents.lua"
            args += ["--lua-filter", str(own if own.exists() else Path(__file__).resolve().parent / "engine/style-default/filters/contents.lua"),
                     "-M", "contents-numbers=" + ("true" if contents else "false")]
    return _pandoc(args, md, root, env)


def image_urls(h: str, v: str) -> str:
    """Pictures of the project, asked from the app (/project-file): the page itself is not in the project's folder."""
    from urllib.parse import quote, unquote
    return re.sub(r'(<img[^>]*?\ssrc=")(?![A-Za-z][\w+.-]*:|/|#)([^"]+)"',
                  lambda m: m.group(1) + "/project-file?path=" + quote(unquote(html.unescape(m.group(2)))) + (f"&amp;v={quote(v)}" if v else "") + '"', h)


def _title_authors(md: str) -> tuple[str, str]:
    t = re.search(r"^title:\s*['\"]?(.*?)['\"]?\s*$", md, re.M)
    authors = re.findall(r"^\s+-\s+name:\s*(.+)$", md.split("\n---", 1)[0], re.M)
    import yamledit as Y
    authors = [Y.parse_value(a.strip())[1] for a in authors]
    return (t.group(1) if t else ""), ", ".join(authors)


def _front_bits(md: str) -> dict:
    """Subtitle, abstract and per-author details from the front matter, for the header (as the Word/PDF title block prints them)."""
    import yamledit as Y
    m = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", md, re.S)
    out = {"subtitle": "", "abstract": "", "note": "", "people": []}
    if not m:
        return out
    lines = m.group(1).split("\n")
    for e in Y.entries(lines):
        if e["key"] in ("subtitle", "abstract", "provisional-note") and e["kind"] in ("scalar", "block"):
            out["note" if e["key"] == "provisional-note" else e["key"]] = " ".join(Y.value_of(lines, e).split())
    cur = None
    for e in Y.entries(lines):
        if e["key"] not in ("author", "authors"):
            continue
        if e["kind"] == "scalar":
            out["people"].append((e["value"], ""))
            continue
        for ln in lines[e["start"] + 1:e["end"]]:
            mm = re.match(r"^\s*-?\s*(name|affiliation)\s*:\s*(.*?)\s*$", ln)
            if not mm:
                continue
            _k, v, _c = Y.parse_value(mm.group(2))
            if mm.group(1) == "name":
                cur = [v, ""]
                out["people"].append(cur)
            elif cur is not None:
                cur[1] = v
    out["people"] = [tuple(x) for x in out["people"]]
    return out


def _page(root: Path, md_for_pandoc: str, src: str, comments: list[dict], env: dict | None, back, cfg: dict, csl=None,
          body_post=None) -> str:
    cfg = dict(cfg, solo=P.is_paper(root) or P.is_facing(root))   # only edited volumes have "for the author" comments
    md = md_for_pandoc
    title, authors = _title_authors(md)
    title = re.sub(r"[*_]", "", title)
    dash = lambda t: t.replace("---", "\u2014").replace("--", "\u2013")  # noqa: E731  (as pandoc prints them)
    title = dash(title)
    body = _body(root, md, env, csl)
    body = image_urls(body, cfg.get("v") or "")
    if body_post:
        body = body_post(body)
    fnk = _fn_keys(md)
    plain = re.sub(r"\s*//\s*", " ", title)
    h1 = "<br>".join(html.escape(x.strip()) for x in re.split(r"\s*//\s*", title)) or "&nbsp;"
    fb = _front_bits(md)
    sub = dash(re.sub(r"[*_]", "", fb["subtitle"]))
    subhtml = ("<div class=\"sub\">" + "<br>".join(html.escape(x.strip()) for x in re.split(r"\s*//\s*", sub)) + "</div>") if sub else ""
    # the authors as Edit shows them: each name in bold, the affiliation in italics after it, on one line
    affs = ("<div class=\"affs\">" + "".join(f"<span><b>{html.escape(dash(n))}</b>" + (f" <i>{html.escape(dash(af))}</i>" if af else "") + "</span>"
                                           for n, af in fb["people"]) + "</div>") if any(af for _, af in fb["people"]) else ""
    abs_plain = dash(re.sub(r"(?<!\\)[*_]", "", fb["abstract"]))
    abstract = ('<details class="abs"><summary>Abstract</summary>' + html.escape(abs_plain) + "</details>") if fb["abstract"] else ""
    note_plain = dash(re.sub(r"(?<!\\)[*_]", "", fb["note"]))           # only when the chapter has one (Details)
    if note_plain:
        abstract += '<div class="prov">[' + html.escape(note_plain) + "]</div>"
    j = lambda o: json.dumps(o, ensure_ascii=False).replace("</", "<\\/")  # noqa: E731
    if cfg.get("edit") and cfg.get("mode") != "changes":          # which block each source line belongs to (the Markdown view's pencils)
        try:
            Bk, pos, spans = RU.parse_blocks(src), 0, []
            for i, b in enumerate(Bk):
                spans.append([src.count("\n", 0, pos), i, RU._cls(b.body)])
                pos += len(b.body) + len(b.tail)
            if pos == len(src):
                cfg = dict(cfg, blocks=spans)
        except Exception:
            pass
    return (PAGE.replace("{{TITLE}}", html.escape(plain or cfg.get("chapter", ""))).replace("{{H1}}", h1)
            .replace("{{AUTHORS}}", html.escape(dash(authors)) if not affs else "").replace("{{SUB}}", subhtml).replace("{{AFFS}}", affs).replace("{{ABS}}", abstract).replace("{{MODE}}", html.escape(cfg.get("label", "Read")))
            .replace("{{BACK}}", "{{BACK}}" if back == "defer" else _back(back)).replace("{{BODY}}", body)
            .replace("{{COMMENTS}}", j(comments)).replace("{{CFG}}", j(cfg)).replace("{{SRC}}", j(src)).replace("{{FNKEYS}}", j(fnk)))


def _back(back: tuple[str, str] | None) -> str:
    return f'<a class="bk" href="{html.escape(back[0])}">&larr; {html.escape(back[1])}</a>' if back else ""


def render(root: Path, chapter: str, csl: str | None = None, env: dict | None = None, back: tuple[str, str] | None = None,
           cfg: dict | None = None) -> str:
    root = Path(root)
    src_path = P.chapter_file(root, chapter)
    bib, cslfile = _yaml_value(root, "bibliography"), csl or _yaml_value(root, "csl")
    cfg = dict(cfg or {}, chapter=chapter, mode="read", label="Read")
    stamp = [src_path.stat().st_mtime_ns, cslfile, json.dumps(cfg, sort_keys=True)] + [(root / x).stat().st_mtime_ns for x in (bib,) if x and (root / x).exists()]
    key = (str(root), chapter, "read")
    if _CACHE.get(key, (None,))[0] == stamp:
        return _CACHE[key][1].replace("{{BACK}}", _back(back))
    raw = src_path.read_bytes().decode("utf-8")
    md, comments = parse_comments(_mark_blocks(raw) if cfg.get("edit") else raw)
    _comment_html(comments, root, env)
    out = _page(root, md, raw, comments, env, "defer", cfg, csl)
    _CACHE[key] = (stamp, out)
    return out.replace("{{BACK}}", _back(back))


def read_page(S, v: dict, cid: str, back: str | None = None, rev: str = "", force: bool = False) -> tuple[int, bytes]:
    """The Read route: (status, page bytes). Pandoc errors become a small error page. `rev` reads an earlier version."""
    root = Path(v["path"])
    if rev:
        import versions as VS
        q0 = "?v=" + S.e(v["name"])
        try:
            raw, label = VS.load(root, cid, rev)
            md, comments = parse_comments(raw)
            _comment_html(comments, root, S.tool_env(root))
            cfg = {"token": S.TOKEN, "v": v["name"], "edit": False, "chapter": cid, "mode": "read", "label": f"Read ({label}, read-only)",
                   "rev": rev, "revlabel": label}
            return 200, _page(root, md, raw, comments, S.tool_env(root), (f"/versions/{cid}{q0}", "Versions"), cfg).encode("utf-8")
        except LookupError as ex:
            return 404, S.page("Not found", f"<h1>{S.e(str(ex))}</h1>")
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as ex:
            return 500, S.page("Read", f"<h1>Could not render that version</h1>{FR.explain(str(ex))}")
    if not S.ID_RE.match(cid) or not (P.chapter_file(root, cid)).exists():
        return 404, S.page("Not found", "<h1>No such chapter</h1>")
    q = "?v=" + S.e(v["name"])
    if not force:
        import conflicts as CF
        raw0 = (P.chapter_file(root, cid)).read_bytes().decode("utf-8", "replace")
        n0 = len(CF.find(raw0)) if "<<<<<<<" in raw0 else 0
        if n0:
            return 200, S.page("Read", S.nav(v, "chapters") + f"<h1>This chapter has {n0} place{'s' if n0 != 1 else ''} to settle first</h1>"
                               "<p>Two versions of the same passage are in the file, so it would not read properly yet.</p>"
                               f"<p><a href='/conflicts{q}&chapter={S.e(cid)}'><b>Settle them now →</b></a> &nbsp;·&nbsp; "
                               f"<a href='/read/{S.e(cid)}{q}&force=1'>Read it anyway</a></p>")
    try:
        html_ = render(root, cid, env=S.tool_env(root), back=(back or "/" + q, "Chapters"),
                       cfg={"token": S.TOKEN, "v": v["name"], "edit": True})
        try:
            import changesbar as CB
            opts = CB.options(S, v, cid)["older"]
        except Exception:                                            # noqa: BLE001 --- the picker is a convenience
            opts = []
        html_ = html_.replace("</body>", "<script>window.SINCE=" + json.dumps(opts).replace("</", "<\\/") + "</script></body>", 1)
    except subprocess.TimeoutExpired:
        return 504, S.page("Timed out", "<h1>That took too long</h1>")
    except (RuntimeError, OSError) as ex:
        return 500, S.page("Read", f"<p><a href='/{q}'>&larr; Chapters</a></p><h1>Could not render the chapter</h1>{FR.explain(str(ex))}")
    return 200, html_.encode("utf-8")


# ------------------------------------------------------------------------------------------------ changes ---

def earlier_version(root: Path, cid: str, since: str) -> tuple[str, str]:
    """(markdown, label) of the version a chapter is compared with: its baseline or the newest version sent out."""
    root = Path(root)
    if since == "baseline":
        f = P.baselines_dir(root) / f"{cid}.md"
        if not f.exists():
            raise LookupError("There is no earlier version of this text yet. Save one with ⌘S or Sync, or bring in a returned file, and the changes since then show here.")
        return f.read_bytes().decode("utf-8"), "since the last recorded version of " + datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")
    if since == "sent":
        d = root / "sent" / cid
        snaps = sorted(d.glob("*.md")) if d.exists() else []
        if not snaps:
            raise LookupError(f"{cid} has not been sent out from here yet, so there is nothing to compare with")
        f = snaps[-1]
        p = f.stem.split("-")
        when = f"{p[0][:4]}-{p[0][4:6]}-{p[0][6:8]} {p[1][:2]}:{p[1][2:4]}" if len(p) >= 2 and p[0].isdigit() else f.stem
        return f.read_bytes().decode("utf-8"), "since the version sent " + when
    if since == "seen":
        import seen as SN
        got = SN.text_at(root, cid)
        if not got:
            raise LookupError("nothing is recorded yet for when you last looked at this chapter")
        return got
    if since.startswith("git:") and re.fullmatch(r"[0-9a-f]{4,40}", since[4:]):
        r = subprocess.run(["git", "show", f"{since[4:]}:{P.chapter_rel(root, cid)}"], cwd=root, capture_output=True)
        if r.returncode:
            raise LookupError("that saved version does not have this chapter")
        d = subprocess.run(["git", "log", "-1", "--format=%as", since[4:]], cwd=root, capture_output=True, text=True).stdout.strip()
        return r.stdout.decode("utf-8"), f"since the saved version of {d}"
    raise LookupError("unknown comparison")


_CHANGES: dict[tuple, str] = {}


def warm(S, v: dict, cids: list[str], since: str = "") -> None:
    """Draw chapters ahead of time (in a background thread), so opening them later is instant."""
    for cid in cids:
        try:
            if since:
                changes_page(S, v, cid, since)
            else:
                read_page(S, v, cid)
        except Exception:                                    # noqa: BLE001 --- only a head start; the real open reports errors
            pass


_HIST: dict[tuple, list] = {}


def _history(root: Path, cid: str, n: int = 40) -> list[dict]:
    """The chapter's versions, newest first: the file as it is (when not yet saved as a version), then each commit."""
    rel = P.chapter_rel(root, cid)
    r = subprocess.run(["git", "log", f"-{n}", "--format=%H%x1f%an%x1f%at%x1f%s", "--", rel], cwd=root, capture_output=True, text=True)
    if r.returncode:
        return []
    log = [ln.split("\x1f") for ln in r.stdout.splitlines() if ln.count("\x1f") == 3]
    now = (root / rel).read_bytes().decode("utf-8", "replace")
    key = (str(root), cid, log[0][0] if log else "", md5(now))
    if key in _HIST:
        return _HIST[key]
    out = []
    for h, who, t, msg in log:
        g = subprocess.run(["git", "show", f"{h}:{rel}"], cwd=root, capture_output=True)
        if g.returncode:
            break
        out.append({"text": g.stdout.decode("utf-8", "replace"), "who": who, "t": int(t or 0), "sha": h[:7], "msg": msg})
    if not out or out[0]["text"] != now:
        out.insert(0, {"text": now, "who": "", "t": 0, "sha": "", "msg": ""})
    if len(_HIST) > 12:
        _HIST.pop(next(iter(_HIST)))
    _HIST[key] = out
    return out


def blame_units(root: Path, cid: str, after: str, units) -> dict:
    """Who made each change and when, from the chapter's Git history: {unit id: {who, when, sha, msg}}.
    An addition belongs to the oldest version in the unbroken run (from now back) that has the new words in their
    place; a deletion to the version that first lacks the old words. Not yet saved as a version: sha ""."""
    root = Path(root)
    V = _history(root, cid)
    if not V:
        return {}

    def who(v):
        if not v["sha"]:
            return {"who": "You (not saved as a version yet)", "when": "", "sha": "", "msg": ""}
        return {"who": v["who"], "when": datetime.fromtimestamp(v["t"]).strftime("%-d %b %Y, %H:%M"), "sha": v["sha"], "msg": v["msg"]}

    out = {}
    for u in units:
        if u.cls in ("comment", "flag"):
            continue
        if u.new.strip():
            needle = (u.ctx_l[-20:] + u.new) if u.ctx_l else (u.new + u.ctx_r[:20])
            needle = needle[:240]
            if needle not in V[0]["text"]:
                needle = u.new.strip()[:240]
            k = None
            for i, v in enumerate(V):
                if needle in v["text"]:
                    k = i
                else:
                    break
            if k is not None:
                out[u.id] = who(V[k])
        elif u.old.strip():
            needle = ((u.ctx_l[-20:] + u.old) if u.ctx_l else (u.old + u.ctx_r[:20]))[:240]
            for i, v in enumerate(V):
                if needle in v["text"]:
                    if i > 0:
                        out[u.id] = who(V[i - 1])
                    break
    return out


def changes_page(S, v: dict, cid: str, since: str) -> tuple[int, bytes]:
    root = Path(v["path"])
    q = "?v=" + S.e(v["name"])
    if not S.ID_RE.match(cid) or not (P.chapter_file(root, cid)).exists():
        return 404, S.page("Not found", "<h1>No such chapter</h1>")
    try:
        before, label = earlier_version(root, cid, since)
        after = (P.chapter_file(root, cid)).read_bytes().decode("utf-8")
        import critic
        before = critic.settle_gone(before, after)               # a suggestion decided since: the words, not its markup
        ck = (str(root), cid, "changes", md5(before), md5(after), label, v["name"])
        h = _CHANGES.get(ck)
        if h is None:
            PL = RU.plan(before, after)
            h = render_changes(root, cid, before, after, label="Changes " + label, env=S.tool_env(root), back=("/" + q, "Chapters"),
                               cfg={"token": S.TOKEN, "v": v["name"], "restore": {"since": since, "sig": md5(after)},
                                    "blame": blame_units(root, cid, after, PL.units),
                                    "units": {u.id: {"kind": u.kind, "old": u.old[:300], "new": u.new[:300], "cls": u.cls} for u in PL.units}},
                               plan=PL)
            if len(_CHANGES) > 24:
                _CHANGES.pop(next(iter(_CHANGES)))
            _CHANGES[ck] = h
    except LookupError as ex:
        return 200, S.page("Changes", f"<p><a href='/{q}'>&larr; back</a></p><h1>No comparison available</h1><p class=err>{S.e(str(ex))}</p>")
    except subprocess.TimeoutExpired:
        return 504, S.page("Timed out", "<h1>That took too long</h1>")
    except (RuntimeError, OSError) as ex:
        return 500, S.page("Changes", f"<p><a href='/{q}'>&larr; back</a></p><h1>Could not draw the changes</h1>{FR.explain(str(ex))}")
    if since == "seen":
        bar = (f"<form method=post action='/seen/mark{q}' style='position:fixed;right:18px;bottom:18px;z-index:40;margin:0;background:#fff;border:1px solid #1F5C73;border-radius:10px;padding:8px 12px;box-shadow:0 4px 18px rgba(0,0,0,.2);font:14px system-ui'>"
               f"<input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=chapter value='{S.e(cid)}'><input type=hidden name=back value='/chapter/{S.e(cid)}'>"
               "Done going through these? <button style='font:14px system-ui;margin-left:6px;padding:4px 12px;border-radius:8px;border:1px solid #1F5C73;background:#1F5C73;color:#fff;cursor:pointer'>✓ Mark as seen</button></form>")
        h = h.replace("</body>", bar + "</body>", 1)
    return 200, h.encode("utf-8")


def restore_changes(root: Path, cid: str, since: str, ids: list, sig: str) -> dict:
    """Put back the earlier wording of some changes (by their ids in the changes view), as one undoable edit."""
    import reviewunits as RU
    import undo as UN
    root = Path(root)
    p = P.chapter_file(root, cid)
    if not p.exists():
        return {"ok": False, "error": "no such chapter"}
    after = p.read_bytes().decode("utf-8")
    if md5(after) != sig:
        return {"ok": False, "error": "the chapter changed since this page was drawn; it will reload", "stale": True}
    try:
        before, _ = earlier_version(root, cid, since)
    except LookupError as ex:
        return {"ok": False, "error": str(ex)}
    import critic
    before = critic.settle_gone(before, after)                    # as the page showed it (changes_page)
    PL = RU.plan(before, after)
    known = {u.id for u in PL.units if u.cls not in ("comment", "flag")}
    ids = [i for i in ids if i in known]
    if not ids:
        return {"ok": False, "error": "nothing to restore"}
    out = RU.compose(PL, {i: False for i in ids})
    if out == after:
        return {"ok": True, "unchanged": True}
    n = len(ids)
    uid = UN.write(root, p, out.encode("utf-8"), f"restored the earlier wording ({n} change{'s' if n != 1 else ''})", cid)
    _CACHE.clear()
    return {"ok": True, "undo": uid, "n": n}


def _open_quote(text: str, prev: str) -> str:
    """A quote mark at the start of a piece of text opens a quotation when the character before it (`prev`) is a space
    or nothing, and is an apostrophe after a letter (on its own, pandoc would take 'the for an apostrophe)."""
    if text[:1] in ("'", '"') and (not prev or prev.isspace() or prev in "([{\u2014\u2013-/"):
        return ("\u2018" if text[0] == "'" else "\u201c") + text[1:]
    return text


def _inline(text: str, root: Path, env: dict | None) -> str:
    """Markdown text -> inline HTML (no paragraph), for the struck-out old text."""
    if not text.strip():
        return html.escape(text)
    import critic
    text = critic.to_spans(text)
    args = ["-f", FROM, "-t", "html5", "--wrap=none"]
    bib = "@" in text and _yaml_value(root, "bibliography")
    if bib:                                         # citations read as in the text, without a reference list
        args += ["--citeproc", "--bibliography", bib, "-M", "suppress-bibliography=true"]
        cslfile = _yaml_value(root, "csl")
        if cslfile:
            args += ["--csl", cslfile]
    try:
        h = _pandoc(args, text, root, env).strip()
    except RuntimeError:
        h = _pandoc(["-f", FROM, "-t", "html5", "--wrap=none"], text, root, env).strip()
    h = re.sub(r"^<p>|</p>$", "", h)
    return re.sub(r"\s+", " ", h)


def _raw_inline(h: str) -> str:
    ticks = "`" * (max([len(t) for t in re.findall(r"`+", h)] + [0]) + 1)
    return f"{ticks}{h}{ticks}{{=html}}"


def _balanced(s: str) -> bool:
    return s.count("[") == s.count("]") and s.count("*") % 2 == 0 and s.count("`") % 2 == 0 and s.count("_") % 2 == 0


_NOTEREF = re.compile(r"\[\^([^\]\s]+)\](?!:)")


_NOTEDEF = re.compile(r"(?:^|(?<=\n))\[\^([^\]\s]+)\]:[ \t]*")


def _note_defs(md: str) -> dict:
    """{note name: its text} for the note definitions of a file (a definition runs to the next one, or to a blank line
    followed by unindented text)."""
    out, key, buf = {}, None, []
    for line in md.split("\n"):
        m = re.match(r"\[\^([^\]\s]+)\]:[ \t]*(.*)", line)
        if m:
            if key:
                out[key] = "\n".join(buf).strip()
            key, buf = m.group(1), [m.group(2)]
        elif key and (line.strip() == "" or line[:1] in " \t" or (buf and buf[-1].strip())):
            buf.append(line)
        elif key:
            out[key] = "\n".join(buf).strip(); key, buf = None, []
    if key:
        out[key] = "\n".join(buf).strip()
    return out


class _Notes:
    """Note marks in removed text, drawn as in the text view. A note whose every mark was removed stays a real note
    (its mark and text struck out, numbered in turn as Word does); a note still marked elsewhere in the new text gets a
    plain struck number (its old one), or pandoc would print it twice."""

    def __init__(self, before: str, after: str):
        self.old_num = fnref_numbers(before)
        self.new_refs = fnref_numbers(after)
        self.old_defs = _note_defs(before)
        self.new_defs = set(_note_defs(after))
        self.gone: list[str] = []

    def mark(self, k: str, inline: bool) -> str:
        if k in self.new_refs or k not in self.old_defs:
            n = self.old_num.get(k, "*")
            return _raw_inline(f'<del class="del fnold"><sup>{n}</sup></del>') if inline else f"^{n}^"
        if k not in self.gone:
            self.gone.append(k)
        return f"[[^{k}]]{{.del}}" if inline else f"[^{k}]"

    def tail(self) -> str:
        """Definitions for the notes that were taken out with their marks."""
        out = []
        for k in self.gone:
            if k in self.new_defs:
                continue
            t = self.old_defs[k]
            paras = [x.strip() for x in re.split(r"\n\s*\n", t) if x.strip()]
            body = "\n\n    ".join(f"[{x}]{{.del}}" if _balanced(x) else
                                    "`<del class=\"del\">`{=html}" + x + "`</del>`{=html}" for x in paras)
            out.append(f"[^{k}]: {body}")
        return ("\n\n" + "\n\n".join(out) + "\n") if out else ""


def _fn_mark(m: re.Match) -> str:
    k = m.group(1)
    return f"^{k}^" if re.fullmatch(r"[0-9A-Za-z]+", k) else "^\\*^"


def marked_texts(P: RU.Plan, root: Path, env: dict | None, review: bool = False, ids: bool = False,
                 before: str = "", after: str = "") -> tuple[str, str]:
    """(markdown for pandoc with the changes marked, the source text with change sentinels)."""
    md, src = [], []
    notes = _Notes(before, after)

    def del_md(old: str, ua: str, prev: str) -> str:
        """Removed text, struck out: its Markdown drawn as in the text (note marks too). Whole note definitions in it
        are left out here, and come back at the end if their note is gone."""
        old = re.split(r"(?:^|(?<=\n))\[\^[^\]\s]+\]:", old, maxsplit=1)[0]
        out = []
        for j, pc in enumerate(_NOTEREF.split(old)):
            if j % 2:
                out.append(notes.mark(pc, True))
            elif pc.strip():
                lead, trail = pc[:len(pc) - len(pc.lstrip())], pc[len(pc.rstrip()):]
                sp = lambda w: " " if w else ""         # the spaces it took out are struck out with it
                out.append(_raw_inline(f"<del class=\"del\"{ua}>{sp(lead)}{_inline(_open_quote(pc.strip(), (lead or prev)[-1:]), root, env)}{sp(trail)}</del>"))
            elif pc:
                out.append(_raw_inline(f"<del class=\"del\"{ua}> </del>"))
            prev = pc[-1:] or prev
        return "".join(out)

    def ins_md(new: str, ua: str) -> str:
        """Added text, marked: a note definition it starts keeps its "[^n]:" at the start of the line."""
        out = []
        for j, pc in enumerate(re.split(r"((?:^|(?<=\n))\[\^[^\]\s]+\]:[ \t]*)", new)):
            if j % 2 or not pc.strip():
                out.append(pc)
                continue
            m = re.match(r"(\s*)(.*?)(\s*)$", pc, re.S)
            core = m.group(2)
            out.append(m.group(1) + (f"[{core}]{{.ins{ua}}}" if _balanced(core) else
                                     _raw_inline(f"<ins class=\"ins\"{ua}>{_inline(core, root, env)}</ins>")) + m.group(3))
        return "".join(out)
    fm_state = [0]                                  # 0: at the start, 1: inside the YAML front matter, 2: past it

    def in_front_matter(body: str) -> bool:
        if fm_state[0] == 2 or not body.strip():
            return False
        if fm_state[0] == 0:
            if not body.startswith("---"):
                fm_state[0] = 2
                return False
            fm_state[0] = 1
            lines = body.split("\n")[1:]
        else:
            lines = body.split("\n")
        if any(x.strip() in ("---", "...") for x in lines):
            fm_state[0] = 2
        return True

    for it in P.items:
        k = it[0]
        fm = in_front_matter(it[1].body if k == "eq" else it[2].body if k == "unit" else it[3].body)
        if k == "eq":
            b = it[1]
            md.append(b.body + b.tail); src.append(b.body + b.tail)
        elif k == "unit":
            u, blk = it[1], it[2]
            txt = blk.body
            ua = f' data-u="{u.id}"' if review or ids else ""
            if fm:                                          # the YAML front matter: never wrapped in markup
                sg = MARK["ins" if u.kind == "insert" else "del"]
                src.append(sg[0] + txt + sg[1] + blk.tail)
                if u.kind == "insert":
                    md.append(txt + blk.tail)
                continue
            if review and u.cls == "flag":
                md.append(""); src.append("")
                continue
            sg = MARK["ins" if u.kind == "insert" else "del"]
            src.append(sg[0] + txt + sg[1] + blk.tail)
            if u.cls == "comment":
                md.append(txt + blk.tail)
            elif u.cls == "flag":
                if u.kind == "insert":
                    note = re.sub(r"^<!--\s*|\s*-->\s*$", "", txt)
                    md.append("::: {.ins .flagblk}\n" + note.replace("\n", "\n\n") + "\n:::" + blk.tail)
            elif u.cls == "footnote":
                if u.kind == "insert":
                    m = re.match(r"(\[\^[^\]]+\]:\s*)(.*)", txt, re.S)
                    md.append(m.group(1) + (f"[{m.group(2)}]{{.ins{ua}}}" if _balanced(m.group(2)) else _raw_inline(f"<ins class=\"ins\"{ua}>{_inline(m.group(2), root, env)}</ins>")) + blk.tail)
            else:
                if u.kind != "insert":                      # a note referenced in a deleted paragraph: a plain number, or
                    txt = _NOTEREF.sub(lambda m: notes.mark(m.group(1), False), txt)   # (see _Notes)
                md.append(f"::: {{.{'ins' if u.kind == 'insert' else 'del'}{ua}}}\n{txt}\n:::" + blk.tail)
        else:
            _, segs, b, a = it
            part, spart = [], []
            if fm:                                          # front matter edited: show the new one, unmarked
                for s_ in segs:
                    spart.append(s_[1] if s_[0] == "eq" else (MARK["del"][0] + s_[1].old + MARK["del"][1] if s_[1].old else "") + (MARK["ins"][0] + s_[1].new + MARK["ins"][1] if s_[1].new else ""))
                md.append(a.body + a.tail); src.append("".join(spart) + a.tail)
                continue
            # a block marker the edit added (a quote's "> ", a heading's "# ", a list item's "- ") must stay at the very start
            # of the block, outside the change markup, or pandoc reads it as a literal ">"
            mk = re.match(r"(?:>[ \t]?|#{1,6}[ \t]+|[-*+][ \t]+|\d+[.)][ \t]+)", a.body)
            lead = mk.group(0) if mk and segs and segs[0][0] != "eq" and segs[0][1].new.startswith(mk.group(0)) else ""
            if lead:
                part.append(lead)
            for i, s in enumerate(segs):
                if s[0] == "eq":
                    part.append(s[1]); spart.append(s[1])
                else:
                    u = s[1]
                    if i == 0 and lead:
                        u = type("U", (), {"id": u.id, "old": u.old, "new": u.new[len(lead):]})()
                        spart.append(MARK["ins"][0] + lead + MARK["ins"][1])
                    ua = f' data-u="{u.id}"' if review or ids else ""
                    if not review and u.old and u.new and _looks_same(u.old, u.new):
                        # a change in the source that reads the same (a span's attributes, an escape, a straight
                        # quote for a curly one): the Markdown view still marks it, the text does not
                        part.append(u.new)
                        spart.append(MARK["del"][0] + u.old + MARK["del"][1] + MARK["ins"][0] + u.new + MARK["ins"][1])
                        continue
                    if u.old:
                        prev = segs[i - 1][1][-1:] if i and segs[i - 1][0] == "eq" else ""
                        part.append(del_md(u.old, ua, prev))
                        spart.append(MARK["del"][0] + u.old + MARK["del"][1])
                    if u.new:
                        part.append(ins_md(u.new, ua) if _NOTEDEF.search(u.new) else
                                    f"[{u.new}]{{.ins{ua}}}" if _balanced(u.new) and u.new.strip() else (
                            _raw_inline(f"<ins class=\"ins\"{ua}>{_inline(u.new, root, env)}</ins>") if u.new.strip() else u.new))
                        spart.append(MARK["ins"][0] + u.new + MARK["ins"][1])
            md.append("".join(part) + a.tail); src.append("".join(spart) + a.tail)
    return "".join(md).rstrip("\n") + "\n" + notes.tail(), "".join(src)


_QUOTES = str.maketrans({"“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "‘": "'", "’": "'", "‚": "'", "`": "'"})


def _looks_same(a: str, b: str) -> bool:
    """True when two bits of Markdown read the same: they differ only in a bracketed span's attributes
    ([x]{dir="rtl"} and x), backslash escapes, or straight and curly quotes."""
    def vis(t: str) -> str:
        t = re.sub(r"\]\{[^{}]*\}", "]", t)
        t = re.sub(r"(?<!\\)[\[\]]", "", t)
        t = re.sub(r"\\([^\w\s])", r"\1", t)
        return re.sub(r"\s+", " ", t.translate(_QUOTES)).strip()
    return a != b and vis(a) == vis(b)


def _refs(h: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r'<div id="ref-([^"]+)" class="csl-entry"[^>]*>(.*?)</div>', h, re.S)}


def _plain(h: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()


def _word_diff_html(a: str, b: str) -> str:
    ta, tb = re.findall(r"\s+|\w+|[^\w\s]", a), re.findall(r"\s+|\w+|[^\w\s]", b)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if tag == "equal":
            out.append(html.escape("".join(tb[j1:j2])))
        else:
            if i2 > i1:
                out.append(f'<del class="del">{html.escape("".join(ta[i1:i2]))}</del>')
            if j2 > j1:
                out.append(f'<ins class="ins">{html.escape("".join(tb[j1:j2]))}</ins>')
    return "".join(out)


def _bibliography_changes(old_body: str, new_body: str):
    """A function that marks a rendered body's generated reference list: new entries, changed entries, and
    (appended below the list) entries that are no longer cited."""
    old, new = _refs(old_body), _refs(new_body)
    added = [k for k in new if k not in old]
    removed = [k for k in old if k not in new]
    changed = [k for k in new if k in old and _plain(old[k]) != _plain(new[k])]

    def post(body: str) -> str:
        for k in added:
            body = re.sub(rf'(<div id="ref-{re.escape(k)}" class="csl-entry")', r'\1 data-bib="new"', body, count=1)
        for k in changed:
            pat = re.compile(rf'(<div id="ref-{re.escape(k)}" class="csl-entry")([^>]*>)(.*?)(</div>)', re.S)
            body = pat.sub(lambda m: m.group(1) + ' data-bib="changed"' + m.group(2) + _word_diff_html(_plain(old[k]), _plain(new[k])) + m.group(4), body, count=1)
        if removed:
            box = ('<div class="bibgone"><h3>No longer in the reference list</h3>' +
                   "".join(f'<div class="csl-entry" data-bib="gone">{old[k]}</div>' for k in removed) + "</div>")
            body = body + box
        return body
    summary = {"new": len(added), "changed": len(changed), "removed": len(removed)}
    return post, summary


def render_changes(root: Path, chapter: str, before: str, after: str, label: str = "Changes", env: dict | None = None,
                   back: tuple[str, str] | None = None, cfg: dict | None = None, csl: str | None = None, plan=None) -> str:
    root = Path(root)
    P = plan or RU.plan(before, after)
    review = bool((cfg or {}).get("review"))
    md_marked, src_marked = marked_texts(P, root, env, review, bool((cfg or {}).get("restore")), before, after)
    cfg = dict(cfg or {}, chapter=chapter, mode="changes", label=label, edit=False)
    n_ins = sum(1 for u in P.units if u.kind == "insert" and u.cls == "comment")
    new_c = {u.new: u.id for u in P.units if u.kind == "insert" and u.cls == "comment"}
    gone_c = {u.old: u.id for u in P.units if u.kind == "delete" and u.cls == "comment"}
    nocom, comments = parse_comments(md_marked)
    for c in comments:
        c["state"] = "new" if c["raw"] in new_c else ("removed" if c["raw"] in gone_c else "")
        c["u"] = new_c.get(c["raw"]) or gone_c.get(c["raw"]) or "" if review else ""
    _comment_html(comments, root, env)
    old_body = _body(root, parse_comments(before)[0], env, csl)
    new_body = _body(root, parse_comments(after)[0], env, csl)
    post, bsum = _bibliography_changes(old_body, new_body)
    cfg["summary"] = {"units": len(P.units), "comments_new": sum(c["state"] == "new" for c in comments),
                      "comments_removed": sum(c["state"] == "removed" for c in comments), "bib": bsum}
    return _page(root, nocom, src_marked, comments, env, back, cfg, csl, body_post=post)

PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{TITLE}} — {{MODE}}</title><style>
:root{--ink:#1F2328;--mute:#5B636B;--line:#E4DFD5;--bg:#FAF8F3;--paper:#fff;--fn:#2F5D8A;--cm:#B7791F;--cmbg:#FFF8E6;--hl:#FFE9A8;--ins:#1B5E2E;--insbg:#DDF2E1;--del:#8A2A1B;--delbg:#FBE3E0}
*{box-sizing:border-box}html,body{margin:0}body{background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
.bar{position:sticky;top:0;z-index:20;display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;padding:8px 18px;background:rgba(250,248,243,.96);border-bottom:1px solid var(--line);backdrop-filter:blur(6px)}
.bar b{font-weight:650}.bar .sp{flex:1}.bar label{display:flex;gap:6px;align-items:center;font-size:14px;cursor:pointer;user-select:none}
.bar .sw{width:10px;height:10px;border-radius:3px;display:inline-block}.bar .bk{color:#1F5C73;text-decoration:none;font-size:14px}.bar .bk:hover{text-decoration:underline}
.bar button,.mbtn{font:inherit;font-size:14px;padding:3px 10px;border:1px solid #CFC8B8;border-radius:7px;background:#fff;cursor:pointer}
.seg2{display:flex;border:1px solid #CFC8B8;border-radius:8px;overflow:hidden}.seg2 button{border:0;border-radius:0;background:#fff;color:#5B636B;padding:3px 12px}.seg2 button.on{background:#1F5C73;color:#fff}
#wrap{display:grid;grid-template-columns:minmax(0,1fr) auto;justify-content:center;max-width:1500px;margin:0 auto;padding:24px 18px 120px}
#sheet{position:relative;display:grid;grid-template-columns:minmax(0,680px) var(--fnw,0px) var(--cmw,0px);gap:0 22px;background:var(--paper);border:1px solid var(--line);border-radius:6px;padding:48px 36px 64px 56px}
body.fn-on{--fnw:260px}body.cm-on{--cmw:300px}
#text{grid-column:1;font:18px/1.62 Georgia,"Times New Roman",serif;min-width:0}
#text h1{font-size:30px;line-height:1.2;margin:.2em 0 .1em}#text h2{font-size:22px;margin:1.6em 0 .4em}#text h3{font-size:18px}
#text .byl{font:14px system-ui;color:var(--mute);margin-bottom:28px}
#text .sub{font:italic 600 20px/1.3 Georgia,serif;color:#3B434B;margin:-4px 0 12px}
#text .byl:empty{display:none}#text h1+.byl:empty+#sum+p{margin-top:20px}#text .aff{font:13px system-ui;color:var(--mute);font-style:italic}
/* the title block set as in Edit (its sizes do not follow the text size), with the same space under it */
#text>h1:first-child,body.rv2 #text>h1:first-child{font:600 22.7px/1.2 'Source Serif 4',Charter,Georgia,serif;margin:0}
#text .sub,body.rv2 #text .sub{font:italic 400 14.7px/1.35 'Source Serif 4',Charter,Georgia,serif;color:#3B434B;margin:.25em 0 0}
#text .affs{display:flex;flex-wrap:wrap;gap:4px 18px;margin:12px 0 12.5px;padding-bottom:13px;font:14px system-ui;color:#3B434B}#text .affs b{font-weight:600;color:#2E3338}#text .affs i{color:#6A7178}
body.rv2 #text .byl{margin-bottom:12.5px;padding-bottom:13px;font-weight:600;color:#2E3338}
#text .prov{font:italic 13px/1.55 system-ui,-apple-system,sans-serif;color:#4A4030;background:#F8F3E4;border:1px solid #E6DAB8;border-left:3px solid #C9A94E;border-radius:6px;padding:11px 16px;margin:6px 0 34px;text-align:justify}#text .abs{font:italic 15px/1.55 Georgia,serif;color:#3B434B;margin:0 0 26px 1cm;padding-left:12px;border-left:2px solid #E4DFD5}#text .abs summary{font:600 14px system-ui;font-style:normal;cursor:pointer;color:#3B434B}#text .abs[open] summary{margin-bottom:6px}html.emb .bk{display:none}
#text p{margin:0 0 .85em;text-align:left;hyphens:auto}
#text #contents ul{list-style:none;padding-left:0;margin:0}#text #contents ul ul{padding-left:1.5em}#text #contents a{color:inherit;text-decoration:none}#text #contents a:hover{color:#1F5C73;text-decoration:underline;text-underline-offset:3px}
:where(#text,#fnlayer) a{color:#1F5C73}
#text blockquote{margin:1em 0 1em 1.4em;padding-left:1em;border-left:3px solid var(--line);color:#333;font-size:17px}
#text .footnotes{display:none}body:not(.fn-on) #text .footnotes{display:block;font-size:15px;border-top:1px solid var(--line);margin-top:2em}
/* notes at the end, set like a book's endnotes */
#text .footnotes hr{display:none}
#text hr{border:0;border-top:1px solid #D9D3C6;height:0;margin:1.6em 0}#text img{max-width:100%}
#text .footnotes::before{content:'Notes';display:block;font:600 1.15em/1.3 'Source Serif 4',Charter,Georgia,serif;color:#1B1F23;padding-top:1.4em;margin:0 0 .9em;border-top:1px solid #E3DED3}
#text .footnotes ol{list-style:none;margin:0;padding:0}
#text .footnotes li{display:grid;grid-template-columns:2.4em minmax(0,1fr);margin:0 0 .6em;font:.84em/1.5 'Source Serif 4',Charter,Georgia,serif;color:#2E3338;border-radius:4px}
#text .footnotes li>*:not(.fnnum){grid-column:2;margin:0 0 .35em}#text .footnotes li>p:last-child{margin-bottom:0}
#text .footnotes .fnnum{grid-column:1;justify-self:end;margin-right:.8em;font:600 12px/1.9 system-ui;color:#1F5C73;text-decoration:none;font-variant-numeric:tabular-nums}
#text .footnotes .fnnum:hover{text-decoration:underline}
#text .csl-bib-body,#text div[id^=refs]{font-size:15px;line-height:1.5}#text div[id^=refs]{margin-top:1em}
#text .csl-entry,#text p.tb{margin:0 0 .65em 1.7em;text-indent:-1.7em;font-size:15px;line-height:1.5;text-align:left;position:relative}
#text .csl-entry .be{position:absolute;right:-4px;top:-2px;text-indent:0;display:none;font:12px system-ui;padding:1px 8px;border:1px solid #CFC8B8;border-radius:6px;background:#fff;color:#1F5C73;cursor:pointer}
#text .csl-entry:hover .be{display:block}
#text .ed{position:relative}#text .pen{position:absolute;left:-36px;top:1px;display:none;font:14px system-ui;line-height:1;padding:3px 6px;border:1px solid #CFC8B8;border-radius:6px;background:#fff;color:#1F5C73;cursor:pointer}#text .ed:hover>.pen,#text .pen:hover,#text .pen:focus{display:block}#text .ed::before{content:'';position:absolute;left:-46px;top:0;width:46px;height:100%}
.mn .ped{cursor:pointer}.mn .ped:hover{text-decoration:underline}
#cmbtn{position:fixed;display:none;z-index:40;font:13px system-ui;padding:4px 12px;border:1px solid #B9C3CE;border-radius:8px;background:#fff;color:#1F2328;cursor:pointer;box-shadow:0 3px 10px rgba(0,0,0,.2)}
#rcpop{position:fixed;display:none;z-index:41;width:300px;background:#fff;border:1px solid #D0D7DE;border-radius:10px;box-shadow:0 8px 28px rgba(0,0,0,.22);padding:10px;font:13px system-ui;color:#1F2328}#rcpop .q{color:#57606A;font-style:italic;margin:0 0 6px;max-height:3.2em;overflow:hidden}#rcpop textarea{box-sizing:border-box;width:100%;height:74px;font:14px system-ui;border:1px solid #D0D7DE;border-radius:6px;padding:6px;resize:vertical}#rcpop .row{display:flex;align-items:center;gap:8px;margin-top:6px}#rcpop .row .sp{flex:1}#rcpop .m{color:#B42318;font-size:12px;min-height:1em}
#hlbtn{position:fixed;display:none;z-index:40;font:13px system-ui;padding:4px 12px;border:1px solid #C9A227;border-radius:8px;background:#FFE9A8;color:#4A3800;cursor:pointer;box-shadow:0 3px 10px rgba(0,0,0,.2)}
#cmtop .bx{position:absolute;top:7px;right:8px;border:0;background:none;font:18px/1 system-ui;color:#8A9096;cursor:pointer;padding:2px 6px;border-radius:5px}#cmtop .bx:hover{background:#ECE4CF;color:#25282B}#cmtop.pin{position:fixed;z-index:21;margin:0;max-height:46vh;overflow:auto;box-shadow:0 6px 20px rgba(0,0,0,.08)}#cmtop.pin .cl{grid-template-columns:1fr}#cmtop{margin:0 0 28px;padding:12px 14px 4px;background:#FBF8F0;border:1px solid #ECE4CF;border-radius:10px;font-family:system-ui}#cmtop h3{font:600 13px system-ui;color:#5B636B;margin:0 0 8px;text-transform:uppercase;letter-spacing:.04em}#cmtop h3 span{font-weight:400}#cmtop .cl{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:8px;margin-bottom:8px}#cmtop .cc{position:static!important;width:auto!important;display:block!important;cursor:pointer}body.cm-hid #text mark.cm{background:none;border:0}
#wire{position:absolute;left:0;top:0;pointer-events:none;z-index:6}body.rsp #wire{z-index:22}
#rvtoast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#1F2328;color:#fff;padding:8px 16px;border-radius:8px;font:14px system-ui;display:none;z-index:60;max-width:80vw}
#text mark{background:#FFE08A;padding:0 1px;border-radius:2px}.blkflash{animation:blkf 2.6s ease-out}@keyframes blkf{0%,40%{background:#FFE9A8}100%{background:transparent}}
#text span.bm{display:none}#text mark.hitflash,.mn mark.hitflash{outline:3px solid #E58A00;outline-offset:1px;border-radius:3px}
.uc{display:inline-flex;gap:2px;margin:0 4px;vertical-align:baseline;font:12px system-ui;white-space:nowrap;text-indent:0}
.uc button{font:12px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:5px;padding:0 7px;cursor:pointer;line-height:18px;color:#444}
.uc button.a.on{background:#1B6B30;color:#fff;border-color:#1B6B30}.uc button.l.on{background:#B7791F;color:#fff;border-color:#B7791F}#text .later{outline:2px dashed #E3B341;outline-offset:1px;border-radius:2px}.uc button.r.on{background:#A33B0E;color:#fff;border-color:#A33B0E}
.uc .tg{font-size:10px;border-radius:8px;padding:0 7px;line-height:18px;background:#E3EEF2;color:#1F5C73}.uc .tg.ut{background:#FBEFD2;color:#7A5200}
.ucb{display:flex;margin:8px 0 2px}.uedit{margin:4px 0 8px}.uedit textarea{width:100%;font:16px/1.5 Georgia,serif;border:1px solid #CFC8B8;border-radius:6px;padding:6px 8px;min-height:70px}
.ins.rej{background:#eee!important;color:#888!important;text-decoration:line-through!important}.del.rej{background:none!important;color:inherit!important;text-decoration:none!important}
.cc.rej{opacity:.5}.cc .uc{margin:4px 0 0}
#hwpanel{max-width:960px;margin:14px auto 0;padding:0 18px}#hwpanel .stats{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0}
#hwpanel .b{background:#fff;border:1px solid #E4DFD5;border-radius:12px;padding:2px 10px;font:13px system-ui}#hwpanel .b.hot{background:#FBEFD2}
#hwpanel .warn{background:#FBEFD2;border:1px solid #E7CF8E;border-radius:8px;padding:6px 10px;font:14px system-ui}
#hwpanel details{background:#fff;border:1px solid #E4DFD5;border-radius:10px;padding:8px 14px;margin:8px 0}#hwpanel summary{cursor:pointer;font:600 15px system-ui}
#mbox .pvn{margin-top:12px;padding-top:8px;border-top:1px solid #E4DFD5;font-size:14px;color:#444}.pvn div{margin:4px 0}.pvn p{display:inline;margin:0}.pvn b{display:block;font:600 12px system-ui;text-transform:uppercase;letter-spacing:.04em;color:#7A8088}
.pvn{margin-top:12px;padding-top:8px;border-top:1px solid #E4DFD5;font-size:14px;color:#444}.pvn div{margin:4px 0}.pvn p{display:inline;margin:0}.pvn b{display:block;font:600 12px system-ui;text-transform:uppercase;letter-spacing:.04em;color:#7A8088}
.pvcard{margin-top:12px;border:1px solid #E4DFD5;border-radius:10px;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.06);overflow:hidden}#mbox .pvh{display:flex;gap:8px;align-items:baseline;padding:6px 14px;background:#FAF8F3;border-bottom:1px solid #EFEBE2;font:600 11px system-ui;letter-spacing:.06em;text-transform:uppercase;color:#6B665A}#mbox .pvh span{font:400 12px system-ui;letter-spacing:0;text-transform:none}#mbox .pvh .sp{flex:1}#mbox .pvh a{cursor:pointer;color:#1F5C73;font:12px system-ui;text-transform:none;letter-spacing:0}#mbox .pvb{padding:14px 18px;font:17px/1.65 Georgia,serif;color:#23282D;max-height:36vh;overflow:auto}#mbox .pvb p{margin:0 0 .6em;text-indent:0}#mbox .pvb p:last-child{margin:0}#mbox .prev.blk,#mbox .prev.blk *{text-indent:0!important}#mbox .prev.blk p{margin:0 0 .5em!important}
#text .footnotes li.flash{background:#FFF3D6;border-radius:4px;transition:background .6s}
a.footnote-ref{text-decoration:none;color:var(--fn);font:600 11px system-ui;vertical-align:super;padding:0 1px}
a.footnote-ref.on,a.footnote-ref:hover{background:#DCE9F6;border-radius:3px}
a.footnote-ref.flash{background:#FF9F1C;color:#fff;border-radius:4px;padding:1px 5px;font-size:13px;box-shadow:0 0 0 3px rgba(255,159,28,.35);animation:pulse 1s ease-out 3}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(255,159,28,.9)}100%{box-shadow:0 0 0 12px rgba(255,159,28,0)}}
#fnlayer,#cmlayer{position:relative;font-family:system-ui;display:none}
body.fn-on #fnlayer{display:block;grid-column:2}body.cm-on #cmlayer{display:block;grid-column:3}
.mn{position:absolute;left:0;right:0;font:13px/1.4 Georgia,serif;color:#2b2f33;padding:2px 0 2px 10px;border-left:2px solid #C9D8E8;transition:top .15s;cursor:pointer}
.mn.on{border-left-color:var(--fn);background:#F2F7FC}
.mn .n{font:700 11px system-ui;color:var(--fn);margin-right:4px;cursor:pointer}.mn .n:hover{text-decoration:underline}
.mn .t{display:block}.mn.col .t{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.mn.col .t p{display:inline;margin:0}.mn.col .t *{display:inline}
.mn.open{background:#F2F7FC;border-left-color:var(--fn);cursor:default}
.mn .go{display:none;font:12px system-ui;color:var(--fn);margin-top:3px}.mn.open .go{display:block}.mn .go span{cursor:pointer}.mn .go span:hover{text-decoration:underline}
.mn p{margin:0 0 .3em}.mn a{color:inherit}.mn.hasch .n::after{content:" ●";color:#E08A00;font-size:9px}
.mn.flash{animation:nflash 2.4s ease-out}@keyframes nflash{0%,35%{background:#FFD9A0;border-left-color:#FF9F1C;box-shadow:0 0 0 3px rgba(255,159,28,.35)}100%{background:#F2F7FC;box-shadow:none}}
mark.cm{background:var(--hl);color:inherit;border-radius:2px;padding:0 1px;cursor:pointer}mark.cm.on{background:#FFD35C;box-shadow:0 0 0 2px #FFD35C}
body:not(.cm-on):not(.rsp) mark.cm{background:none;cursor:auto}
mark.cm.flash,.flashp{animation:pulse 1s ease-out 3}mark.cm.flash{background:#FF9F1C;box-shadow:0 0 0 3px rgba(255,159,28,.4)}.flashp{background:#FFE2B0}
.cc{position:absolute;left:0;right:0;background:#fff;border:1px solid #E2D6B8;border-left:4px solid var(--cm);border-radius:7px;padding:8px 10px 6px;font-size:13.5px;line-height:1.4;box-shadow:0 1px 2px rgba(0,0,0,.05);transition:top .15s;cursor:pointer}
.cc.on{background:var(--cmbg);box-shadow:0 3px 10px rgba(0,0,0,.14);z-index:3}
.cc .who{display:flex;gap:8px;align-items:baseline}.cc .who b{font-weight:650}.cc .who i{font-style:normal;color:var(--mute);font-size:12px}
.cc .av{width:22px;height:22px;border-radius:50%;color:#fff;font:700 11px/22px system-ui;text-align:center;flex:none;align-self:center}
.cc .tx p{margin:.25em 0}.cc .tx ul{margin:.2em 0;padding-left:1.1em}.cc .reply{border-top:1px solid #EFE7D2;margin-top:6px;padding-top:6px;margin-left:10px}
.cc .tx{max-height:9.6em;overflow:hidden}.cc.on .tx,.cc.full .tx{max-height:none}.cc:not(.on):not(.full) .tx.big{-webkit-mask-image:linear-gradient(#000 75%,transparent)}
.cc .act{display:none;gap:12px;margin-top:6px;font-size:13px}.cc .act span.del2{color:#A33B0E;margin-left:auto}.cc.on .act{display:flex}.cc .act span{color:var(--mute);cursor:pointer}.cc .act span:hover{color:var(--ink)}
.cc.resolved{opacity:.55}.cc.resolved .tx{max-height:1.5em}.cc.top{border-left-color:#8B5CF6}
.cc.st-new{border-left-color:#1B6B30}.cc.st-removed{border-left-color:#A33B0E;background:#FBF1EE}.cc.st-removed .tx{text-decoration:line-through;color:#8A5A50}
.cc .badge{display:inline-block;font:700 10px system-ui;letter-spacing:.04em;text-transform:uppercase;padding:1px 6px;border-radius:5px;margin-bottom:4px}
.cc .badge.new{background:var(--insbg);color:var(--ins)}.cc .badge.removed{background:var(--delbg);color:var(--del)}
.rbox{margin-top:8px}.rbox textarea{width:100%;min-height:64px;font:13px/1.4 system-ui;border:1px solid #CFC8B8;border-radius:6px;padding:6px;resize:vertical}.rbox .row{display:flex;gap:8px;margin-top:4px}
.rbox button{font:12px system-ui;padding:3px 10px;border:1px solid #1F5C73;border-radius:6px;background:#1F5C73;color:#fff;cursor:pointer}.rbox button.alt{background:#fff;color:#1F5C73}.rbox .err{color:#A33B0E;font-size:12px}
body.stk #cmlayer{position:sticky;top:54px;align-self:start;max-height:calc(100vh - 66px);overflow:auto;padding:2px 4px 8px 0}
body.stk .cc{position:relative;top:auto!important;left:auto;right:auto;margin-bottom:8px}
/* changes */
#text .ins,#text ins.ins{background:var(--insbg);color:var(--ins);text-decoration:none;border-radius:2px}
#text .del,#text del.del{background:var(--delbg);color:var(--del);text-decoration:line-through;border-radius:2px}
#text div.ins{border-left:4px solid #3BAA5C;padding:4px 10px;margin:0 0 .85em;background:#F3FBF5}#text div.ins>p{margin:0 0 .5em}
#text div.del{border-left:4px solid #D9644A;padding:4px 10px;margin:0 0 .85em;background:#FDF4F2;color:#8A2A1B;text-decoration:line-through}#text div.del>p{margin:0 0 .5em}
#text div.flagblk{font:13.5px/1.45 system-ui;background:#FFF6E0;border-left:4px solid #E0A100;color:#5A4300;padding:6px 10px}#text div.flagblk::before{content:"Left for hand work";display:block;font-weight:700;font-size:11px;letter-spacing:.04em;text-transform:uppercase;margin-bottom:2px}
/* the entry hangs 1.7em to the left of its box: the tint and the bar go out that far, clear of the first letters */
#text .csl-entry[data-bib=new],#text .csl-entry[data-bib=changed]{border-radius:3px}#text .csl-entry[data-bib=new]{background:#F3FBF5;box-shadow:-1.7em 0 0 #F3FBF5}
#text .csl-entry[data-bib=new]::before,#text .csl-entry[data-bib=changed]::before{content:'';position:absolute;left:calc(-1.7em - 8px);top:1px;bottom:1px;width:4px;border-radius:2px;background:#3BAA5C}#text .csl-entry[data-bib=changed]::before{background:#E0A100}#text .csl-entry[data-bib=new]::after,#text .csl-entry[data-bib=changed]::after{content:attr(data-bib);font:700 10px system-ui;letter-spacing:.04em;text-transform:uppercase;margin-left:8px;color:var(--ins)}
#text .csl-entry[data-bib=changed]::after{color:#8A6100}
#text .bibgone{margin-top:1.4em;border-top:1px dashed #D9644A;padding-top:.4em}#text .bibgone h3{font:700 12px system-ui;letter-spacing:.04em;text-transform:uppercase;color:var(--del)}
#text .bibgone .csl-entry{text-decoration:line-through;color:#8A5A50;background:#FDF4F2}
.chgnav{display:flex;align-items:center;gap:6px;font-size:14px}.chgnav .ct{min-width:64px;text-align:center;color:var(--mute)}
.sumchips{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 20px;font:13px system-ui}.sumchips span{padding:2px 10px;border-radius:12px;background:#EEE9DD;color:#4A4F55}.sumchips span.g{background:var(--insbg);color:var(--ins)}.sumchips span.r{background:var(--delbg);color:var(--del)}.sumchips span.y{background:#FFF1CC;color:#6B4E08}
/* markdown view */
#mdview{display:none;grid-column:1/-1;font:13px/1.55 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;counter-reset:ln;color:#2b2f33;margin:0}
body.md #mdview{display:block}body.md #text,body.md #fnlayer,body.md #cmlayer{display:none!important}body.md #sheet{grid-template-columns:minmax(0,980px)}
#mdview .l{display:block;position:relative;padding-left:46px;min-height:1.55em}#mdview .l::before{counter-increment:ln;content:counter(ln);position:absolute;left:0;width:36px;text-align:right;color:#B5B0A4}
#mdview .mdpen{position:absolute;left:-26px;top:0;border:0;background:#fff;color:#1F5C73;border-radius:5px;font-size:13px;cursor:pointer;opacity:0;padding:0 5px;box-shadow:0 0 0 1px #CFC8B8}#mdview .l:hover .mdpen{opacity:1}#mdview .cit{cursor:default;text-decoration:underline dotted}#citetip{display:none;position:absolute;z-index:40;background:#fff;border:1px solid #B9B2A0;border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.18);padding:4px}#citetip button{display:block;font:13px system-ui;border:0;background:none;color:#1F5C73;padding:4px 10px;cursor:pointer;text-align:left}#citetip button:hover{background:#EAF2F5}
#mdview .h{font-weight:700;color:#1F5C73}#mdview .cmt{color:#8A6100;background:#FFF8E6}#mdview .fnr{color:var(--fn);font-weight:600}#mdview .cit{color:#2E7D4F}#mdview .fm{color:#8B8B8B}
#mdview .mi{background:var(--insbg);color:var(--ins)}#mdview .md_{background:var(--delbg);color:var(--del);text-decoration:line-through}
body.md .nomd{opacity:.4;pointer-events:none}
/* modal */
#modal{position:fixed;inset:0;background:rgba(20,22,25,.45);display:none;align-items:flex-start;justify-content:center;z-index:50;overflow:auto;padding:40px 16px}
#modal.on{display:flex}#mbox{background:#fff;border-radius:12px;width:min(760px,100%);padding:18px 22px 16px;box-shadow:0 10px 40px rgba(0,0,0,.3);font:14px/1.45 system-ui}
#mbox h2{margin:0 0 4px;font-size:18px}#mbox .sub{color:var(--mute);margin:0 0 12px}
#mbox .fg{display:grid;grid-template-columns:130px 1fr 26px;gap:6px 10px;align-items:start}#mbox .fg label{padding-top:6px;color:#4A4F55;font-weight:600;font-size:13px}
#mbox input,#mbox textarea,#mbox select{font:14px/1.4 system-ui;border:1px solid #CFC8B8;border-radius:6px;padding:5px 8px;width:100%}#mbox textarea{resize:vertical;min-height:32px}
#mbox .x{border:0;background:none;color:#A33B0E;cursor:pointer;font-size:16px;padding:4px}
#mbox .tabs{display:flex;gap:4px;margin:10px 0}#mbox .tabs button{font:13px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:6px;padding:3px 12px;cursor:pointer}#mbox .tabs button.on{background:#1F5C73;color:#fff;border-color:#1F5C73}
#mbox .foot{display:flex;gap:10px;align-items:center;margin-top:14px;flex-wrap:wrap}#mbox .foot .sp{flex:1}
#mbox .pbtn{font:14px system-ui;padding:6px 16px;border-radius:8px;border:1px solid #1F5C73;background:#1F5C73;color:#fff;cursor:pointer}#mbox .pbtn.alt{background:#fff;color:#1F5C73}
#mbox .prev{margin-top:10px;padding:8px 12px;background:#FAF8F3;border-radius:8px;font:15px/1.5 Georgia,serif;text-indent:-1.7em;padding-left:2.4em}#mbox .err{color:#A33B0E}#mbox .okm{color:#1B6B30}
#mbox textarea.src{font:12.5px/1.45 ui-monospace,Menlo,monospace;min-height:260px}

/* ---- Review mode (rv2): one centred column of comfortable length, one margin for notes and comments */
body.rv2{--fs:18.5px;--col:36em}
body.rv2 .bar .nomd,body.rv2 #viewseg{display:none!important}html.emb body.rv2 .bar{display:none}
body.rv2 #wrap{display:block;max-width:none;padding:36px 32px 120px}
body.rv2 #sheet{grid-template-columns:minmax(0,var(--col)) 0px;column-gap:0;width:max-content;max-width:100%;margin:0 auto;background:none;border:0;border-radius:0;padding:0;font-size:var(--fs)}
body.rv2.margin #sheet{grid-template-columns:minmax(0,var(--col)) 300px;column-gap:44px}
body.rv2 #text{grid-column:1;grid-row:1;font:1em/1.6 'Source Serif 4',Charter,'Iowan Old Style',Georgia,serif;hyphens:auto;-webkit-hyphens:auto}
body.rv2 #text h1{font-size:1.62em;font-weight:600;line-height:1.2;margin:0 0 .15em}body.rv2 #text h2{font-size:1.3em;font-weight:600;line-height:1.3;margin:1.4em 0 .6em}body.rv2 #text h3{font-size:1.1em}body.rv2 #text :is(h3,h4){line-height:1.25;margin:1.4em 0 .55em}body.rv2 #text h1+.byl:empty+#sum+:is(h2,h3,h4),body.rv2 #text h1+.byl:empty+#sum+section>:is(h2,h3,h4):first-child{margin-top:30px}body.rv2 #text section h1{font-size:1.55em;line-height:1.25;margin:1.4em 0 .55em}
body.rv2 #text .sub{font:italic 400 1.03em/1.35 'Source Serif 4',Charter,Georgia,serif;color:#3B434B;margin:.2em 0 0}
body.rv2 #text .byl{font:14px system-ui;color:#5E656C;margin:12px 0 12.5px}body.rv2 #text .meta{font:14px system-ui;color:#5E656C;margin:4px 0 30px}body.rv2 #text .meta:empty{margin:0 0 26px}
body.rv2 #text p{margin:0 0 1em}body.rv2 #text blockquote{font-size:.92em;margin:0 0 1em;padding-left:1.4em;border-left:2px solid #E3DED3;color:#2E3338}
body.rv2 #fnlayer,body.rv2 #cmlayer{grid-column:2;grid-row:1;pointer-events:none}body.rv2 #fnlayer>*,body.rv2 #cmlayer>*{pointer-events:auto}
body.rv2.fn-on #fnlayer,body.rv2.cm-on #cmlayer{display:block}
body.rv2 .mn{font:13px/1.45 'Source Serif 4',Charter,Georgia,serif;color:#3B434B;border-left:2px solid #C9DCE3;padding:1px 0 1px 10px}
body.rv2 .cc{font-size:13px;line-height:1.45;background:#fff;border:1px solid #E3DED3;border-left:3px solid #E2B64A;border-radius:8px;padding:8px 10px;box-shadow:none}
body.rv2 .cc.on{border-color:#C98A00;border-left-color:#E2B64A;background:#fff;box-shadow:0 3px 12px rgba(0,0,0,.1)}
body.rv2 .cc .av{width:18px;height:18px;font:700 9px/18px system-ui}body.rv2 .cc .who b{font-size:12.5px}body.rv2 .cc .who i{font-size:11.5px}
body.rv2 .cc:not(.on) .tx{max-height:2.9em;overflow:hidden;-webkit-mask-image:linear-gradient(#000 60%,transparent)}body.rv2 .cc:not(.on) .tx.big{-webkit-mask-image:linear-gradient(#000 60%,transparent)}
body.rv2 .cc:not(.on) .msg.reply{margin-top:4px;padding-top:4px}
body.rv2.cxopen .cc .tx{max-height:none!important;-webkit-mask-image:none!important}
body.rv2 #text mark.cm{background:transparent;border-bottom:2px solid #E2B64A;border-radius:0;padding:0;box-shadow:none}body.rv2 #text mark.cm.on,body.rv2 #text mark.cm:hover{background:#F9DFA0}
body.rv2:not(.cm-on):not(.cm-pop):not(.rsp) #text mark.cm{border-bottom:0;background:none;cursor:auto}
#text mark.cm.res,body.rv2 #text mark.cm.res,body.rv2 #text mark.cm.res:hover{border-bottom:0!important;background:none!important;box-shadow:none!important;cursor:auto}
body.rv2.fn-hidden #text .footnotes,body.rv2.fn-hidden a.footnote-ref{display:none!important}
body.rv2.focus .mn,body.rv2.focus .cc:not(.on){opacity:.45}body.rv2.focus .mn:hover,body.rv2.focus .cc:hover{opacity:1}
#verbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;max-width:calc(var(--col,36em) + 344px);margin:0 auto 22px;padding:8px 12px;border:1px solid #E3DED3;border-radius:10px;background:#F5F2EA;font:13.5px system-ui;color:#3B434B}#verbar b{font-weight:600}#verbar .sp{flex:1}#verbar a,#verbar button{font:500 13px system-ui;border:1px solid #CFC8B8;background:#fff;color:#1F5C73;border-radius:7px;padding:4px 10px;text-decoration:none;cursor:pointer}#verbar .st{color:#5E656C;font-size:12.5px}
#cbub{position:absolute;z-index:30;width:340px;max-width:calc(100vw - 24px);background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.18);padding:10px 12px;display:none;font:13px/1.45 system-ui}
#cbub.on{display:block}#cbub::before{content:'';position:absolute;top:-7px;left:var(--ax,22px);width:12px;height:12px;background:#fff;border-left:1px solid #D6CFC0;border-top:1px solid #D6CFC0;transform:rotate(45deg)}
#cbub .cc{position:static!important;border:0;padding:0;box-shadow:none;background:none;display:block!important}#cbub .cc .tx{max-height:none!important;-webkit-mask-image:none!important}
#cbub .bx{position:absolute;top:4px;right:6px;border:0;background:none;font-size:18px;line-height:1;color:#5E656C;cursor:pointer;padding:2px 6px}
@media(max-width:1180px){body.fn-on{--fnw:210px}body.cm-on{--cmw:250px}}
@media(max-width:980px){#sheet{padding:28px 20px}body.fn-on,body.cm-on{--fnw:0px;--cmw:0px}body.fn-on #fnlayer,body.cm-on #cmlayer{display:none}body.fn-on #text .footnotes{display:block;font-size:15px}}

#rebar{display:none}body.rv2 #rebar{position:sticky;top:0;z-index:25;display:flex;align-items:center;gap:6px;padding:5px 14px;min-height:38px;box-sizing:border-box;background:rgba(251,250,247,.95);backdrop-filter:blur(6px);border-bottom:1px solid #E3DED3;font:13px system-ui}
#rebar .seg{display:inline-flex;background:#EFEBE2;border-radius:8px;padding:2px}
#rebar .sbp{border:0;background:transparent;color:#3B434B;padding:4px 8px;border-radius:6px;cursor:pointer;display:inline-flex;align-items:center}#rebar .sbp:hover{background:#EFEBE2}#rebar .sbp[aria-pressed=true]{background:#DCE9EE;color:#123E4F}#rebar .sbp svg{display:block}#rebar .seg button{border:0;background:none;padding:3px 12px;font:12.5px system-ui;cursor:pointer;color:#3B434B;border-radius:6px}
#rebar .seg button.on{background:#fff;color:#123E4F;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}#rebar .hint{color:#5E656C;margin-left:8px}
#rebar .rolk{display:inline-flex;align-items:center;gap:8px}#rebar .lk{display:inline-flex;align-items:center;gap:6px;color:#4A5158;font-weight:600}
#rebar .unl{display:inline-flex;align-items:center;gap:6px;border:1px solid #1F5C73;background:#fff;color:#1F5C73;border-radius:7px;padding:3px 11px;font:600 13px system-ui;cursor:pointer}#rebar .unl:hover{background:#EEF4F6}
#rebar .rotools{display:inline-flex;align-items:center;gap:8px}#rebar .wcw{position:relative}#rebar .wcb{border:0;background:transparent;font:13px system-ui;color:#4A5158;padding:3px 8px;border-radius:6px;cursor:pointer;font-variant-numeric:tabular-nums}#rebar .wcb:hover{background:rgba(0,0,0,.05)}#wcm{display:none;position:absolute;right:0;top:30px;z-index:40;min-width:270px;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 30px rgba(0,0,0,.16);padding:8px 12px;font:13px system-ui;color:#23272B}#wcm.on{display:block}#wcm div{display:flex;justify-content:space-between;gap:18px;padding:4px 0}#wcm div b{font-weight:600;font-variant-numeric:tabular-nums}#wcm div.t{border-bottom:1px solid #EEE9DE;padding-bottom:7px;margin-bottom:3px}#wcm div.s{border-top:1px solid #EEE9DE;padding-top:7px;margin-top:3px}#wcm p{margin:6px 0 0;color:#6A7178;font-size:11.5px}#rebar .aa{border:0;background:transparent;font:600 13px system-ui;color:#3B434B;opacity:.35;padding:3px 8px;cursor:default}
body.rv2.chg #rebar .rolk,body.rv2.chg #rebar .rotools,body.rv2.chg #rebar .rsp{display:none}
#rebar .eye{display:none;align-items:center;gap:6px;white-space:nowrap;border:1px solid transparent;background:transparent;color:#3B434B;border-radius:7px;padding:3px 9px;font:13px system-ui;cursor:pointer}body.hassug #rebar .eye{display:inline-flex}
body.nosug #rebar .eye{border-color:#D6CFC0;background:#fff;color:#5E656C}body.nosug .tracked-ins{display:none}body.nosug .tracked-del{text-decoration:none;background:none;color:inherit}body.nosug .sgc{display:none!important}
.tracked-ins.on,.tracked-del.on{outline:2px solid rgba(62,138,74,.45);outline-offset:1px;border-radius:2px}.tracked-ins,.tracked-del{cursor:pointer}
body.rv2 .cc.sgc{border-left-color:#3E8A4A;cursor:pointer}.sgc .what{margin:3px 0 6px}.sgc .what ins{text-decoration:none;color:#17451F;background:#E3F2E5}.sgc .what del{color:#7A1F12;text-decoration:line-through;background:#FBEAE7}
.sgc .snote{font:italic 12.5px/1.4 system-ui;color:#5E656C;border-left:2px solid #DDD6C6;padding-left:7px;margin:2px 0 7px}
.critic-cmt{position:relative;display:inline-block;font:12px/1.5 system-ui;background:#FFF7DD;border:1px solid #EAD9A0;border-radius:9px;padding:0 4px;margin:0 2px;cursor:pointer;vertical-align:.15em;text-indent:0}
.critic-cmt.open::after{content:attr(data-note);position:absolute;left:-6px;top:calc(100% + 6px);z-index:40;width:max-content;max-width:340px;white-space:normal;hyphens:none;-webkit-hyphens:none;text-align:left;font:italic 13px/1.45 system-ui;color:#3B434B;background:#fff;border:1px solid #E3DED3;border-radius:9px;box-shadow:0 6px 22px rgba(0,0,0,.12);padding:8px 10px}
body.nosug .critic-cmt{display:none}
.sgc .r{display:flex;gap:6px}.sgc button{font:12.5px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:7px;padding:2px 10px;cursor:pointer}.sgc button.ok{background:#245C2F;border-color:#245C2F;color:#fff}.sgc .who{display:flex;gap:6px;align-items:baseline;font-size:12px;color:#6A7178}.sgc .who b{color:#2E3338;font-size:12.5px}
#chips button.off{opacity:.6}#chips .cv{font-size:9px;margin-left:4px;opacity:.6}
#chmenu{position:fixed;z-index:40;display:none;min-width:200px;background:#fff;border:1px solid #E3DED3;border-radius:10px;box-shadow:0 8px 26px rgba(0,0,0,.14);padding:6px;font:13px system-ui}#chmenu.on{display:block}#chmenu .mh{font:600 11px system-ui;color:#8A9096;text-transform:uppercase;letter-spacing:.05em;padding:3px 8px 5px}#chmenu button{display:flex;align-items:center;gap:6px;width:100%;border:0;background:none;text-align:left;padding:6px 8px;border-radius:6px;font:13px system-ui;color:#23272B;cursor:pointer}#chmenu button:hover{background:#F1EEE6}#chmenu button i{width:14px;font-style:normal;color:#1F5C73}#chmenu .mr{display:flex;gap:4px;border-top:1px solid #EEE9DE;margin-top:4px;padding-top:4px}#chmenu .mr .ex{color:#1F5C73;justify-content:center}#chmenu label{display:flex;gap:6px;align-items:center;padding:6px 8px;border-top:1px solid #EEE9DE;margin-top:4px;color:#3B434B;cursor:pointer}
#chips{position:fixed;z-index:22;display:none;gap:4px;background:rgba(251,250,247,.95);padding:4px 2px;border-radius:9px;font-family:system-ui}#chips.on{display:flex}
#chips select.since{font:12px system-ui;border:1px solid #DDD6C6;border-radius:14px;padding:2px 6px;background:#fff;color:#1F5C73;max-width:150px;margin-right:4px}
body.rv2 .cc.chc{border-left-color:#1F5C73}.chc .meta2{font-size:11.5px;color:#7A8088;margin-top:1px}.chc .meta2 code{font:11px ui-monospace,Menlo,monospace;background:#F1EEE6;border-radius:4px;padding:0 3px}
.chc .what{margin:4px 0 6px}.chc .what ins{text-decoration:none;color:#17451F;background:#E3F2E5}.chc .what del{color:#7A1F12;text-decoration:line-through;background:#FBEAE7}
.chc .r{display:flex;gap:10px;font-size:12.5px}.chc .r a{color:#1F5C73;cursor:pointer}.chc .r a:hover{text-decoration:underline}
#text [data-u].on{outline:2px solid rgba(31,92,115,.45);outline-offset:1px;border-radius:2px}
#chips button{border:1px solid #DDD6C6;background:#fff;border-radius:14px;padding:2px 10px;font:12px system-ui;color:#3B434B;cursor:pointer}#chips button.on{background:#1F5C73;border-color:#1F5C73;color:#fff}
.tracked-ins{color:#17451F;background:#E3F2E5;border-bottom:2px solid #3E8A4A;text-decoration:none}.tracked-del{color:#7A1F12;text-decoration:line-through;text-decoration-color:#C0392B;background:#FBEAE7}
@media(max-width:760px){#rebar .hint{display:none}}

body.rv2.chg #rebar .seg{display:none}#rebar .cmp{display:flex;align-items:center;gap:6px;color:#5E656C;min-width:0}#rebar .cmp select{font:12.5px system-ui;border:1px solid #DDD6C6;border-radius:7px;padding:3px 6px;background:#fff;max-width:200px;color:#23272B}
#rebar .chgnav{margin-left:6px;font-size:12.5px;white-space:nowrap;flex:none}#rebar .chgnav .ct{min-width:54px}#rebar .hint{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}@media(max-width:1100px){body.chg #rebar .hint{display:none}}#rebar .chgnav button{border:1px solid #DDD6C6;background:#fff;border-radius:7px;padding:2px 9px;font:12.5px system-ui;cursor:pointer;color:#23272B}#rebar .chgnav button:hover{background:#F4F1EA}
#rebar .sp{flex:1}body.rv2.chg #cmpbar{display:none!important}body.rv2.chg #cmpbar.said{display:flex!important;position:sticky;top:41px;z-index:6;padding:7px 22px!important}#cmpbar.said #cmpout{text-align:left!important}#rebar #cmpword{font-size:13px!important;padding:3px 10px!important;white-space:nowrap}body.rv2.chg #text [data-u]{cursor:pointer}body.rv2.chg #text [data-u]:hover{outline:2px solid rgba(31,92,115,.25);outline-offset:1px}
#rsp{position:absolute;z-index:45;display:none;flex-direction:column;min-width:230px;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 30px rgba(0,0,0,.16);padding:5px;font:13px system-ui}#rsp.on{display:flex}
/* a link stops with its heading (or the section, which has the id) just under the bar, not behind it */
html{scroll-padding-top:58px}html:has(#cmpbar.said){scroll-padding-top:100px}
#rsp button{display:flex;gap:8px;align-items:center;text-align:left;border:0;background:none;border-radius:7px;padding:6px 10px;font:13px system-ui;color:#23272B;cursor:pointer}#rsp button:hover{background:#F1EEE6}#rsp .was{color:#5E656C;font-size:12px;padding:4px 10px 6px;max-width:320px;border-bottom:1px solid #EEE9DE;margin-bottom:3px}
#rsp .was del{color:#8A2A1B;background:#FBE3E0;text-decoration:line-through}
#rside{position:fixed;right:0;bottom:0;width:var(--rpw,300px);z-index:21;display:none;flex-direction:column;background:#F8F6F1;border-left:1px solid #E3DED3;font:13px/1.45 system-ui;color:#23272B}body.rsp #rside{display:flex}
#rside .sf{display:flex;flex-wrap:wrap;gap:4px;align-items:center;padding:10px 12px 8px}#rside .sf button{border:0;border-radius:99px;padding:2px 9px;font:12px system-ui;background:#EAE6DC;color:#3B434B;cursor:pointer}#rside .sf button.on{background:#1F5C73;color:#fff;font-weight:600}#rside .sf .sp{flex:1}
#rside .sf .vw{background:none!important;color:#5E656C!important;padding:2px 4px!important}#rside .sl{flex:1;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:8px;padding:0 12px 12px}
#rside .none{color:#8A9096;padding:10px 2px}#rside .sfoot{padding:8px 12px;border-top:1px solid #E3DED3;font-size:11.5px;color:#6A7178}
#rside .cc,#rside .mn{position:static!important;top:auto!important;left:auto;right:auto;visibility:visible!important;display:block!important;margin:0}
#rside .mn{background:#fff;border:1px solid #E3DED3;border-left:3px solid #9CC0CD;border-radius:8px;padding:7px 10px;cursor:pointer}#rside .mn.on,#rside .mn.pon{border-color:#9CC0CD;box-shadow:0 0 0 3px rgba(156,192,205,.35)}
#rside .mn.col .t{white-space:normal;overflow:visible}#rside .mn.col .t *{display:revert}#rside .mn.col .t p{display:block;margin:0 0 .3em}#rside .mn .t p:last-child{margin-bottom:0}#rside .mn .go{display:none!important}
#rside .mn .n{display:block;font:12px system-ui;color:#5E656C;margin:0 0 2px}#rside .mn .n::before{content:'Note '}
body.rsp #wrap{padding-right:calc(var(--rpw,300px) + 18px)}body.rsp #fnlayer,body.rsp #cmlayer,body.rsp #chips,body.rsp:not(.chg) #text .footnotes{display:none!important}body.rsp #sheet{grid-template-columns:minmax(0,var(--col)) 0px}
#fwc{display:none;position:fixed;bottom:12px;left:50%;transform:translateX(-50%);z-index:30;font:12px system-ui;color:#8A9096;background:rgba(250,248,243,.92);padding:2px 10px;border-radius:9px}body.focus #fwc{display:block}body.rv2.focus #rebar{display:none}body.md #rside,body.focus #rside,body.sbs #rside{display:none!important}body.md.rsp #wrap,body.focus.rsp #wrap{padding-right:18px}
body.sbs #wrap{padding-right:calc(var(--sbx) + 18px)!important;justify-content:start}
#chips,#chmenu{display:none!important}
</style></head><body class="fn-on cm-on"><div id=fwc></div><div id=rebar><span class=rolk><button type=button class=unl id=unlock title="Edit the text (⌥⌘E)"><svg width=14 height=14 viewBox="0 0 16 16" fill=none stroke=currentColor stroke-width=1.5 aria-hidden=true><rect x=3 y=7 width=10 height=7 rx=1.5></rect><path d="M5.5 7V5a2.5 2.5 0 0 1 4.8-1"></path></svg>Edit text</button></span><span class="sp rsp"></span><span class=rotools><button type=button class=eye id=eye aria-pressed=false title="Show or hide open suggestions (the view only)"><svg width=15 height=15 viewBox="0 0 16 16" fill=none stroke=currentColor stroke-width=1.4 aria-hidden=true><path d="M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z"></path><circle cx=8 cy=8 r=2></circle></svg><span>Suggestions shown</span></button><span class=wcw><button type=button class=wcb id=wcb aria-haspopup=true aria-expanded=false title="Word counts">… words</button><span id=wcm role=dialog aria-label="Word counts"></span></span><button type=button class=sbp id=sbp aria-pressed=true title="Show or hide the side panel: notes, comments, suggestions (⌥⌘\)"></button><span class=seg role=tablist aria-label="View"><button type=button role=tab class=on aria-selected=true>Text</button><button type=button role=tab aria-selected=false id=tomd title="The chapter file as Markdown (read-only until you choose Edit text)">Markdown</button></span></span></div>
<div class="bar">{{BACK}}<b>{{MODE}}</b><span style="color:var(--mute)">{{TITLE}}</span>
<div class="seg2" id="viewseg"><button type="button" data-v="preview" class="on">Preview</button><button type="button" data-v="md">Markdown</button></div>
<div class="chgnav" id="chgnav" style="display:none"><button type="button" id="cprev">&uarr;</button><span class="ct" id="cct"></span><button type="button" id="cnext">&darr; next change</button></div>
<span class="sp"></span>
<span class="nomd" style="display:flex;gap:14px;flex-wrap:wrap;align-items:center">
<label><input type="checkbox" id="tfn" checked><span class="sw" style="background:var(--fn)"></span>Footnotes in margin</label>
<button id="xall" type="button">Expand all footnotes</button>
<button id="lw" type="button" style="display:none" title="Works listed in this chapter's bibliography without being cited in the text">Listed works…</button>
<label><input type="checkbox" id="tcm" checked><span class="sw" style="background:var(--cm)"></span>Comments <span id="ccount" style="color:var(--mute)"></span></label>
<label title="List every comment from the top of the right-hand column instead of beside its text"><input type="checkbox" id="tstk"> comments as a list at the top</label>
<label><input type="checkbox" id="tres"> show resolved</label></span></div>
<div id="wrap"><div id="sheet"><article id="text"><h1>{{H1}}</h1>{{SUB}}<div class="byl">{{AUTHORS}}</div>{{AFFS}}{{ABS}}<div id="sum"></div>{{BODY}}</article>
<aside id="fnlayer"></aside><aside id="cmlayer"></aside><div id=chips role=group aria-label="What the margin shows"></div><pre id="mdview"></pre></div></div>
<div id="modal"><div id="mbox"></div></div>
<script src="/static/ui.js"></script>
<script src="/static/richedit.js"></script>
<script src="/static/bibedit.js"></script>
<script src="/static/nocite.js"></script>
<script src="/static/mdedit.js"></script>
<script src="/static/xpeek.js"></script>
<script>
const COMMENTS={{COMMENTS}},CFG={{CFG}},SRC={{SRC}},FNKEYS={{FNKEYS}};
const $=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)];
const dsh=t=>String(t||'').replace(/---/g,'—').replace(/--/g,'–');   // typed dashes as they print
const esc=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
const CHG=CFG.mode==='changes';
async function post(url,data){const r=await fetch(url+'?v='+encodeURIComponent(CFG.v||''),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:CFG.token||''},data))});return r.json()}
if(!COMMENTS.length){document.body.classList.remove('cm-on');$('#tcm').checked=false;$('#tcm').disabled=true;$('#tcm').parentNode.style.opacity='.5';$('#tres').parentNode.style.display='none'}
const sheet=$('#sheet'),text=$('#text'),fnl=$('#fnlayer'),cml=$('#cmlayer');
const norm=s=>s.replace(/[‘’‛]/g,"'").replace(/[“”]/g,'"').replace(/\s+/g,' ');
const COL=['#2F6FB0','#B7791F','#2E8B57','#A23B72','#6B5B95','#C0562B'];const colorOf={};
const color=n=>colorOf[n]||(colorOf[n]=COL[Object.keys(colorOf).length%COL.length]);
const initials=n=>{const p=n.replace(/,/g,' ').split(/\s+/).filter(Boolean);return(p[0][0]+(p[1]?p[1][0]:'')).toUpperCase()};
// ---- external links (DOIs, URLs) open in a new tab
$$('a[href^="http"]',text).forEach(a=>{a.target='_blank';a.rel='noopener'});
// ---- typed bibliography paragraphs: same hanging-indent look as a generated list
const BIBH=/^(bibliography|references|works cited|sources|primary sources|secondary sources|secondary literature|select bibliography|literature)\s*:?$/i;
$$('h1,h2,h3,h4,h5,h6',text).forEach(h=>{if(!BIBH.test(h.textContent.trim()))return;let s=h.nextElementSibling;
 while(s&&!/^H[1-6]$/.test(s.tagName)&&s.tagName!=='SECTION'){if(s.tagName==='P')s.classList.add('tb');s=s.nextElementSibling}});
// ---- import review: accept / reject each change right where it stands
const RV=CFG.review;const RS={},RT={};
if(RV){
 const bar=$('.bar');
 if(RV.panel||RV.css){const st=document.createElement('style');st.textContent=RV.css||'';document.head.appendChild(st);
  const f=document.createElement('form');f.id='hw';f.method='post';f.action=RV.action;f.innerHTML='<div id=hwpanel>'+RV.panel+'</div>'+
   '<input type=hidden name=token value="'+esc(CFG.token)+'"><input type=hidden name=id value="'+esc(RV.eid)+'"><input type=hidden name=n value="'+RV.n+'">';
  $('#wrap').before(f)}
 const ids=[];$$('#text [data-u]').forEach(el=>{const id=el.dataset.u;if(!ids.includes(id))ids.push(id)});
 COMMENTS.forEach(c=>{if(c.u&&!ids.includes(c.u))ids.push(c.u)});
 const info=id=>RV.units[id]||{};
 const ctl=id=>{const i=info(id),sp=document.createElement('span');sp.className='uc';sp.dataset.id=id;
  sp.innerHTML=(i.prov?'<span class="tg '+(i.prov==='untracked'?'ut':'')+'" title="'+esc(i.note||'')+'">'+(i.prov==='untracked'?'no Track Changes':'tracked')+'</span>':'')+
   '<button type=button class="a on" data-a=acc>✓ Accept</button><button type=button class=r data-a=rej>✕ Reject</button>'+(i.later?'<button type=button class=l data-a=later title="Decide later: it goes into the chapter as a suggestion signed by the author, to accept or reject in the Text view">Later</button>':'')+(i.new?'<button type=button data-a=edit title="Change the new wording">✎</button>':'');return sp};
 ids.forEach(id=>{RS[id]='acc';const els=$$('#text [data-u="'+id+'"]');if(!els.length)return;const last=els[els.length-1];
  if(els[0].tagName==='DIV'){const b=document.createElement('div');b.className='ucb';b.appendChild(ctl(id));els[0].before(b)}else last.after(ctl(id))});
 function paint(id){const a=RS[id]==='acc',l=RS[id]==='later';$$('[data-u="'+id+'"]').forEach(e=>{e.classList.toggle('rej',!a&&!l);e.classList.toggle('later',l)});$$('.uc[data-id="'+id+'"]').forEach(c=>{$('.a',c).classList.toggle('on',a);$('.r',c).classList.toggle('on',!a&&!l);const lb=$('.l',c);lb&&lb.classList.toggle('on',l)});
  const cc=$$('.cc').find(x=>x.dataset.u===id);if(cc)cc.classList.toggle('rej',!a);count()}
 function count(){const a=ids.filter(i=>RS[i]==='acc').length,l=ids.filter(i=>RS[i]==='later').length;$('#rvcnt').textContent=a+' of '+ids.length+' accepted'+(l?', '+l+' for later':'');$('#rvgo').textContent=l?'Bring in ('+a+' accepted, '+l+' for later)':'Apply '+a+' of '+ids.length}
 const extra=document.createElement('span');extra.style.cssText='display:flex;gap:8px;align-items:center;margin-left:auto';
 extra.innerHTML='<b id=rvcnt></b><button type=button id=rvaa>Accept all</button><button type=button id=rvra>Reject all</button>'+(RV.git?'<label><input type=checkbox id=rvgit checked> commit to Git</label>':'')+'<button type=button id=rvgo class=pbtn'+(RV.stale?' disabled':'')+' style="background:#1F5C73;color:#fff;border-color:#1F5C73">Apply</button>';
 bar.appendChild(extra);
 $('#rvaa').onclick=()=>{ids.forEach(i=>{RS[i]='acc';paint(i)})};$('#rvra').onclick=()=>{ids.forEach(i=>{RS[i]='rej';paint(i)})};
 document.addEventListener('click',e=>{const b=e.target.closest('.uc button,.uc2 button');if(!b)return;const id=b.closest('[data-id]').dataset.id,a=b.dataset.a;
  if(a==='edit'){const host=b.closest('.uc'),nx=host.nextElementSibling;if(nx&&nx.classList&&nx.classList.contains('uedit')){nx.remove();return}
   const d=document.createElement('div');d.className='uedit';d.innerHTML='<textarea>'+esc(RT[id]!==undefined?RT[id]:info(id).new)+'</textarea>';
   const ta=$('textarea',d);ta.oninput=()=>{RT[id]=ta.value};
   const blk=host.closest('p,li,div.ucb,.cc')||host;(blk.classList.contains('ucb')?blk:blk).after(d);ta.focus();return}
  RS[id]=a;paint(id)});
 ids.forEach(paint);count();
 $('#rvgo').onclick=async()=>{if(RV.stale)return;const f=$('#hw'),a=ids.filter(i=>RS[i]==='acc').length,l=ids.filter(i=>RS[i]==='later').length;
  if(!await ask('Apply '+a+' accepted change'+(a==1?'':'s')+(l?', keep '+l+' as suggestions to decide later in the Text view,':'')+' and leave '+(ids.length-a-l)+' out? The old text is saved first.'))return;
  const add=(n,v)=>{const i=document.createElement('input');i.type='hidden';i.name=n;i.value=v;f.appendChild(i)};
  ids.forEach(i=>{add('d_'+i,RS[i]);if(RT[i]!==undefined)add('t_'+i,RT[i])});if($('#rvgit')&&$('#rvgit').checked)add('commit','1');f.submit()}}
// ---- footnotes: copy each note into the margin layer; a note stays open until it is collapsed
const notes=[];let pinfn=null;
// ---- word counts (the bar's "N words"): the text and its notes, as they print; the bibliography apart (a list from the .bib,
// whole or split into refs_* sections, and any typed under its heading, headings included). Not counted: the title block, a
// generated contents list, comments, suggested deletions
function wcounts(){const W=t=>(t.match(/[\p{L}\p{N}][\p{L}\p{N}\p{M}]*(?:['’.-][\p{L}\p{N}][\p{L}\p{N}\p{M}]*)*/gu)||[]).length;const c=$('#text').cloneNode(true),take=l=>l.reduce((a,x)=>{const n=W(x.textContent);x.remove();return a+n},0);
 c.querySelectorAll('.mn,.cc,.critic-cmt,.tracked-del,del,.bm,a.footnote-ref,sup.footnote-ref,.fnnum,header,#title-block-header,script,style,.footnote-back,.footnote-ref,.be,div#contents').forEach(x=>x.remove());
 [...c.children].filter(x=>x.matches('.byl,.affs,#sum,.sub,.abs,.prov')||(x.tagName==='H1'&&!x.id)).forEach(x=>x.remove());
 const notes=take([...c.querySelectorAll('.footnotes')]),LIST='div#refs,div[id^="refs_"],div[id^="refs-"]';let refs=0;
 c.querySelectorAll('section').forEach(s=>{const h=s.firstElementChild,t=h&&/^H[1-6]$/.test(h.tagName)?h.textContent.trim():'';   /* outermost first: one inside a section already taken is empty by then */
  if(c.contains(s)&&(/^(select )?(bibliography|references|works cited)\s*:?$/i.test(t)||(BIBH.test(t)&&s.querySelector(LIST))))refs+=take([s])});
 refs+=take([...c.querySelectorAll(LIST)]);return {body:W(c.textContent),notes,refs}}
(()=>{const b=$('#wcb'),m=$('#wcm');if(!b)return;const f=n=>n.toLocaleString('en-US');let k;const say=()=>{k=wcounts();b.textContent=$('#fwc').textContent=f(k.body+k.notes)+' words'};say();setTimeout(say,1200);   /* again once the page has finished setting itself up */
 b.onclick=e=>{e.stopPropagation();say();const row=(t,n,c)=>'<div'+(c?' class='+c:'')+'><span>'+t+'</span><b>'+f(n)+'</b></div>';
  m.innerHTML=row('Text and notes',k.body+k.notes,'t')+row('Text',k.body)+row('Notes',k.notes)+row('Bibliography',k.refs)+row('With the bibliography',k.body+k.notes+k.refs,'s')+'<p>Citations count as printed. The title, authors, abstract, contents list, comments and suggested deletions are not counted.</p>';
  const on=!m.classList.contains('on');m.classList.toggle('on',on);b.setAttribute('aria-expanded',on)};
 document.addEventListener('click',e=>{if(!e.target.closest('.wcw')){m.classList.remove('on');b.setAttribute('aria-expanded','false')}});document.addEventListener('keydown',e=>{if(e.key==='Escape')m.classList.remove('on')})})();
const isOpen=n=>n.el.classList.contains('open');
function markerFlash(a){if(document.body.classList.contains('rsp'))return;a.classList.remove('flash');void a.offsetWidth;a.classList.add('flash');clearTimeout(a._ft);a._ft=setTimeout(()=>a.classList.remove('flash'),4000)}
function flashNote(n){n.el.classList.remove('flash');void n.el.offsetWidth;n.el.classList.add('flash');setTimeout(()=>n.el.classList.remove('flash'),2500)}
function setOpen(n,v,pin){n.el.classList.toggle('open',v);n.el.classList.toggle('col',!v);n.ref.classList.toggle('on',v);pinfn=v&&pin?n.el:(pinfn===n.el?null:pinfn);syncAll();layout()}
function syncAll(){const all=notes.every(isOpen);$('#xall').textContent=all?'Collapse all footnotes':'Expand all footnotes'}
let flashT=null;function showInText(a){$$('a.footnote-ref.flash').forEach(x=>x.classList.remove('flash'));a.scrollIntoView({block:'center',behavior:'smooth'});
 a.classList.remove('flash');void a.offsetWidth;a.classList.add('flash');clearTimeout(flashT);flashT=setTimeout(()=>a.classList.remove('flash'),5000)}
function seeNote(n){const r=n.el.getBoundingClientRect(),h=innerHeight,top=64;
 if(r.top<top||r.bottom>h-20)scrollBy({top:(r.top<top?r.top-top-60:r.bottom-h+60),behavior:'smooth'})}
$$('a.footnote-ref',text).forEach(a=>{const id=a.getAttribute('href').slice(1),li=document.getElementById(id);if(!li)return;
 const c=li.cloneNode(true);$$('a.footnote-back',c).forEach(x=>x.remove());
 const d=document.createElement('div');d.className='mn col';d.innerHTML='<span class=n title="Go to the text">'+a.textContent+'</span> <span class=t>'+c.innerHTML+'</span><div class=go><span>↑ Show in text</span> &nbsp; <span>Collapse</span>'+(CFG.edit&&c.querySelector('span.bm')?' &nbsp; <span class=ped>✎ Edit</span>':'')+'</div>';
 if(c.querySelector('.ins,.del'))d.classList.add('hasch');
 fnl.appendChild(d);$$('a[href^="http"]',d).forEach(x=>{x.target='_blank';x.rel='noopener'});const n={ref:a,el:d};notes.push(n);
 d.addEventListener('mouseenter',()=>a.classList.add('on'));d.addEventListener('mouseleave',()=>{if(!isOpen(n))a.classList.remove('on')});
 a.addEventListener('click',e=>{if(!document.body.classList.contains('fn-on'))return;e.preventDefault();
  if(!isOpen(n))setOpen(n,true,true);else{pinfn=d;layout()}flashNote(n);markerFlash(a);setTimeout(()=>seeNote(n),180)});
 d.addEventListener('click',e=>{if(e.target.closest('a'))return;markerFlash(a);if(!isOpen(n)){setOpen(n,true,true);setTimeout(()=>seeNote(n),180)}});
 const go=$$('.go span',d);go[0].onclick=e=>{e.stopPropagation();showInText(a)};
 go[1].onclick=e=>{e.stopPropagation();setOpen(n,false)};
 $('.n',d).onclick=e=>{e.stopPropagation();showInText(a)};
 const pe=$('.ped',d);if(pe)pe.onclick=e=>{e.stopPropagation();editBlock(c.querySelector('span.bm').dataset.b,c.querySelector('span.bm').dataset.k)};
});
// notes at the end: the note's number is the way back to its mark in the text (the ↩ arrows go)
$$('a.footnote-ref',text).forEach(a=>{const li=document.getElementById(a.getAttribute('href').slice(1));if(!li||li.querySelector('.fnnum'))return;
 $$('a.footnote-back',li).forEach(x=>x.remove());
 const k=document.createElement('a');k.className='fnnum';k.href='#'+(a.id||'');k.textContent=a.textContent.trim();k.title='Back to the text';
 k.onclick=e=>{e.preventDefault();showInText(a)};li.prepend(k);
 a.addEventListener('click',e=>{if(document.body.classList.contains('fn-on'))return;e.preventDefault();li.scrollIntoView({block:'center',behavior:'smooth'});
  li.classList.remove('blkflash');void li.offsetWidth;li.classList.add('blkflash');setTimeout(()=>li.classList.remove('blkflash'),2800)})});
// ---- comments: highlight the anchor, build a card
const cards=[];let active=null,cflash=null;
function cardHtml(c){
 const badge=c.state==='new'?'<span class="badge new">new comment</span>':c.state==='removed'?'<span class="badge removed">removed</span>':'';
 return badge+c.entries.map((e,k)=>'<div class="msg '+(e.reply?'reply':'')+'"><div class=who><span class=av style="background:'+color(e.who)+'">'+initials(e.who)+'</span><b>'+esc(e.who)+'</b><i>'+esc(e.when.replace('T',' ').replace(/:\d\dZ$/,''))+'</i></div><div class=tx>'+e.html+'</div></div>').join('')+
 '<div class=act><span class=go2>Show in text</span>'+(CFG.edit?'<span class=rep>Reply</span>':'')+(RV&&c.u?'<span class=uc data-id="'+c.u+'"><button type=button class="a on" data-a=acc>✓ Accept</button><button type=button class=r data-a=rej>✕ Reject</button></span>':'')+(CHG?'':'<span class=res>'+(c.resolved?'Reopen':'Resolve')+'</span>')+'</div>'}
$$('.rvmark',text).forEach(m=>{const c=COMMENTS[+m.dataset.i];let host=m.previousElementSibling;
 while(host&&!/^(P|BLOCKQUOTE|UL|OL|H[1-6]|DIV)$/.test(host.tagName))host=host.previousElementSibling;
 if(host&&host.classList.contains('rvmark'))host=null;
 let anchorEl=host||m,mk=null;
 if(c.note){const k=FNKEYS.indexOf(c.note);if(k>=0&&notes[k]){anchorEl=notes[k].ref}}
 else if(host&&c.anchor){const want=norm(c.anchor.replace(/\s*(\.\.\.|…)$/,'')).toLowerCase();
  const w=document.createTreeWalker(host,NodeFilter.SHOW_TEXT);let n,full='',map=[];
  while(n=w.nextNode()){const v=n.nodeValue;for(let k=0;k<v.length;k++){map.push([n,k]);full+=v[k]}}
  const nf=full.replace(/[‘’‛]/g,"'").replace(/[“”]/g,'"').replace(/\s/g,' ').toLowerCase();let i=nf.indexOf(want),len=want.length;
  for(let o=1,k=i;o<(c.occ||1)&&k>=0;o++){k=nf.indexOf(want,k+1);if(k>=0)i=k}/* "(2)" after the phrase: the second time the words occur */
  if(i<0){i=nf.indexOf(want.slice(0,40));len=Math.min(len,40)}
  if(i<0&&map.length){/* the phrase is gone from its paragraph: mark the paragraph's last word instead */
   const inSup=k=>!!map[k][0].parentNode.closest('sup,.footnote-ref');
   let e=map.length-1;while(e>=0&&(inSup(e)||!/[\p{L}\p{N}]/u.test(full[e])))e--;
   if(e>=0){let s0=e;while(s0>0&&!inSup(s0-1)&&!/[\s\u00a0]/.test(full[s0-1]))s0--;i=s0;len=e-s0+1}}
  if(i>=0&&len>0){try{const a0=map[i],a1=map[Math.min(i+len-1,map.length-1)];const r=document.createRange();r.setStart(a0[0],a0[1]);r.setEnd(a1[0],a1[1]+1);
   mk=document.createElement('mark');mk.className='cm';mk.dataset.i=m.dataset.i;try{r.surroundContents(mk)}catch(e){mk.appendChild(r.extractContents());r.insertNode(mk)}anchorEl=mk}catch(e){mk=null}}}
 const d=document.createElement('div');d.dataset.u=c.u||'';d.dataset.idx=c.idx;d.className='cc'+(c.top?' top':'')+(c.resolved?' resolved':'')+(c.state?' st-'+c.state:'');d.innerHTML=cardHtml(c);
 $$('.tx',d).forEach(t=>t.scrollHeight>150&&t.classList.add('big'));
 cml.appendChild(d);const card={el:d,anchor:anchorEl,mark:mk,host:host,c:c};cards.push(card);
 const sel=()=>{cards.forEach(x=>{x.el.classList.remove('on');x.mark&&x.mark.classList.remove('on')});d.classList.add('on');mk&&mk.classList.add('on');active=card;layout();};card.sel=sel;
 d.addEventListener('click',()=>{const B=document.body.classList;if(B.contains('cm-pin'))return void(sel(),showCm(card),setTimeout(wire,450));if(d.parentNode===cml&&B.contains('cm-on'))hold(d,sel);else sel();if(B.contains('stk'))showCm(card)});
 $('.go2',d).onclick=e=>{e.stopPropagation();sel();showCm(card)};
 mk&&mk.addEventListener('click',()=>{sel();if(document.body.classList.contains('stk'))d.scrollIntoView({block:'nearest',behavior:'smooth'})});
 const rs=$('.res',d);rs&&(rs.onclick=async e=>{e.stopPropagation();const want=!d.classList.contains('resolved');
  if(CFG.edit){const j=await post('/read/comment',{chapter:CFG.chapter,idx:c.idx,sig:c.sig,action:want?'resolve':'unresolve'});if(!j.ok){alert(j.error);return}c.sig=j.sig}
  d.classList.toggle('resolved',want);c.resolved=want;rs.textContent=want?'Reopen':'Resolve';layout()});
 const dl=$('.del2',d);dl&&(dl.onclick=async e=>{e.stopPropagation();if(!await ask('Delete this comment thread from the chapter? You can undo it right afterwards, or from the History page.'))return;
  const j=await post('/read/comment',{chapter:CFG.chapter,idx:c.idx,sig:c.sig,action:'delete'});if(!j.ok){alert(j.error);return}
  try{sessionStorage.setItem('rvscroll',String(scrollY));sessionStorage.setItem('rvmsg',JSON.stringify({m:'Comment deleted',u:j.undo}))}catch(e){}location.reload()});
 const rp=$('.rep',d);rp&&(rp.onclick=e=>{e.stopPropagation();if($('.rbox',d))return;const b=document.createElement('div');b.className='rbox';
  b.innerHTML='<textarea placeholder="Write a reply…"></textarea><div class=err></div><div class=row><button type=button class=send>Send</button><button type=button class=alt>Cancel</button></div>';
  d.insertBefore(b,$('.act',d));const ta=$('textarea',b);ta.focus();b.onclick=ev=>ev.stopPropagation();
  $('.alt',b).onclick=()=>{b.remove();layout()};
  $('.send',b).onclick=async()=>{const t=ta.value.trim();if(!t)return;const j=await post('/read/comment',{chapter:CFG.chapter,idx:c.idx,sig:c.sig,action:'reply',text:t});
   if(!j.ok){$('.err',b).textContent=j.error;return}c.sig=j.sig;const r=document.createElement('div');r.className='msg reply';
   r.innerHTML='<div class=who><span class=av style="background:'+color(j.who)+'">'+initials(j.who)+'</span><b>'+esc(j.who)+'</b><i>'+esc(j.when.replace('T',' ').replace(/:\d\dZ$/,''))+'</i></div><div class=tx>'+j.html+'</div>';
   d.insertBefore(r,b);b.remove();layout()};layout()});
 m.remove();
});
function showCm(card){$$('.flash,.flashp').forEach(x=>x.classList.remove('flash','flashp'));const t=card.mark||card.host||card.anchor;t.scrollIntoView({block:'center',behavior:'smooth'});
 const k=card.mark?'flash':'flashp';t.classList.remove(k);void t.offsetWidth;t.classList.add(k);clearTimeout(cflash);cflash=setTimeout(()=>t.classList.remove(k),5000)}
// an "N open comments" clicked (the workspace calls this, or ?cm=1): the side panel with the comments only, the first open one
// chosen and in view; with a number (?c=3, from To do and Comments) that one. The filter you chose yourself is not changed
function cmGo(idx){const at=x=>$$('.rvmark',text).findIndex(m=>COMMENTS[+m.dataset.i]===x.c),open=cards.filter(c=>!c.el.classList.contains('resolved')).sort((a,b)=>at(a)-at(b));
 const k=(idx!=null&&cards.find(c=>String(c.c.idx)===String(idx)))||open[0];if(!k){rvToast('No open comments',3000);return true}
 RFLT='cm';if(FLT!=='all'&&FLT!=='cm')FLT='all';RPN=null;sgact=null;chact=null;if(VW.place==='hidden'&&innerWidth>=760)setView({place:'side'});if(k.el.classList.contains('resolved')&&VW.res!=='1')setView({res:'1'});
 k.sel();showCm(k);setTimeout(wire,450);return true}
window.__cmGo=()=>cmGo();
// ---- suggestions (CriticMarkup in the file, spans here): a card each in the comment column, Accept or Reject
// a suggestion clicked in the text: the side panel opens at its card, and the words stay where they are on the screen
function sugOpen(x,sel){const y=x.getBoundingClientRect().top;if(RFLT!=='all'&&RFLT!=='sg')RFLT='all';if(VW.place==='hidden'&&innerWidth>=760)setView({place:'side'});sel();
 const d=x.getBoundingClientRect().top-y;if(Math.abs(d)>1){scrollBy(0,d);wire()}}
const SUGS=[];let sgact=null;const CHGS=[];let chact=null;
// a card clicked in the margin stays where it is: the text scrolls so that what it is about comes level with it
function hold(card,sel){const y=card.getBoundingClientRect().top;card.style.transition='none';sel();const ny=card.getBoundingClientRect().top;if(Math.abs(ny-y)>1)scrollBy(0,ny-y);
 requestAnimationFrame(()=>{card.style.transition=''});wire();setTimeout(wire,220)}
// the chosen card and the words it is about, joined by a line (as Pages does): under the words, out to the margin, to the card
function wire(){let s=document.getElementById('wire');const ok=g=>g&&g.el.style.display!=='none'&&g.el.isConnected&&g.els[0].isConnected;
 const cg=active&&(active.mark||active.anchor)&&!document.body.classList.contains('cm-pop')?{el:active.el,els:[active.mark||active.anchor]}:null;
 const nn=RPN&&document.body.classList.contains('rsp')?notes.find(x=>x.el===RPN):null,ng=nn&&nn.ref.isConnected&&RPN.isConnected&&RPN.offsetParent?{el:RPN,els:[nn.ref],note:1}:null;
 const g=ok(chact)?chact:ok(sgact)?sgact:ng?ng:(cg&&cg.el.isConnected&&cg.el.offsetParent&&cg.els[0].isConnected?cg:null);if(!g||!(document.body.classList.contains('cm-on')||document.body.classList.contains('rsp')||g===cg)){if(s)s.remove();return}
 if(!s){s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.id='wire';s.setAttribute('aria-hidden','true');document.body.appendChild(s)}
 const rs=[...g.els[0].getClientRects()].filter(r=>r.width>0),t=rs[0]||g.els[0].getBoundingClientRect(),c=g.el.getBoundingClientRect(),X=scrollX,Y=scrollY;
 const de=document.documentElement;s.setAttribute('width',de.scrollWidth);s.setAttribute('height',de.scrollHeight);
 const tx=$('#text').getBoundingClientRect().right+X+10,y1=t.bottom+Y+1,x2=c.left+X,y2=c.top+Y+Math.min(c.height/2,60),col=g===chact?'#1F5C73':g===ng?'#5B8FA8':g===cg?'#C9A227':'#B7791F';
 // a whole block (a quotation, a paragraph): the line starts from the middle of its right edge; words: underlined, then out
 const blk=rs.length<=1&&t.height>40;
 if(blk){const ym=t.top+Y+t.height/2,xr=t.right+X+4;s.innerHTML='<path d="M'+xr+' '+ym+'H'+Math.max(tx,xr+6)+'L'+(x2-6)+' '+y2+'H'+x2+'" fill="none" stroke="'+col+'" stroke-width="1.4" stroke-opacity=".75"/><circle cx="'+xr+'" cy="'+ym+'" r="3" fill="'+col+'"/>';return}
 // words: the line leaves from the right end of their last line, as in Edit
 const le=g.els[g.els.length-1],lr=[...le.getClientRects()].filter(r=>r.width>0),R=lr[lr.length-1]||rs[rs.length-1]||t,x0=R.right+X+2,y0=R.top+Y+R.height/2;
 s.innerHTML='<path d="M'+x0+' '+y0+'H'+Math.max(tx,x0+10)+'L'+(x2-6)+' '+y2+'H'+x2+'" fill="none" stroke="'+col+'" stroke-width="1.4" stroke-opacity=".75"/><circle cx="'+x0+'" cy="'+y0+'" r="2.6" fill="'+col+'"/>'}
addEventListener('resize',()=>wire());
document.addEventListener('click',e=>{if(!(chact||sgact)||e.target.closest('.cc,[data-u],.tracked-ins,.tracked-del,#rsp'))return;
 [chact,sgact].forEach(g=>{if(g){g.el.classList.remove('on');g.els.forEach(y=>y.classList.remove('on'))}});chact=sgact=null;layout()});
(()=>{const by={};$$('.tracked-ins,.tracked-del',text).forEach(x=>{const i=x.dataset.i;if(i==null)return;(by[i]=by[i]||[]).push(x)});
 Object.keys(by).sort((a,b)=>a-b).forEach(i=>{const els=by[i],a=els[0];const d=document.createElement('div');d.className='cc sgc';
  const q=t=>'“'+(t.length>90?t.slice(0,88)+'…':t)+'”',e2=t=>esc(q(t));const del=els.find(x=>x.classList.contains('tracked-del')),ins=els.find(x=>x.classList.contains('tracked-ins'));
  const what=del&&ins?'Replace <del>'+e2(del.textContent)+'</del> with <ins>'+e2(ins.textContent)+'</ins>':ins?'Add <ins>'+e2(ins.textContent)+'</ins>':'Delete <del>'+e2(del.textContent)+'</del>';
  d.innerHTML='<div class=who><b>'+esc(a.dataset.author||'Suggestion')+'</b><span>'+esc(a.dataset.date||'')+'</span></div><div class=what>'+what+'</div>'+((els[els.length-1].dataset.note)?'<div class=snote>'+esc(dsh(els[els.length-1].dataset.note))+'</div>':'')+'<div class=r><button type=button class=ok>Accept</button><button type=button>Reject</button></div>';
  cml.appendChild(d);const sg={el:d,els,i};SUGS.push(sg);
  const sel=()=>{sgact=sg;SUGS.forEach(x=>{x.el.classList.toggle('on',x===sg);x.els.forEach(y=>y.classList.toggle('on',x===sg))});layout()};
  d.addEventListener('click',e=>{e.stopPropagation();hold(d,sel)});
  els.forEach(x=>x.addEventListener('click',e=>{e.stopPropagation();sugOpen(x,sel)}));
  const bs=d.querySelectorAll('button');bs.forEach((b,k)=>b.onclick=async e=>{e.stopPropagation();const j=await post('/write/suggestion',{chapter:CFG.chapter,i,accept:k===0?'1':''});
   if(!j.ok){rvToast(j.error||'Not saved',6000);return}try{sessionStorage.setItem('rvscroll',String(scrollY));sessionStorage.setItem('rvmsg',JSON.stringify({m:k===0?'Suggestion accepted':'Suggestion rejected',u:j.undo}))}catch(x){}location.reload()})})})();
// a CriticMarkup comment ({>>…<<}, the 💬 in the text) is listed with the suggestions too
$$('.critic-cmt',text).forEach(c=>{const d=document.createElement('div');d.className='cc sgc scm';const t=c.dataset.note||'';
 d.innerHTML='<div class=who><b>Comment in the text</b></div><div class=snote></div>';d.querySelector('.snote').textContent=dsh(t);
 cml.appendChild(d);const sg={el:d,els:[c],i:null};SUGS.push(sg);
 const sel=()=>{sgact=sg;SUGS.forEach(x=>{x.el.classList.toggle('on',x===sg);x.els.forEach(y=>y.classList.toggle('on',x===sg))});layout()};
 d.addEventListener('click',e=>{e.stopPropagation();hold(d,sel)});c.addEventListener('click',e=>{e.stopPropagation();sel()})});
document.body.classList.toggle('hassug',SUGS.length>0);
let FLT='all';try{FLT=localStorage.getItem('ve-flt')||'all'}catch(e){}
let NOSUG=false;try{NOSUG=localStorage.getItem('ve-nosug')==='1'}catch(e){}
function eye(){const e=$('#eye');document.body.classList.toggle('nosug',NOSUG);if(!e)return;e.setAttribute('aria-pressed',NOSUG);e.querySelector('span').textContent=NOSUG?'Suggestions hidden':'Suggestions shown'}
eye();if($('#eye'))$('#eye').onclick=()=>{NOSUG=!NOSUG;try{localStorage.setItem('ve-nosug',NOSUG?'1':'0')}catch(e){}eye();layout()};
function chips(){const c=$('#chips'),b=document.body;if(!c)return;const has={cm:cards.length>0,fn:notes.length>0&&!CHG,sg:b.classList.contains('cm-on')&&SUGS.length>0&&!NOSUG,ch:b.classList.contains('cm-on')&&CHGS.length>0};
 const kinds=[['all','All'],['cm','Comments'],['fn','Notes'],['sg','Suggestions'],['ch','Changes']].filter(k=>k[0]==='all'||has[k[0]]);if(FLT!=='all'&&!has[FLT])FLT='all';
 const since=false;   // the Changes mode at the top does this (Dec 7)
 const show=b.classList.contains('rv2')&&(kinds.length>1||since);c.classList.toggle('on',show);if(!show)return;
 c.innerHTML='';
 // the history: pick a point and the text shows what changed since then, with a card for each change
 if(since){const sel=document.createElement('select');sel.className='since';sel.setAttribute('aria-label','Show changes since');
  sel.innerHTML='<option value="">Changes since…</option>'+window.SINCE.map(o=>'<option value="'+esc(o[0])+'">'+esc(o[1])+'</option>').join('');
  sel.onchange=()=>{if(!sel.value)return;const u='/changes/'+encodeURIComponent(CFG.chapter)+'?since='+encodeURIComponent(sel.value);try{if(window.parent!==window&&window.parent.__go){window.parent.__go(u);return}}catch(e){}location.href=u+(CFG.v?'&v='+encodeURIComponent(CFG.v):'')};c.append(sel)}
 // a chip filters the margin; Comments and Notes also say, on hover, where they go (margin, end or top, pop-up, hidden)
 const inM=k=>k==='cm'?CMM&&b.classList.contains('cm-on'):k==='fn'?b.classList.contains('fn-on'):true;
 kinds.forEach(([k,t])=>{const x=document.createElement('button');x.type='button';x.className=(FLT===k?'on':'')+(inM(k)?'':' off');x.textContent=t;x.setAttribute('aria-pressed',FLT===k);
  if(k==='cm'||k==='fn'){x.innerHTML+='<span class=cv aria-hidden=true>▾</span>';x.setAttribute('aria-haspopup','menu');x.addEventListener('mouseenter',()=>{if(!window.NARROW)chipMenu(x,k)});x.addEventListener('mouseleave',()=>chipMenu.t=setTimeout(()=>chipMenu(null),260))}
  x.onclick=()=>{if(!inM(k)){chipMenu(x,k);return}FLT=k;try{localStorage.setItem('ve-flt',k)}catch(e){}layout()};c.append(x)});
 const bar=$('#rebar');let L=(b.classList.contains('cm-on')?cml:fnl).getBoundingClientRect();
 if(!b.classList.contains('margin')){const sh=$('#sheet').getBoundingClientRect();c.style.left=Math.max(8,sh.right-c.offsetWidth-14)+'px'}else c.style.left=L.left+'px';
 c.style.top=((bar?bar.getBoundingClientRect().bottom:40)+6)+'px'}
function chipMenu(btn,k){let m=$('#chmenu');clearTimeout(chipMenu.t);if(!btn){if(m)m.classList.remove('on');return}
 if(!m){m=document.createElement('div');m.id='chmenu';m.setAttribute('role','menu');document.body.appendChild(m);m.addEventListener('mouseenter',()=>clearTimeout(chipMenu.t));m.addEventListener('mouseleave',()=>chipMenu.t=setTimeout(()=>chipMenu(null),260))}
 const opts=k==='fn'?[['margin','In the margin'],['end','At the end'],['hidden','Hidden']]:[['margin','In the margin'],['popup','Pop-up on click'],['hidden','Hidden']];
 const cur=VW[k];m.innerHTML='<div class=mh>'+(k==='fn'?'Notes':'Comments')+'</div>';
 {const a=document.createElement('button');a.type='button';a.setAttribute('role','menuitemradio');a.innerHTML='<i></i>Side panel';a.onclick=e=>{e.stopPropagation();VW.place='side';try{localStorage.setItem('ve-review',JSON.stringify(VW))}catch(x){}applyView();chipMenu(null)};m.append(a)}
 opts.forEach(([v,t])=>{const a=document.createElement('button');a.type='button';a.setAttribute('role','menuitemradio');a.setAttribute('aria-checked',cur===v);a.className=cur===v?'on':'';a.innerHTML='<i>'+(cur===v?'✓':'')+'</i>';a.append(t);if(v==='margin'&&window.NARROW){a.disabled=true;a.title='The window is too narrow for a margin';a.append(' (window too narrow)')}
  a.onclick=e=>{e.stopPropagation();VW[k]=v;VW.place='margin';try{localStorage.setItem('ve-review',JSON.stringify(VW))}catch(x){}applyView();chipMenu(null)};m.append(a)});
 const ex=(t,msg)=>{const a=document.createElement('button');a.type='button';a.className='ex';a.textContent=t;a.onclick=e=>{e.stopPropagation();postMessage(msg,location.origin);chipMenu(null)};return a};
 if(cur==='margin'){const r=document.createElement('div');r.className='mr';r.append(k==='fn'?ex('Open all',{xall:'open'}):ex('Open all',{cxall:'open'}),k==='fn'?ex('Close all',{xall:'close'}):ex('Close all',{cxall:'close'}));m.append(r)}
 const save=()=>{try{localStorage.setItem('ve-review',JSON.stringify(VW))}catch(x){}applyView()};
 if(k==='cm'&&cur==='margin'){const l=document.createElement('label');l.innerHTML='<input type=checkbox> All at the top of the margin';l.firstChild.checked=VW.cmpin==='1';l.firstChild.onchange=e=>{VW.cmpin=e.target.checked?'1':'0';save()};m.append(l)}
 if(k==='cm'){const l=document.createElement('label');l.innerHTML='<input type=checkbox> Show resolved';l.firstChild.checked=VW.res==='1';l.firstChild.onchange=e=>{VW.res=e.target.checked?'1':'0';try{localStorage.setItem('ve-review',JSON.stringify(VW))}catch(x){}applyView()};m.append(l)}
 const r=btn.getBoundingClientRect();m.style.left=Math.min(r.left,innerWidth-230)+'px';m.style.top=(r.bottom+4)+'px';m.classList.add('on')}
function topOf(el,layer){return el.getBoundingClientRect().top-layer.getBoundingClientRect().top}
function stack(items,pin){
 items.sort((a,b)=>a.y-b.y);let y=-1e9;
 items.forEach(it=>{it.top=Math.max(it.y,y);y=it.top+it.el.offsetHeight+8});
 if(pin){const k=items.findIndex(i=>i.el===pin);if(k>=0){items[k].top=items[k].y;let b=items[k].top;
  for(let j=k-1;j>=0;j--){b=Math.min(items[j].top,b-items[j].el.offsetHeight-8);items[j].top=b}
  let f=items[k].top+items[k].el.offsetHeight+8;for(let j=k+1;j<items.length;j++){items[j].top=Math.max(items[j].top,f);f=items[j].top+items[j].el.offsetHeight+8}
  const mn=Math.min(...items.map(i=>i.top));if(mn<0)items.forEach(i=>i.top-=mn)}}
}
// ---- the side panel (as in Edit): notes, comments and suggestions in one column at the right, in the order of the text
let RFLT='all';try{RFLT=localStorage.getItem('ve-flt')||'all'}catch(e){}let RPN=null;
function rsideDraw(){let P=$('#rside');const B=document.body;
 if(!B.classList.contains('rsp')){if(P){notes.forEach(n=>{n.el.classList.remove('pon');fnl.appendChild(n.el)});cards.forEach(c=>{if(P.contains(c.el))cml.appendChild(c.el)});SUGS.forEach(g=>{if(P.contains(g.el))cml.appendChild(g.el)});CHGS.forEach(g=>{if(P.contains(g.el))cml.appendChild(g.el)});P.remove()}return}
 if(!P){P=document.createElement('aside');P.id='rside';P.setAttribute('aria-label','Notes and comments');P.innerHTML='<div class=sf></div><div class=sl></div><div class=sfoot>'+(CFG.edit?'Select words and right-click → Comment.':'Click a card to find its place in the text.')+'</div>';document.body.append(P);window.veGrip&&veGrip(P,'ve-rpw','left',220,600);
  P.querySelector('.sl').addEventListener('scroll',()=>wire(),{passive:true});
  P.addEventListener('click',e=>{const c=e.target.closest('.cc,.mn');if(!c||e.target.closest('button,a,textarea,input'))return;
   const n=notes.find(x=>x.el===c),k=cards.find(x=>x.el===c),g=SUGS.find(x=>x.el===c)||CHGS.find(x=>x.el===c);const at=n?n.ref:k?(k.mark||k.anchor):g?g.els[0]:null;if(!at)return;
   setTimeout(()=>{const r=at.getBoundingClientRect(),top=($('#rebar')?$('#rebar').getBoundingClientRect().bottom:40)+20;if(r.top<top||r.bottom>innerHeight-40){scrollBy({top:r.top-(top+innerHeight)/2,behavior:'smooth'});setTimeout(wire,450)}},30)},true);
  /* the page scrolls under the panel: the line follows its words (once a frame) */
  {let q=0;addEventListener('scroll',()=>{if(!q)q=requestAnimationFrame(()=>{q=0;if(document.body.classList.contains('rsp'))wire()})},{passive:true});addEventListener('resize',()=>wire());P.addEventListener('transitionend',()=>wire())}
  // a card clicked: its words come into view
  P.addEventListener('click',e=>{const c=e.target.closest('.cc,.mn');if(!c||e.target.closest('button,a,textarea,input,.act'))return;
   const n=notes.find(x=>x.el===c),k=cards.find(x=>x.el===c),g=SUGS.find(x=>x.el===c)||CHGS.find(x=>x.el===c);const at=n?n.ref:k?(k.mark||k.anchor):g?g.els[0]:null;
   if(n){RPN=RPN===n.el?null:n.el;if(RPN){sgact=null;chact=null}}else if(k||g)RPN=null;
   if(at){const r=at.getBoundingClientRect(),top=($('#rebar')?$('#rebar').getBoundingClientRect().bottom:40)+20;if(r.top<top||r.bottom>innerHeight-40)at.scrollIntoView({block:'center',behavior:'smooth'})}
   rsideDraw();setTimeout(wire,350)})}
 P.style.top=($('#rebar')?$('#rebar').getBoundingClientRect().bottom:40)+'px';
 const res=VW.res==='1',its=[];
 if(!CHG)notes.forEach(n=>its.push({k:'fn',e:n.el,at:n.ref}));
 CHGS.forEach(g=>{g.el.style.display='';its.push({k:'ch',e:g.el,at:g.els[0]})});
 cards.forEach(c=>{if(!res&&c.el.classList.contains('resolved'))return;if(c.el.parentNode&&c.el.parentNode.id==='cbub')return;its.push({k:'cm',e:c.el,at:c.mark||c.anchor})});
 if(!NOSUG)SUGS.forEach(g=>{g.el.style.display='';its.push({k:'sg',e:g.el,at:g.els[0]})});
 its.sort((a,b)=>a.at===b.at?0:(a.at.compareDocumentPosition(b.at)&Node.DOCUMENT_POSITION_FOLLOWING?-1:1));
 const cnt={cm:0,fn:0,sg:0,ch:0};its.forEach(i=>cnt[i.k]++);if(RFLT!=='all'&&!cnt[RFLT])RFLT='all';
 const sf=P.querySelector('.sf');sf.innerHTML='';[['all','All'],['ch','Changes'],['cm','Comments'],['fn','Notes'],['sg','Suggestions']].filter(([k])=>k==='all'||cnt[k]).forEach(([k,t])=>{const b=document.createElement('button');b.type='button';b.className=RFLT===k?'on':'';b.textContent=t;
  b.onclick=()=>{RFLT=k;try{localStorage.setItem('ve-flt',k)}catch(x){}rsideDraw();wire()};sf.append(b)});
 const sp=document.createElement('span');sp.className='sp';const vb=document.createElement('button');vb.type='button';vb.className='vw';vb.textContent='View ▾';vb.title='Show resolved comments';vb.onclick=()=>placeMenu(vb);sf.append(sp,vb);
 const L=P.querySelector('.sl'),y=L.scrollTop,show=its.filter(i=>RFLT==='all'||RFLT===i.k).map(i=>i.e);
 [...L.children].forEach(x=>{if(!show.includes(x)){if(notes.some(n=>n.el===x))fnl.appendChild(x);else if(x.classList.contains('cc'))cml.appendChild(x);else x.remove()}});
 notes.forEach(n=>n.el.classList.toggle('pon',n.el===RPN));
 show.forEach(x=>L.appendChild(x));if(!show.length){const d=document.createElement('div');d.className='none';d.textContent=RFLT==='all'?'No notes or comments.':'None here.';L.append(d)}
 L.scrollTop=y;const on=L.querySelector('.cc.on,.mn.pon,.cc.chc.on');if(on){const r=on.getBoundingClientRect(),lr=L.getBoundingClientRect();if(r.top<lr.top||r.bottom>lr.bottom)on.scrollIntoView({block:'nearest'})}}
function setView(o){Object.assign(VW,o);try{localStorage.setItem('ve-review',JSON.stringify(VW))}catch(x){}applyView()}
function sidePanel(on){if(on===undefined)on=VW.place==='hidden';setView({place:on?'side':'hidden'})}
{const sb=document.getElementById('sbp');if(sb)sb.onclick=()=>sidePanel()}
function placeMenu(btn){const its=[{label:'Show resolved comments',on:VW.res==='1',fn:()=>setView({res:VW.res==='1'?'0':'1'})}];
 if(CFG.edit&&!CHG&&!RV)its.push(null,{label:'Remove resolved comments…',off:!cards.some(c=>c.el.classList.contains('resolved')),fn:purge});
 RichEd.popMenu(btn,its)}
async function purge(){const c=await post('/read/comment',{chapter:CFG.chapter,action:'purge',dry:'1'});if(!c.ok||!c.n){rvToast(c.error||'No resolved comments',4000);return}
 if(!(await ask('Remove '+(c.n===1?'the resolved comment':'the '+c.n+' resolved comments')+' from this '+(CFG.chapter==='paper'?'paper':'chapter')+'? Replies go too. Open comments stay.','Remove')))return;
 const j=await post('/read/comment',{chapter:CFG.chapter,action:'purge',sig:c.sig});if(!j.ok){rvToast(j.error||'Not saved',6000);return}
 try{sessionStorage.setItem('rvscroll',String(scrollY));sessionStorage.setItem('rvmsg',JSON.stringify({m:j.n===1?'Resolved comment removed':j.n+' resolved comments removed',u:j.undo}))}catch(e){}location.reload()}
// a note's number in the text, with the panel open: its card lights up and comes into view
text.addEventListener('click',e=>{const a=e.target.closest('a.footnote-ref');if(!a||!document.body.classList.contains('rsp'))return;e.preventDefault();e.stopImmediatePropagation();
 const li=document.getElementById(a.getAttribute('href').slice(1));if(li){li.scrollIntoView({block:'center',behavior:'smooth'});li.classList.remove('flash');void li.offsetWidth;li.classList.add('flash');setTimeout(()=>li.classList.remove('flash'),2500)}
 const n=notes.find(x=>x.ref===a);if(!n)return;RPN=n.el;sgact=null;chact=null;if(RFLT!=='all'&&RFLT!=='fn')RFLT='all';rsideDraw();setTimeout(wire,350)},true);
function layout(){const b=document.body;const res=$('#tres').checked;
 if(b.classList.contains('rsp')){cards.forEach(c=>{c.mark&&c.mark.classList.toggle('res',VW.res!=='1'&&c.el.classList.contains('resolved'))});rsideDraw();$('#ccount').textContent='('+cards.filter(c=>!c.el.classList.contains('resolved')).length+')';wire();clearTimeout(layout.w);layout.w=setTimeout(wire,200);return}
 cards.forEach(c=>{c.mark&&c.mark.classList.toggle('res',!res&&c.el.classList.contains('resolved'))});
 if(b.classList.contains('rv2')){const it=[];chips();const F=FLT,okF=k=>F==='all'||F===k;
  notes.forEach(n=>{n.el.style.visibility=okF('fn')?'':'hidden'});if(b.classList.contains('fn-on')&&okF('fn'))notes.forEach(n=>it.push({el:n.el,y:topOf(n.ref,fnl)-2}));
  const vis=cards.filter(c=>(res||!c.el.classList.contains('resolved'))&&okF('cm'));cards.forEach(c=>{if(c.el.parentNode===cml)c.el.style.display=vis.includes(c)&&CMM?'':'none'});
  if(b.classList.contains('cm-on')&&CMM)vis.forEach(c=>{if(c.el.parentNode===cml)it.push({el:c.el,y:topOf(c.mark||c.anchor,cml)-4})});
  SUGS.forEach(g=>{const on=b.classList.contains('cm-on')&&okF('sg')&&!NOSUG;g.el.style.display=on?'':'none';if(on)it.push({el:g.el,y:topOf(g.els[0],cml)-4})});
  CHGS.forEach(g=>{const on=b.classList.contains('cm-on')&&okF('ch');g.el.style.display=on?'':'none';if(on)it.push({el:g.el,y:topOf(g.els[0],cml)-4})});
  stack(it,(active&&active.el)||pinfn||(sgact&&sgact.el)||(chact&&chact.el));it.forEach(i=>i.el.style.top=Math.max(i.top,0)+'px');
  const h=Math.max(0,...it.map(i=>i.top+i.el.offsetHeight));fnl.style.minHeight=cml.style.minHeight=h+'px';
  {const t=$('#cmtop');if(t){const L=cml.getBoundingClientRect(),ch=$('#chips');t.style.left=L.left+'px';t.style.width=Math.max(240,L.width)+'px';t.style.top=((ch&&ch.classList.contains('on')?ch.getBoundingClientRect().bottom:($('#rebar')?$('#rebar').getBoundingClientRect().bottom:40))+8)+'px'}}
  $('#ccount').textContent='('+cards.filter(c=>!c.el.classList.contains('resolved')).length+')';wire();clearTimeout(layout.w);layout.w=setTimeout(wire,200);return}
 if(b.classList.contains('fn-on')){const it=notes.map(n=>({el:n.el,y:topOf(n.ref,fnl)-2}));stack(it,pinfn);it.forEach(i=>i.el.style.top=Math.max(i.top,0)+'px');fnl.style.minHeight=Math.max(...it.map(i=>i.top+i.el.offsetHeight),0)+'px'}
 if(b.classList.contains('cm-on')&&b.classList.contains('stk')){const vis=cards.filter(c=>res||!c.el.classList.contains('resolved'));cards.forEach(c=>c.el.style.display=vis.includes(c)?'':'none');cml.style.minHeight='';cards.forEach(c=>c.el.style.top='')}
 else if(b.classList.contains('cm-on')){const vis=cards.filter(c=>res||!c.el.classList.contains('resolved'));cards.forEach(c=>c.el.style.display=vis.includes(c)?'':'none');
  const it=vis.map(c=>({el:c.el,y:topOf(c.mark||c.anchor,cml)-4}));stack(it,active&&active.el);it.forEach(i=>i.el.style.top=Math.max(i.top,0)+'px');
  cml.style.minHeight=Math.max(...it.map(i=>i.top+i.el.offsetHeight),0)+'px'}
 $('#ccount').textContent='('+cards.filter(c=>!c.el.classList.contains('resolved')).length+')'}
// open notes stay open while you click other notes or anywhere in the text; a click out in the margins collapses them all
document.addEventListener('click',e=>{if(!document.body.classList.contains('fn-on')||!notes.some(isOpen))return;const t=e.target;
 if(!(t===document.body||t===document.documentElement||t.id==='wrap'||t.id==='sheet'))return;
 pinfn=null;notes.forEach(n=>{n.el.classList.remove('open');n.el.classList.add('col');n.ref.classList.remove('on')});syncAll();layout()});
$('#xall').onclick=()=>{const all=notes.every(isOpen);pinfn=null;notes.forEach(n=>{n.el.classList.toggle('open',!all);n.el.classList.toggle('col',all);n.ref.classList.toggle('on',!all)});syncAll();layout()};
['tfn','tcm','tres','tstk'].forEach(id=>$('#'+id).addEventListener('change',()=>{document.body.classList.toggle('stk',$('#tstk').checked);document.body.classList.toggle('fn-on',$('#tfn').checked);document.body.classList.toggle('cm-on',$('#tcm').checked&&COMMENTS.length>0);layout()}));
addEventListener('resize',layout);addEventListener('load',layout);document.fonts&&document.fonts.ready.then(layout);setTimeout(layout,200);
document.addEventListener('click',e=>{if(!e.target.closest('.cc,mark.cm,#cbub')){window.closeBubble&&closeBubble();active=null;cards.forEach(x=>{x.el.classList.remove('on');x.mark&&x.mark.classList.remove('on')});layout()}});
// ---- Preview / Markdown
const MS=String.fromCharCode(0xe000,0xe001,0xe002,0xe003);
const BSTART={};(CFG.blocks||[]).forEach(b=>{if(CFG.edit&&b[2]!=='comment'&&b[2]!=='other'&&b[2]!=='blank'&&b[2]!=='')BSTART[b[0]]=b[1]});
function mdHtml(){const lines=SRC.split('\n');let inC=false,inFm=false,out=[];let ins=false,del=false;
 lines.forEach((ln,i)=>{let cls='';if(i===0&&ln==='---'){inFm=true}else if(inFm&&ln==='---'){cls='fm';inFm=false;}else if(inFm)cls='fm';
  const startsC=!inC&&/^\s*<!--/.test(ln);if(startsC&&ln.indexOf('-->')<0)inC=true;const isC=startsC||inC;if(inC&&ln.indexOf('-->')>=0&&!startsC)inC=false;
  let h=esc(ln).replace(//g,'\u0001').replace(//g,'\u0002').replace(//g,'\u0003').replace(//g,'\u0004');
  if(!isC&&!cls){h=h.replace(/^(#{1,6} .*)$/,'<span class=h>$1</span>').replace(/\[\^[^\]\s]+\]/g,m=>'<span class=fnr>'+m+'</span>').replace(/\[@[^\]]+\]/g,m=>'<span class=cit>'+m+'</span>')}
  let o='',pre=ins?'<span class=mi>':del?'<span class=md_>':'';o+=pre;
  for(const ch of h){if(ch==='\u0001'){o+=(ins?'</span>':del?'</span>':'')+'<span class=mi>';ins=true;del=false}else if(ch==='\u0002'){o+='</span>';ins=false;if(del)o+='<span class=md_>'}
   else if(ch==='\u0003'){o+=(ins?'</span>':del?'</span>':'')+'<span class=md_>';del=true;ins=false}else if(ch==='\u0004'){o+='</span>';del=false;if(ins)o+='<span class=mi>'}else o+=ch}
  if(ins||del)o+='</span>';
  out.push('<span class="l '+(isC?'cmt':cls)+'">'+(BSTART[i]!==undefined?'<button type=button class=mdpen data-n="'+BSTART[i]+'" title="Edit this block">✎</button>':'')+o+'</span>')});
 return out.join('')}
let mdDone=false;
// Markdown view: a pencil on each paragraph, heading or note opens the same editor; hover a [@citation] to edit its entry
document.addEventListener('click',e=>{const p=e.target.closest&&e.target.closest('.mdpen');if(p){e.preventDefault();editBlock(+p.dataset.n)}});
const RV2LOCK=CFG.mode==='read'&&!CFG.review&&!/[?&]view=md\b/.test(location.search);
(function(){if(!CFG.edit)return;const tip=document.createElement('div');tip.id='citetip';document.body.appendChild(tip);let hideT=null;
 const hide=()=>{hideT=setTimeout(()=>tip.style.display='none',350)};tip.onmouseenter=()=>clearTimeout(hideT);tip.onmouseleave=hide;
 const CITE='#mdview .cit,#text a[href^="#ref-"]';
 document.addEventListener('mouseover',e=>{const c=e.target.closest&&e.target.closest(CITE);if(!c||c.closest('.csl-entry'))return;clearTimeout(hideT);
  const keys=c.matches('a')?[decodeURIComponent(c.getAttribute('href').slice(5))]:[...new Set([...c.textContent.matchAll(/@([A-Za-z0-9_][\w:.#$%&\-+?<>~\/]*)/g)].map(m=>m[1].replace(/[.:;,]+$/,'')))];
  tip.innerHTML=keys.map(k=>'<button type=button data-k="'+esc(k)+'">✎ Edit entry <b>'+esc(k)+'</b></button>').join('');
  const r=c.getBoundingClientRect();tip.style.display='block';tip.style.left=Math.max(8,Math.min(r.left,innerWidth-300))+'px';tip.style.top=(r.bottom+2+scrollY)+'px';
  $$('button',tip).forEach(b=>b.onclick=()=>{tip.style.display='none';editEntry(b.dataset.k)})});
 document.addEventListener('mouseout',e=>{if(e.target.closest&&e.target.closest(CITE))hide()})})();
$$('#viewseg button').forEach(b=>b.onclick=()=>{const md=b.dataset.v==='md';document.body.classList.toggle('md',md);$$('#viewseg button').forEach(x=>x.classList.toggle('on',x===b));
 if(md&&!mdDone){$('#mdview').innerHTML=mdHtml();mdDone=true}if(!md)setTimeout(layout,50);$('#chgnav').style.display=(CHG&&!md)?'flex':'none'});
if(/[?&]view=md\b/.test(location.search)){const b=document.querySelector('#viewseg button[data-v=md]');b&&b.click()}
// in the workspace, Review mode: the window above names the chapter and Write mode is the Markdown editor, so the bar keeps only the view switches
if(CFG.mode==='read'&&CFG.edit&&document.documentElement.classList.contains('emb')&&!/[?&]view=md\b/.test(location.search)){$$('.bar>b,.bar>b+span,#viewseg').forEach(x=>x.style.display='none')}
// ---- bibliography: edit an entry in a popup (only when the app serves the page)
BibEd.config({v:CFG.v||'',token:CFG.token||''});
if(CFG.edit&&CFG.chapter&&window.Nocite){Nocite.config({v:CFG.v||'',token:CFG.token||''});const lw=document.getElementById('lw');lw.style.display='';lw.onclick=()=>Nocite.open(CFG.chapter)}
function editEntry(key,done){BibEd.modal({key:key,onSaved:()=>{if(done)setTimeout(done,450);else setTimeout(()=>location.reload(),600)}})}
$('#modal').addEventListener('click',e=>{if(e.target.id==='modal')$('#modal').classList.remove('on')});
if(CFG.edit)$$('.csl-entry[id^="ref-"]',text).forEach(en=>{const b=document.createElement('button');b.type='button';b.className='be';b.textContent='✎ Edit entry';b.onclick=e=>{e.preventDefault();e.stopPropagation();editEntry(en.id.slice(4))};en.appendChild(b)});
// ---- editing a paragraph, heading or footnote in place (only when the app serves the page)
async function editBlock(n,key){
 const box=$('#mbox'),close=()=>$('#modal').classList.remove('on');$('#modal').classList.add('on');if(window.veWin)veWin(box,'block',{axis:'x'});box.innerHTML='<p>Loading…</p>';
 const r=await fetch('/read/block?chapter='+encodeURIComponent(CFG.chapter)+'&n='+n+(key?'&key='+encodeURIComponent(key):'')+'&v='+encodeURIComponent(CFG.v||''));const j=await r.json();
 if(!j.ok){box.innerHTML='<p class=err>'+esc(j.error)+'</p><div class=foot><button class="pbtn alt" id=mx>Close</button></div>';$('#mx').onclick=close;return}
 // the marks that belong to the file but not to the text: "## " and "{.unnumbered}" of a heading, "[^key]: " of a note
 let pre='',suf='',inner=j.body;
 if(j.kind==='heading'){const m=/^(#{1,6}\s+)([\s\S]*?)(\s*\{[^}]*\})?$/.exec(j.body);if(m){pre=m[1];inner=m[2];suf=m[3]||''}}
 else if(j.kind==='footnote'){const m=/^(\[\^[^\]]+\]:[ \t]*)([\s\S]*)$/.exec(j.body);if(m){pre=m[1];inner=m[2]}}
 const search=async q=>{const x=await fetch('/read/cite-search?q='+encodeURIComponent(q)+'&v='+encodeURIComponent(CFG.v||''));return ((await x.json()).hits||[]).map(h=>Object.assign(h,h.lib?{adopt:async()=>{const j=await post('/bib/adopt',{key:h.key,lib:h.libpath});return j.ok}}:{}))};
 box.innerHTML='<h2>Edit this '+j.kind+'</h2><p class=sub>'+(pre.trim().startsWith('#')?'Heading: only its words are editable here.':'')+'Type as on the page. Select words to make them <b>bold</b>, <i>italic</i> or highlighted; use “+ Footnote” and “+ Citation” to add notes and references. Saved straight into the chapter file; you can undo it afterwards.</p>'+
  '<div id=hed></div><div id=pvo></div>'+
  '<div class=foot><span id=msg></span><span class=sp></span><button type=button class="pbtn alt" id=pv style="display:none">Preview</button><button type=button class="pbtn alt" id=mx>Cancel</button><button type=button class=pbtn id=sv>Save</button></div>';
 const ed=RichEd.mount($('#hed'),{md:inner,labels:j.labels||{},notes:j.notes||{},keys:j.keys||[],search:search,allowNote:j.kind!=='footnote'&&j.kind!=='note',
  editEntry:(k,done)=>editEntry(k,done),newEntry:(q,done)=>{BibEd.modal({new:true,q:q||'',onSaved:r=>{done(r.key)}})}});
 ed.focus();
 $('#pv').style.display='';
 $('#mx').onclick=close;
 $('#pv').onclick=async()=>{$('#pvo').innerHTML='<div class=pvcard><div class=pvb style="color:#999">Preparing the preview…</div></div>';const ns0=ed.notesState(),defs={};Object.keys(j.notes||{}).forEach(k=>defs[k]=j.notes[k].md);Object.assign(defs,ns0.edited||{});(ns0.added||[]).forEach(a=>defs[a.key]=a.md);const j2=await post('/read/block-preview',{body:ed.getMd(),kind:j.kind,defs:JSON.stringify(defs)});$('#pvo').innerHTML=j2.html?'<div class=pvcard><div class=pvh>Preview <span>'+(j2.ctx==='note'?'as this footnote will read (citations without parentheses)':'as it will read on the page')+'</span><span class=sp></span><a id=pvx>Hide</a></div><div class=pvb>'+j2.html+((j2.notes&&j2.notes.length)?'<div class=pvn><b>Footnotes</b>'+j2.notes.map((h,i)=>'<div><sup>'+(i+1)+'</sup> '+h+'</div>').join('')+'</div>':'')+'</div></div>':'<p class=err>'+esc(j2.error||'no preview')+'</p>';const x=$('#pvx');if(x)x.onclick=()=>{$('#pvo').innerHTML=''}};
 $('#sv').onclick=async()=>{const ns=ed.notesState(),nsig={};Object.keys(j.notes||{}).forEach(k=>nsig[k]=j.notes[k].sig);
  $('#sv').disabled=true;
  const j2=await post('/read/block-save',{chapter:CFG.chapter,n:n,key:key||'',sig:j.sig,body:pre+ed.getMd()+suf,notes:JSON.stringify(ns),nsig:JSON.stringify(nsig)});
  if(!j2.ok){$('#sv').disabled=false;$('#msg').innerHTML='<span class=err>'+esc(j2.error||'not saved')+'</span>';return}
  const bits=[];if(j2.moved&&j2.moved.length)bits.push(j2.moved.length+' comment anchor'+(j2.moved.length>1?'s':'')+' moved with your edit');if(j2.notes_added&&j2.notes_added.length)bits.push(j2.notes_added.length+' footnote'+(j2.notes_added.length>1?'s':'')+' added');
  try{sessionStorage.setItem('rvscroll',String(scrollY));sessionStorage.setItem('rvmsg',JSON.stringify({m:'Saved'+(bits.length?'. '+bits.join('; '):''),u:j2.undo}))}catch(e){}$('#msg').textContent='Saved…';location.reload()}}
if(CFG.edit&&!CHG&&!RV2LOCK)$$('span.bm',text).forEach(sp=>{if(sp.closest('.footnotes'))return;const blk=sp.closest('p,h1,h2,h3,h4,h5,h6,li');if(!blk)return;
 blk.classList.add('ed');const b=document.createElement('button');b.type='button';b.className='pen';b.title='Edit this paragraph';b.textContent='✎';
 b.onclick=e=>{e.preventDefault();e.stopPropagation();editBlock(sp.dataset.b)};blk.insertBefore(b,blk.firstChild)});
// ---- changes: summary and walking through the changes
if(CHG){const S=CFG.summary||{},ch=[];
 $$('#text .ins,#text .del',text).forEach(el=>{if(el.closest('.csl-entry'))return;const p=el.parentElement;if(p&&p.closest('.ins,.del')&&p!==el&&p.closest('.ins,.del')!==el)return;
  const pr=el.previousElementSibling;if(el.classList.contains('ins')&&pr&&pr.classList.contains('del'))return;
  // one change can be in several places (a list's entries): counted once, as it has one card
  // and one that has no card (a comment in the file, which is not printed) not at all
  const u=el.dataset.u,k=((CFG.units||{})[u]||{}).cls;if(u&&(k==='comment'||k==='flag'||ch.some(x=>x.dataset.u===u)))return;ch.push(el)});
 const bl=$$('#text .csl-entry[data-bib],#text .bibgone');
 const chips=[];chips.push('<span class=y>'+ch.length+' change'+(ch.length===1?'':'s')+' in the text</span>');
 if(S.comments_new)chips.push('<span class=g>'+S.comments_new+' new comment thread(s)</span>');if(S.comments_removed)chips.push('<span class=r>'+S.comments_removed+' comment thread(s) removed</span>');
 if(S.bib&&(S.bib.new||S.bib.changed||S.bib.removed))chips.push('<span class=g>reference list: '+S.bib.new+' new</span><span class=y>'+S.bib.changed+' changed</span><span class=r>'+S.bib.removed+' no longer cited</span>');
 $('#sum').innerHTML='<div class=sumchips>'+chips.join('')+'</div>';
 let cur=-1;const upd=()=>$('#cct').textContent=(cur<0?'–':cur+1)+' / '+ch.length;upd();$('#chgnav').style.display='flex';
 const go=k=>{if(!ch.length)return;cur=(k+ch.length)%ch.length;const el=ch[cur];el.scrollIntoView({block:'center',behavior:'smooth'});el.classList.remove('flashp');void el.offsetWidth;el.classList.add('flashp');setTimeout(()=>el.classList.remove('flashp'),2200);upd()};
 $('#cnext').onclick=()=>go(cur+1);$('#cprev').onclick=()=>go(cur-1);
 document.addEventListener('keydown',e=>{if(e.target.closest('input,textarea,select'))return;if(e.key==='j')go(cur+1);if(e.key==='k')go(cur-1)})}
// ---- highlight a passage from the Read view (saved into the file and committed), and deep links from the Comments page
function rvToast(m,ms,uid){const t=$('#rvtoast')||document.body.appendChild(Object.assign(document.createElement('div'),{id:'rvtoast'}));t.textContent=m;t.style.display='block';
 if(uid){const b=document.createElement('button');b.type='button';b.textContent='Undo';b.style.cssText='margin-left:12px;background:#fff;color:#1F2328;border:0;border-radius:6px;padding:2px 10px;font:600 13px system-ui;cursor:pointer';
  b.onclick=async()=>{const j=await post('/undo/act',{id:uid});if(j.ok){try{sessionStorage.setItem('rvscroll',String(scrollY));sessionStorage.setItem('rvmsg',JSON.stringify({m:'Undone'}))}catch(e){}location.reload()}else rvToast(j.error||'Could not undo',6000)};t.appendChild(b)}
 clearTimeout(rvToast.h);rvToast.h=setTimeout(()=>t.style.display='none',uid?12000:(ms||4000))}
if(CFG.edit&&!CHG){
 const hb=document.createElement('button');hb.id='hlbtn';hb.type='button';hb.textContent='Highlight';document.body.appendChild(hb);let cur=null;
 const blockOf=n=>{const el=n&&(n.nodeType===1?n:n.parentElement);const b=el&&el.closest('p,h1,h2,h3,h4,h5,h6,li');const m=b&&b.querySelector('span.bm');return m?m.dataset.b:null};
 function check(){const s=getSelection();hb.style.display='none';cur=null;if(!s||s.isCollapsed||!s.rangeCount)return;const r=s.getRangeAt(0);
  const host=n=>{const el=n.nodeType===1?n:n.parentElement;return el&&el.closest('#text,.mn')};
  if(!host(r.startContainer)||!host(r.endContainer))return;const a=blockOf(r.startContainer),b=blockOf(r.endContainer);if(a===null||a!==b)return;
  const d=document.createElement('div');d.appendChild(r.cloneContents());$$('a.footnote-ref,.pen,.uc,span.bm,.go',d).forEach(x=>x.remove());const t=d.textContent.replace(/\s+/g,' ').trim();if(t.length<3)return;
  let occ=1;try{const bl=(r.startContainer.nodeType===1?r.startContainer:r.startContainer.parentElement).closest('p,h1,h2,h3,h4,h5,h6,li');const q=document.createRange();q.setStart(bl,0);q.setEnd(r.startContainer,r.startOffset);
   const d2=document.createElement('div');d2.appendChild(q.cloneContents());$$('a.footnote-ref,.pen,.uc,span.bm,.go',d2).forEach(x=>x.remove());const nz=x=>x.replace(/[‘’‛]/g,"'").replace(/[“”]/g,'"').replace(/\s/g,' ').toLowerCase();
   const pre=nz(d2.textContent),w=nz(t),all=pre+w;let k=-1;occ=0;while((k=all.indexOf(w,k+1))>=0&&k<=pre.length)occ++;occ=Math.max(1,occ)}catch(e){occ=1}
  cur={n:a,text:t,occ:occ};const rc=r.getBoundingClientRect();hb.style.left=Math.max(8,Math.min(innerWidth-110,rc.right-40))+'px';hb.style.top=Math.max(50,rc.top-38)+'px';hb.style.display='block'}
 document.addEventListener('mouseup',()=>setTimeout(check,10));document.addEventListener('keyup',e=>{if(e.key==='Shift')setTimeout(check,10)});
 hb.onmousedown=e=>e.preventDefault();
 const cb=document.createElement('button');cb.id='cmbtn';cb.type='button';cb.textContent='Comment';cb.title='Comment on the selected words';document.body.appendChild(cb);cb.onmousedown=e=>e.preventDefault();
 const pop=document.createElement('div');pop.id='rcpop';pop.setAttribute('role','dialog');pop.setAttribute('aria-label','New comment');
 pop.innerHTML='<p class=q></p><textarea placeholder="Your comment"></textarea><div class=m></div><div class=row><label'+(CFG.solo?' style=display:none':'')+'><input type=checkbox> For the author</label><span class=sp></span><button type=button class=alt>Cancel</button><button type=button>Comment</button></div>';document.body.appendChild(pop);
 const ta=pop.querySelector('textarea'),msg=pop.querySelector('.m'),[cx,cs]=pop.querySelectorAll('.row button');let ccur=null;
 const place=()=>{cb.style.display=hb.style.display;if(hb.style.display==='block'){cb.style.left=(parseFloat(hb.style.left)+hb.offsetWidth+6)+'px';cb.style.top=hb.style.top}};
 const chk0=check;check=function(){chk0();place()};
 cb.onclick=()=>{if(!cur)return;ccur=cur;hb.style.display=cb.style.display='none';pop.querySelector('.q').textContent='“'+ccur.text+'”';msg.textContent='';ta.value='';
  pop.style.left=Math.max(8,Math.min(innerWidth-310,parseFloat(cb.style.left)-120))+'px';pop.style.top=Math.max(50,Math.min(innerHeight-200,parseFloat(cb.style.top)))+'px';pop.style.display='block';ta.focus()};
 cx.onclick=()=>{pop.style.display='none'};
 ta.onkeydown=e=>{e.stopPropagation();if(e.key==='Escape')cx.click();if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();cs.click()}};
 cs.onclick=async()=>{const t=ta.value.trim();if(!t){msg.textContent='Write something first';return}cs.disabled=true;
  const j=await post('/read/comment-new',{chapter:CFG.chapter,n:ccur.n,phrase:ccur.text,occ:ccur.occ||1,text:t,author:pop.querySelector('input').checked?'1':''});cs.disabled=false;
  if(!j.ok){msg.textContent=j.error||'Not saved';return}try{sessionStorage.setItem('rvscroll',String(scrollY));sessionStorage.setItem('rvmsg',JSON.stringify({m:'Comment added',u:j.undo}))}catch(e){}location.reload()};
 document.addEventListener('mousedown',e=>{if(pop.style.display==='block'&&!e.target.closest('#rcpop'))pop.style.display='none'});
 hb.onclick=async()=>{if(!cur)return;const c=cur;hb.style.display='none';const j=await post('/read/highlight',{chapter:CFG.chapter,n:c.n,text:c.text,commit:'1'});
  if(!j.ok){rvToast(j.error,6000);return}try{sessionStorage.setItem('rvscroll',String(scrollY));sessionStorage.setItem('rvmsg',JSON.stringify({m:j.commit?'Highlighted and committed ('+j.commit+')':'Highlighted'+(j.commit_note?' (not committed: '+j.commit_note+')':''),u:j.undo}))}catch(e){}location.reload()}}
try{const m=sessionStorage.getItem('rvmsg');if(m){sessionStorage.removeItem('rvmsg');let o;try{o=JSON.parse(m)}catch(e){o={m:m}}rvToast(o.m,5000,o.u)}}catch(e){}
(function(){const q=new URLSearchParams(location.search);
 if(q.get('b')){const b=q.get('b'),hl=q.get('hl');const all=$$('span.bm[data-b="'+b+'"]');
  const fm=all.find(x=>x.closest('.footnotes')),tm=all.find(x=>!x.closest('.footnotes')&&!x.closest('.mn'));
  const findIn=el=>{const w=q.get('find');if(!w)return;const tw=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);let n;while((n=tw.nextNode())){const i=n.data.indexOf(w);if(i>=0){const r=document.createRange();r.setStart(n,i);r.setEnd(n,i+w.length);const m=document.createElement('mark');m.className='hitflash';try{r.surroundContents(m)}catch(e){return}setTimeout(()=>m.classList.remove('hitflash'),5000);return}}};
  const hitFlash=el=>{if(!el)return;if(hl===null)findIn(el);const ms=$$('mark',el);const t=hl!==null?(ms[+hl]||ms[0]):null;if(t){t.classList.add('hitflash');setTimeout(()=>t.classList.remove('hitflash'),5000)}};
  const edit=()=>{if(q.get('edit')&&CFG.edit&&!RV2LOCK)editBlock(b)};
  if(fm){const li=fm.closest('li[id]');const ref=li&&$('a.footnote-ref[href="#'+li.id+'"]',text);const n=ref&&notes.find(x=>x.ref===ref);
   if(n&&document.body.classList.contains('fn-on')){setTimeout(()=>{showInText(ref);setOpen(n,true,true);flashNote(n);markerFlash(ref);setTimeout(()=>{seeNote(n);hitFlash(n.el)},700);edit()},300)}
   else if(li){setTimeout(()=>{li.scrollIntoView({block:'center'});li.classList.add('blkflash');setTimeout(()=>li.classList.remove('blkflash'),2800);hitFlash(li);edit()},300)}}
  else if(tm){const blk=tm.closest('p,h1,h2,h3,h4,h5,h6,li');
   if(blk){setTimeout(()=>{blk.scrollIntoView({block:'center'});blk.classList.add('blkflash');setTimeout(()=>blk.classList.remove('blkflash'),2800);hitFlash(blk);edit()},300)}}}
 if(q.get('c'))setTimeout(()=>cmGo(q.get('c')),400);else if(q.get('cm'))setTimeout(()=>cmGo(),400)})();

// ---- an earlier version: say so, and offer Compare, Export and Restore
if(CFG.rev){const vb=document.createElement('div');vb.id='verbar';const q='?v='+encodeURIComponent(CFG.v);const ch=encodeURIComponent(CFG.chapter),vid=encodeURIComponent(CFG.rev);
 vb.innerHTML='<span>Earlier version: <b></b> · read-only</span><span class=sp></span><span class=st></span>'
  +'<a href="/versions/'+ch+q+'&from='+vid+'&to=now">Compare with now</a>'
  +'<button type=button data-f=md>Markdown</button><button type=button data-f=docx>Word</button><button type=button data-f=pdf>PDF</button>'
  +'<a href="/versions/'+ch+q+'">All versions</a>';
 $('b',vb).textContent=CFG.revlabel||CFG.rev;const st=$('.st',vb);
 const post=(u,o)=>fetch(u+q,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:CFG.token},o))}).then(r=>r.json());
 const openIt=p=>post('/reveal',{p,open:'1'});
 vb.querySelectorAll('button[data-f]').forEach(b=>b.onclick=async()=>{const f=b.dataset.f;st.textContent='Exporting…';
  const r=await post('/versions/export',{chapter:CFG.chapter,vid:CFG.rev,fmt:f});if(!r.ok){st.textContent=r.error||'Could not export';return}
  if(!r.job){st.textContent='Saved as '+r.path;openIt(r.path);return}
  for(let i=0;i<600;i++){await new Promise(z=>setTimeout(z,1000));const j=await fetch('/api/job/'+r.job+q).then(x=>x.json());
   if(j.status==='running'){st.textContent='Building… '+j.secs+' s';continue}
   if(j.status==='done'){st.textContent='Saved as '+r.path;openIt(r.path)}else{st.textContent='The file could not be made. ';const a=document.createElement('a');a.href='/job/'+r.job+q;a.textContent='See what happened';st.append(a)}return}});
 $('#wrap').prepend(vb)}
// ---- Review mode (rv2): View options (kept in this browser's storage, set from the window's View button or menu), focus, pop-up comments
function rwSwitch(to){try{if(window.parent!==window&&window.parent.openChapter){window.parent.openChapter(CFG.chapter,to);return}}catch(e){}location.href=(to==='write'?'/write/':'/read/')+encodeURIComponent(CFG.chapter)+(CFG.v?'?v='+encodeURIComponent(CFG.v):'')}
const RV2=(CFG.mode==='read'||CFG.mode==='changes')&&!CFG.review;
if(RV2){$('#unlock').onclick=()=>rwSwitch('write');
 document.querySelectorAll('.tracked-ins,.tracked-del').forEach(x=>{x.title=(x.classList.contains('tracked-ins')?'Suggested addition':'Suggested deletion')+(x.dataset.author?' by '+x.dataset.author:'')+(x.dataset.date?', '+x.dataset.date:'')+(x.dataset.note?'\n'+x.dataset.note:'')+' (Edit text to accept or reject it)'});
 document.querySelectorAll('.critic-cmt').forEach(x=>{x.title='Comment: '+(x.dataset.note||'');x.onclick=e=>{e.stopPropagation();const o=x.classList.contains('open');document.querySelectorAll('.critic-cmt.open').forEach(y=>y.classList.remove('open'));if(!o)x.classList.add('open')}});
 document.addEventListener('click',()=>document.querySelectorAll('.critic-cmt.open').forEach(y=>y.classList.remove('open')));
 // the Markdown view, locked like the text: the editor page shows it read-only until Edit text
 $('#tomd').onclick=()=>{if(RV2&&!CHG)keepPos();const u='/write/'+encodeURIComponent(CFG.chapter)+'?view=md&ro=1';try{if(window.parent!==window&&window.parent.__go){window.parent.__go(u);return}}catch(e){}location.href=u+(CFG.v?'&v='+encodeURIComponent(CFG.v):'')};
 document.addEventListener('keydown',e=>{if(e.metaKey&&e.altKey&&e.code==='KeyE'&&!(()=>{try{return parent!==window&&parent.__desktop}catch(x){return false}})()){e.preventDefault();rwSwitch('write')}})}
// ---- Changes in the Text layout: the slim bar (compare with…, walk through the changes) and Restore original
if(CHG&&!CFG.review){document.body.classList.add('chg');const rb=$('#rebar');
 const cb=$('#cmpbar');const cmp=document.createElement('span');cmp.className='cmp';
 if(cb){[...cb.childNodes].forEach(n=>{if(n.nodeType===1&&(n.tagName==='SELECT'||n.tagName==='SPAN'))cmp.append(n)})}
 const nav=$('#chgnav');$('#cnext').textContent='↓';$('#cnext').title='Next change (j)';$('#cprev').title='Previous change (k)';const sp=document.createElement('span');sp.className='sp';const h0=$('.hint',rb);if(h0)h0.remove();rb.append(cmp,nav,sp);
 if(CFG.restore){const h=document.createElement('span');h.className='hint';h.textContent='Click a change to restore the original';rb.append(h)}
 const cw=$('#cmpword');if(cw)rb.append(cw)}
if(CHG&&CFG.restore){const pop=document.createElement('div');pop.id='rsp';pop.setAttribute('role','menu');document.body.appendChild(pop);
 const close=()=>pop.classList.remove('on');document.addEventListener('click',e=>{if(!e.target.closest('#rsp'))close()});document.addEventListener('keydown',e=>{if(e.key==='Escape')close()});
 const blockOf=el=>el.closest('div.ins,div.del')||el.closest('p,li,blockquote,h1,h2,h3,h4,h5,h6,.mn')||el;
 const idsIn=b=>{const s=[];(b.matches&&b.matches('[data-u]')?[b]:[]).concat($$('[data-u]',b)).forEach(x=>{if(!s.includes(x.dataset.u))s.push(x.dataset.u)});return s};
 async function restore(ids){close();const j=await post('/changes/restore',{chapter:CFG.chapter,since:CFG.restore.since,sig:CFG.restore.sig,ids:JSON.stringify(ids)});
  if(!j.ok){rvToast(j.error||'Not restored',6000);if(j.stale)setTimeout(()=>location.reload(),1500);return}
  try{sessionStorage.setItem('rvscroll',String(scrollY));sessionStorage.setItem('rvmsg',JSON.stringify({m:j.unchanged?'Nothing to restore':'Restored the original wording',u:j.undo}))}catch(e){}location.reload()}
 // a card for each change, in the margin column: who wrote it and when (Git), the version's message, Show in text, Undo
 (()=>{const by={},order=[];$$('#text [data-u]').forEach(x=>{const u=x.dataset.u;if(!by[u]){by[u]=[];order.push(u)}by[u].push(x)});
  const U=CFG.units||{},B=CFG.blame||{};const q=t=>{t=(t||'').replace(/\s+/g,' ').trim();return '“'+esc(t.length>110?t.slice(0,108)+'…':t)+'”'};
  order.forEach(id=>{const u=U[id]||{},w=B[id]||{},els=by[id];if(u.cls==='comment'||u.cls==='flag')return;const d=document.createElement('div');d.className='cc chc';
   const ins=els.filter(x=>x.classList.contains('ins')).map(x=>x.textContent).join(' '),del=els.filter(x=>x.classList.contains('del')).map(x=>x.textContent).join(' ');
   const what=ins&&del?'Changed <del>'+q(del)+'</del> to <ins>'+q(ins)+'</ins>':ins?'Added <ins>'+q(ins)+'</ins>':'Deleted <del>'+q(del)+'</del>';
   d.innerHTML='<div class=who><b>'+esc(w.who||(ins?'Changed':'Deleted'))+'</b><i>'+esc(w.when||'')+'</i></div>'+(w.sha?'<div class=meta2><code>'+esc(w.sha)+'</code> '+esc(w.msg||'')+'</div>':'')+
    '<div class=what>'+what+'</div><div class=r><a class=sh>Show in text</a><a class=un>↶ Undo</a></div>';
   cml.appendChild(d);const g={el:d,els,id};CHGS.push(g);
   const tip=(w.who?w.who:'')+(w.when?', '+w.when:'')+(w.sha?' · '+w.sha+(w.msg?' '+w.msg:''):'');if(tip)els.forEach(x=>x.title=tip);
   const sel=()=>{chact=g;CHGS.forEach(x=>{x.el.classList.toggle('on',x===g);x.els.forEach(y=>y.classList.toggle('on',x===g))});layout()};g.sel=sel;
   d.addEventListener('click',e=>{e.stopPropagation();hold(d,sel)});
   $('.sh',d).onclick=e=>{e.stopPropagation();sel();els[0].scrollIntoView({block:'center',behavior:'smooth'})};
   $('.un',d).onclick=e=>{e.stopPropagation();restore([id])}})})();
 document.addEventListener('click',e=>{const el=e.target.closest('#text [data-u],#fnlayer [data-u]');if(!el||e.target.closest('a[href],button'))return;e.preventDefault();e.stopPropagation();
  {const g=CHGS.find(x=>x.id===el.dataset.u);if(g&&(document.body.classList.contains('cm-on')||document.body.classList.contains('rsp'))){g.sel();return}}
  const id=el.dataset.u,b=blockOf(el),all=idsIn(b),olds=$$('[data-u="'+id+'"]').filter(x=>x.classList.contains('del'));
  pop.innerHTML='';const was=document.createElement('div');was.className='was';
  const isDiv=el.tagName==='DIV',ins=el.classList.contains('ins');
  was.innerHTML=isDiv?(ins?'A paragraph that was added':'A paragraph that was taken out'):(olds.length?'Was: <del></del>':'Words that were added');if(olds.length&&!isDiv)$('del',was).textContent=olds.map(x=>x.textContent).join(' … ').slice(0,160);pop.append(was);
  const add=(t,ids)=>{const x=document.createElement('button');x.type='button';x.setAttribute('role','menuitem');x.textContent=t;x.onclick=ev=>{ev.stopPropagation();restore(ids)};pop.append(x)};
  add(isDiv?(ins?'Remove the added paragraph':'Bring the paragraph back'):(olds.length?'↶ Restore the original wording':'↶ Remove the added words'),[id]);
  if(!isDiv&&all.length>1)add('↶ Restore the whole paragraph ('+all.length+' changes)',all);
  const r=el.getBoundingClientRect();pop.style.left=Math.max(8,Math.min(r.left+scrollX,scrollX+innerWidth-260))+'px';pop.style.top=(r.bottom+scrollY+6)+'px';pop.classList.add('on')},true)}

let VW={fn:'margin',cm:'margin',res:'0',size:'m',width:'m',cmpin:'0',place:'side'};var CMM=true;
// comments "at the top": every thread in a list above the text, each one a click away from its place
// comments pinned at the top of the margin: the threads in a panel that stays in view as the text scrolls
function topbox(on){let t=$('#cmtop');
 if(on){if(!t){t=document.createElement('section');t.id='cmtop';t.className='pin';t.innerHTML='<h3>Comments <span></span></h3><button type=button class=bx aria-label="Close: comments back beside their words" title="Close: comments back beside their words">×</button><div class=cl></div>';document.body.appendChild(t);
  $('.bx',t).onclick=()=>{VW.cmpin='0';try{localStorage.setItem('ve-review',JSON.stringify(VW))}catch(x){}applyView()};addEventListener('scroll',()=>{if($('#cmtop'))wire()},{passive:true})}
  const l=$('.cl',t);cards.forEach(c=>{if(c.el.parentNode===cml){c.el.style.top='';c.el.style.display='';l.append(c.el)}});$('h3 span',t).textContent='('+cards.length+')'}
 else if(t){cards.forEach(c=>{if(c.el.parentNode===$('.cl',t))cml.appendChild(c.el)});t.remove()}}
if(RV2){document.body.classList.add('rv2');
 try{Object.assign(VW,JSON.parse(localStorage.getItem('ve-review')||'{}'))}catch(e){}if(VW.cm==='top'){VW.cm='margin';VW.cmpin='1'}
 
 const bub=document.createElement('div');bub.id='cbub';bub.setAttribute('role','dialog');bub.setAttribute('aria-label','Comment thread');bub.innerHTML='<button type=button class=bx aria-label=Close>×</button>';document.body.appendChild(bub);
 let bubCard=null;
 window.closeBubble=function(){if(!bubCard)return;const c=bubCard;bubCard=null;bub.classList.remove('on');c.el.classList.remove('on');c.mark&&c.mark.classList.remove('on');cml.appendChild(c.el);layout()};
 window.openBubble=function(card){if(bubCard===card){closeBubble();return}closeBubble();bubCard=card;cards.forEach(x=>{x.el.classList.remove('on');x.mark&&x.mark.classList.remove('on')});
  card.el.classList.add('on');card.mark&&card.mark.classList.add('on');bub.appendChild(card.el);bub.classList.add('on');
  const a=(card.mark||card.anchor).getBoundingClientRect(),w=Math.min(340,innerWidth-24);let x=Math.max(12,Math.min(a.left+scrollX,scrollX+innerWidth-w-12));
  bub.style.left=x+'px';bub.style.top=(a.bottom+scrollY+9)+'px';bub.style.setProperty('--ax',Math.max(12,Math.min(w-24,a.left+scrollX-x+8))+'px')};
 $('.bx',bub).onclick=e=>{e.stopPropagation();closeBubble()};bub.addEventListener('click',e=>e.stopPropagation());
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&bubCard){e.preventDefault();closeBubble()}});
 cards.forEach(card=>{card.mark&&card.mark.addEventListener('click',e=>{if(document.body.classList.contains('cm-pop')){e.stopPropagation();openBubble(card)}})});
 try{if(sessionStorage.getItem('ve-cxall')==='open')document.body.classList.add('cxopen')}catch(e){}
 window.applyView=function(){const b=document.body,o=VW;try{const sb=document.getElementById('sbp');if(sb){if(!sb.firstChild)sb.innerHTML=RichEd.icon('comment');sb.setAttribute('aria-pressed',o.place!=='hidden')}}catch(e){}const fs={s:16.5,m:18.5,l:20.5}[o.size]||18.5,col={n:32,m:36,w:41}[o.width]||36;
  b.style.setProperty('--fs',fs+'px');b.style.setProperty('--col',col+'em');
  // too narrow for a margin beside the text: notes go to the end and comments pop up
  const narrow=innerWidth<Math.min(col,24)*fs+(parseInt(getComputedStyle(document.documentElement).getPropertyValue('--rpw'))||300)+44+64;window.NARROW=narrow;// one place for notes and comments (Dec 17): the side panel, shown or hidden; the notes' text always at the foot
  const fn='end',cm='hidden';
  // the side panel, as in Edit (not when the window is too narrow for it)
  const side=o.place!=='hidden'&&innerWidth>=760;b.classList.toggle('rsp',side);   /* Changes too: the change cards join the panel, the notes stay at the end with their changes */
  if(side){['fn-on','fn-hidden','cm-on','cm-pin','cm-pop','cm-hid','margin'].forEach(c=>b.classList.remove(c));topbox(false);closeBubble();rsideDraw();layout();return}
  rsideDraw();
  b.classList.toggle('fn-on',fn==='margin'&&notes.length>0);b.classList.toggle('fn-hidden',fn==='hidden');
  const pin=cm==='margin'&&o.cmpin==='1'&&COMMENTS.length>0;CMM=cm==='margin'&&!pin;     // suggestions and changes keep the margin column wherever the comments are
  b.classList.toggle('cm-on',false);   // no margin column: they are in the side panel, or hidden
  b.classList.toggle('cm-pin',pin);b.classList.toggle('cm-pop',cm==='popup'&&COMMENTS.length>0);
  b.classList.toggle('cm-hid',cm==='hidden');topbox(pin);
  b.classList.toggle('margin',b.classList.contains('fn-on')||b.classList.contains('cm-on'));
  $('#tres').checked=o.res==='1';if(cm!=='popup')closeBubble();layout()};
 addEventListener('message',e=>{if(e.origin!==location.origin||!e.data)return;const d=e.data;
  if(d.view){VW=Object.assign(VW,d.view);applyView()}
  if('focus' in d)document.body.classList.toggle('focus',!!d.focus);
  if(d.cxall){document.body.classList.toggle('cxopen',d.cxall==='open');try{sessionStorage.setItem('ve-cxall',d.cxall)}catch(e){}layout()}
  if(d.xall){const all=notes.every(isOpen);if(d.xall===1||(d.xall==='open'&&!all)||(d.xall==='close'&&notes.some(isOpen))){if(d.xall==='close'&&!all){notes.forEach(n=>{n.el.classList.remove('open');n.el.classList.add('col');n.ref.classList.remove('on')});pinfn=null;syncAll();layout()}else $('#xall').click()}}
  });
 addEventListener('resize',()=>applyView());
 applyView()}
if(window.XPeek&&!CHG)XPeek.init({root:()=>text,url:u=>u+(CFG.v?(u.includes('?')?'&':'?')+'v='+encodeURIComponent(CFG.v):''),chapter:CFG.chapter,bar:()=>$('#rebar'),toast:t=>ask(t,'OK'),onSbs:()=>{if(window.applyView)applyView()}});
layout();
try{const y=sessionStorage.getItem('rvscroll');if(y){sessionStorage.removeItem('rvscroll');setTimeout(()=>scrollTo(0,+y),60)}
 else if(RV2&&!CHG&&window.MDEd){const p=JSON.parse(sessionStorage.getItem('ve-pos')||'null');if(p&&p.ch===CFG.chapter&&p.from!=='read'&&Date.now()-p.t<20000){sessionStorage.removeItem('ve-pos');setTimeout(()=>MDEd.pageGoKey($('#text'),p.key,p.top),120);setTimeout(()=>MDEd.pageGoKey($('#text'),p.key,p.top),700)}}}catch(e){}
// leaving for Edit: remember the paragraph at the top, so Edit opens at the same place
function keepPos(){try{if(!window.MDEd)return;const bh=($('#rebar').getBoundingClientRect().bottom||40)+8;const h=MDEd.pageTopKey($('#text'),bh);if(h)sessionStorage.setItem('ve-pos',JSON.stringify(Object.assign(h,{ch:CFG.chapter,from:'read',t:Date.now()})))}catch(e){}}
if(RV2&&!CHG)addEventListener('pagehide',keepPos);
</script></body></html>"""

if __name__ == "__main__":
    import sys
    sys.stdout.write(render(Path(sys.argv[1]), sys.argv[2]))
