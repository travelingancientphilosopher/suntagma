"""issues.py --- the Comments, Mistakes and Highlights tabs of "To do and comments" (/issues; the To do tab is todo.py).

  comments     <!-- REVIEW ... --> threads that are not resolved: read, reply, resolve
  highlights   ==marked text==: resolve (the marks go, the text stays), turn into a comment thread, edit
  TODOs        TODO / TBD / FIXME / XXX / [?] marks: listed on the To do tab; done here (mark or whole TODO paragraph removed)
  citations    the linker's unresolved citations: the count links to the Bibliography page
  checks       problems found in the file itself (a footnote mark without its note, a citation key that is not in the
               bibliography, a comment whose words were rewritten, conflict marks), see checks.py; some can be fixed here

Every change is a small edit of the chapter file, guarded by the block's checksum
(a page that is out of date refuses to write), and can be committed to Git on its own.
Reply / resolve of comments reuse reader.comment_action (the Read view's code).
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import paths as P
from texchars import dashes

import anchors as AN
import checks as CK
import excerpts as X
import reader as RD
import reviewunits as RU
import undo as UN

HL = re.compile(r"==(?=\S)((?:(?!\n[ \t]*\n)[^=])+?)(?<=\S)==")
from priority import is_priority, comment_priority  # noqa: E402
TODO = re.compile(r"\b(?:TODO|TBD|FIXME|XXX)\b|\[\?\]")
TODO_PARA = re.compile(r"^\s*(?:\*\*|_|\*)?(?:TODO|TBD|FIXME|XXX)\b(?:\*\*|_|\*)?\s*[:.\-]?\s*", re.I)


PRI = "<span style='background:#B3321E;color:#fff;border-radius:4px;padding:1px 7px;margin-right:6px;font-size:11px;letter-spacing:.04em'>PRIORITY</span>"


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _read(p: Path) -> str:
    return p.read_bytes().decode("utf-8")


def _join(B: list) -> str:
    return "".join(b.body + b.tail for b in B)


def front_matter_end(B: list) -> int:
    """Index of the first block after the YAML front matter (0 when there is none)."""
    if not B:
        return 0
    i = 0
    while i < len(B) and not B[i].body.strip():
        i += 1
    if i >= len(B) or not B[i].body.startswith("---"):
        return i
    first = True
    for j in range(i, len(B)):
        lines = B[j].body.split("\n")[1:] if first else B[j].body.split("\n")
        first = False
        if any(x.strip() in ("---", "...") for x in lines):
            return j + 1
    return i


def _is_text(body: str) -> bool:
    return bool(body.strip()) and not body.lstrip().startswith("<!--") and not re.match(r"---\s*\n", body)


# ------------------------------------------------------------------------------------------------ collecting ---

_BORDER = re.compile(r"^\s*[+|][-=:+|\s]*$")
_NOTHING = re.compile(r"^[+:\-=|\s]*$")


def hl_hits(body: str) -> list:
    """The ==highlights== of a block. Grid-table borders (`+====:+:==+`) contain `==` too; they are not highlights."""
    out = []
    for m in HL.finditer(body):
        line = body[body.rfind("\n", 0, m.start()) + 1:(body.find("\n", m.end()) if body.find("\n", m.end()) >= 0 else len(body))]
        if _NOTHING.match(m.group(1)) or _BORDER.match(line):
            continue
        out.append(m)
    return out


def collect(root: Path, cid: str, resolved: bool = False, keys=None) -> dict:
    p = P.chapter_file(root, cid)
    raw = _read(p)
    B = RU.parse_blocks(raw)
    T = X.Text(root, raw, B)                              # draws the passages; "at": a hit's place in its block
    out = {"comments": [], "highlights": [], "todos": [], "checks": CK.run_chapter(root, cid, raw, keys), "text": T}
    _, comments = RD.parse_comments(raw)
    for c in comments:
        if c["resolved"] and not resolved:
            continue
        c["priority"] = comment_priority(c)
        out["comments"].append(c)
    for n, b in enumerate(B):
        if not _is_text(b.body):
            continue
        for k, m in enumerate(hl_hits(b.body)):
            out["highlights"].append({"n": n, "k": k, "sig": md5(b.body), "text": m.group(1), "at": m.span()})
        for k, m in enumerate(TODO.finditer(b.body)):
            out["todos"].append({"n": n, "k": k, "sig": md5(b.body), "at": m.span(),
                                 "priority": is_priority(b.body),
                                 "whole": bool(TODO_PARA.match(b.body)) and len(re.sub(r"\s+", " ", b.body).split()) < 60})
    return out


def comment_place(T, c: dict) -> str:
    """"Note 4" for a comment whose words are in a note, "" for one on the text (its phrase says where it is). A comment
    can stand after the notes of its paragraph, so the words are looked for in the paragraph too, and count as there."""
    if not c["anchor"]:
        return ""
    at = [i for i, b in enumerate(T.B) if RU._cls(b.body) == "comment"]       # by idx, like anchors.check
    if c["idx"] >= len(at):
        return ""
    note = ""
    for j in range(at[c["idx"]] - 1, -1, -1):
        body = T.B[j].body
        if not body.strip() or RU._cls(body) in ("comment", "flag"):
            continue
        if RU._cls(body) != "footnote" and not re.match(r"(?: {4}|\t)", body):
            return "" if note and AN.find(body, c["anchor"], loose=False) else note
        note = note or T.place(j, c["anchor"])
    return note


def _anchor(a: str) -> str:
    """The words a comment is on. The importer cuts long ones at a fixed length: a word cut in two goes."""
    return re.sub(r"\s+\S*…$", " …", a) if len(a) > 60 else a


def check_passage(T, ck: dict) -> tuple[str, str]:
    """(the passage a mistake is in, the mistake marked as it was typed; "Note 4" or ""), or two empty strings."""
    kind, n, key = ck["kind"], ck.get("n", -1), ck.get("key", "")
    if kind not in ("note_missing", "note_unused", "note_twice", "cite_missing", "highlight_open") or not 0 <= n < len(T.B):
        return "", ""
    body, a, b = T.B[n].body, -1, -1
    if kind == "note_missing":
        m = re.search(r"\[\^" + re.escape(key) + r"\](?!:)", body)
        a, b = m.span() if m else (-1, -1)
    elif kind == "cite_missing":
        cited = re.compile(r"(?<![\w@\\])@\{?" + re.escape(key) + r"(?![\w-])")
        m = next((g for g in CK.CITE_GROUP.finditer(body) if cited.search(g.group(0))), None) or cited.search(body)
        a, b = m.span() if m else (-1, -1)
    elif kind == "highlight_open":
        spans = [m.span() for m in hl_hits(body)]
        a = next((m.start() for m in re.finditer("==", body) if not any(x <= m.start() < y for x, y in spans)), -1)
        b = a + 2
    else:
        m = re.search(r"(?m)^[ \t]{0,3}\[\^" + re.escape(key) + r"\]:[ \t]*", body)
        a = b = m.end() if m else -1
    if a < 0:
        return "", ""
    snip, where = T.around(body, a, b, n)
    return snip, "" if kind in ("note_unused", "note_twice") else where


_OPEN: dict = {}


def open_threads(p: Path) -> int:
    """The comment threads in one file that are not resolved: the number every "N open comments" shows."""
    try:
        st = p.stat()
    except OSError:
        return 0
    k = (st.st_mtime_ns, st.st_size)
    hit = _OPEN.get(str(p))
    if not hit or hit[0] != k:
        raw = _read(p)
        hit = _OPEN[str(p)] = (k, sum(1 for c in RD.parse_comments(raw)[1] if not c["resolved"]) if "REVIEW" in raw else 0)
    return hit[1]


def part_comments(root: Path, stem: str, resolved: bool = False) -> list[dict]:
    """The comment threads of a translation's part, both sides, each with its side (left | right), the side's name and
    the section it is in (sec: its number, sec_title: its heading, the translation's before the original's)."""
    import facing as FC
    import sections as SC
    e = FC.entry_for(root, stem)
    out: list[dict] = []
    if not e:
        return out
    st = FC.FM.settings(root)
    names = {"left": st["left-name"], "right": st["right-name"]}
    texts = {s: _read(p) if p.exists() else "" for s, p in zip(("left", "right"), FC.FM.part_files(root, e.target))}
    sides = {s: FC.FM.parse_text(t) for s, t in texts.items()}
    heads = None
    for side, text in texts.items():
        cs = [c for c in RD.parse_comments(text)[1] if resolved or not c["resolved"]]
        if not cs:
            continue
        if heads is None:
            heads = {r["id"]: "" if r.get("w") else r["t"] for r in SC.rows(sides["left"], sides["right"]) if r["k"] == "p"}
        lines = [text.count("\n", 0, m.start()) for m in RD.REVIEW_RE.finditer(text)]      # by idx: the comment's line
        for c in cs:
            sec = next((b.id for b in sides[side].blocks if b.kind == "p" and b.start <= lines[c["idx"]] < b.end), "")
            out.append(dict(c, side=side, side_name=names[side], priority=comment_priority(c), sec=sec, sec_title=heads.get(sec, "")))
    return out


def severity(root: Path, keys=None) -> dict:
    """Per chapter: red = things that need fixing (error checks, priority comments/TODOs),
    notice = everything else that is open (warnings, plain comments, highlights, TODOs)."""
    out = {}
    keys = keys if keys is not None else CK.bib_keys(root)
    for p in P.chapter_files(root):
        cid = p.stem
        it = collect(root, cid, False, keys)
        errs = [x for x in it["checks"] if x["level"] == "error" and x["kind"] != "conflict"]
        warns = [x for x in it["checks"] if x["level"] != "error" and x["kind"] != "conflict"]
        pri = sum(1 for x in it["comments"] + it["todos"] if x.get("priority"))
        plain = len(it["comments"]) + len(it["todos"]) - pri
        d = {"red": len(errs) + pri, "errors": len(errs), "priority": pri, "warn": len(warns), "comments": len(it["comments"]),
             "highlights": len(it["highlights"]), "todos": len(it["todos"]), "plain": plain}
        d["notice"] = len(warns) + plain + len(it["highlights"])
        if d["red"] or d["notice"]:
            out[cid] = d
    return out


# ------------------------------------------------------------------------------------------------ editing ---

def _commit(root: Path, cid: str, msg: str):
    import imports as IM
    return IM._commit(root, [P.chapter_rel(root, cid)], msg)


def _short(s: str, n: int = 50) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def act(S, v: dict, form: dict) -> dict:
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid, action = g("chapter"), g("action")
    p = P.chapter_file(root, cid)
    if not S.ID_RE.match(cid) or not p.exists():
        return {"ok": False, "error": "no such chapter"}
    B = RU.parse_blocks(_read(p))
    note = ""
    new_text = None
    if action == "anchor_fix":
        raw = _read(p)
        item = next((x for x in AN.check(raw) if str(x["idx"]) == g("idx")), None)
        if not item or item["sig"] != g("sig"):
            return {"ok": False, "error": "that comment changed since this page was drawn; reload it first"}
        fixed = AN.fix(raw, item["idx"])
        if not fixed:
            return {"ok": False, "error": "that paragraph has no words to anchor to"}
        new_text, old_a, new_a = fixed
        note = f"Comment in {cid} moved from “{_short(old_a, 30)}” to the last word of its paragraph (“{new_a}”)"
    elif action in ("fn_define", "fn_remove"):
        try:
            n = int(g("n"))
            b = B[n]
        except (ValueError, IndexError):
            return {"ok": False, "error": "that passage is no longer in the chapter; reload the page"}
        if md5(b.body) != g("sig"):
            return {"ok": False, "error": "the chapter changed since this page was drawn; reload it first"}
        key = g("key")
        if not re.fullmatch(r"[^\]\s]+", key):
            return {"ok": False, "error": "unknown note"}
        if action == "fn_define":
            text = " ".join(g("text").split())
            if not text:
                return {"ok": False, "error": "write the note first"}
            j = n + 1
            while j < len(B) and RU._cls(B[j].body) == "comment":
                j += 1
            last, at_end = B[j - 1], j == len(B)
            B[j - 1] = RU.Block(last.body, "\n\n")
            B.insert(j, RU.Block(f"[^{key}]: {text}", last.tail if at_end else "\n\n"))
            note = f"Note [^{key}] written in {cid}: {_short(text)}"
        else:
            B[n] = RU.Block(re.sub(r"[ \t]?\[\^" + re.escape(key) + r"\](?!:)", "", b.body), b.tail)
            note = f"Footnote mark [^{key}] taken out in {cid}"
    elif action == "todo_add":
        text = " ".join(g("text").split())
        if not text:
            return {"ok": False, "error": "write the TODO first"}
        i = front_matter_end(B)
        B.insert(i, RU.Block(f"TODO: {text}", "\n\n"))
        if i > 0 and not B[i - 1].tail.endswith("\n\n"):
            B[i - 1] = RU.Block(B[i - 1].body, "\n\n")
        note = f"TODO added to {cid}: {_short(text)}"
    else:
        try:
            n, k = int(g("n")), int(g("k"))
            b = B[n]
        except (ValueError, IndexError):
            return {"ok": False, "error": "that passage is no longer in the chapter; reload the page"}
        if md5(b.body) != g("sig"):
            return {"ok": False, "error": "the chapter changed since this page was drawn; reload it first"}
        body = b.body
        if action in ("hl_resolve", "hl_comment"):
            ms = hl_hits(body)
            if k >= len(ms):
                return {"ok": False, "error": "that highlight is no longer there; reload the page"}
            m = ms[k]
            if action == "hl_resolve":
                B[n] = RU.Block(body[:m.start()] + m.group(1) + body[m.end():], b.tail)
                note = f"Resolved highlight in {cid}: {_short(m.group(1))}"
            else:
                text = g("text").strip()
                if not text:
                    return {"ok": False, "error": "write the comment first"}
                who = RD._git_name(root)
                when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                anchor = _short(m.group(1), 80).replace('"', "'")
                lines = text.replace("\r\n", "\n").split("\n")
                msg = f"- **{who}** ({when}): {lines[0]}" + "".join("\n" + ("  " + x if x.strip() else "") for x in lines[1:])
                B.insert(n + 1, RU.Block(f'<!-- REVIEW anchored to: "{anchor}"\n{msg}\n-->', b.tail if b.tail.endswith("\n\n") else "\n\n"))
                if not b.tail.endswith("\n\n"):
                    B[n] = RU.Block(b.body, "\n\n")
                note = f"Comment on highlight in {cid}: {_short(m.group(1))}"
        elif action == "todo_done":
            ms = list(TODO.finditer(body))
            if k >= len(ms):
                return {"ok": False, "error": "that mark is no longer there; reload the page"}
            m = ms[k]
            whole = TODO_PARA.match(body) and len(re.sub(r"\s+", " ", body).split()) < 60
            if whole:
                del B[n]
                note = f"TODO done in {cid}: {_short(body)}"
            else:
                tail = body[m.end():]
                tail = re.sub(r"^[:.\-]?[ \t]*", "", tail)
                head = body[:m.start()].rstrip(" \t") + (" " if body[:m.start()].rstrip(" \t") and tail else "")
                B[n] = RU.Block(head + tail, b.tail)
                note = f"TODO mark removed in {cid}: {_short(body[max(0, m.start() - 20):m.end() + 30])}"
        else:
            return {"ok": False, "error": "unknown action"}
    res = {"ok": True, "note": note, "undo": UN.write(root, p, new_text.encode("utf-8") if new_text is not None else _join(B).encode("utf-8"), note, cid)}
    RD._CACHE.clear()
    if g("commit") == "1":
        sha, why = _commit(root, cid, note)
        res.update(commit=sha, commit_note=why)
    return res


# ------------------------------------------------------------------------------------------------ the page ---

TITLE = "To do and comments"
BAR_CSS = """
.ibar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:4px 0 14px;position:sticky;top:0;z-index:20;background:var(--bg);padding:6px 0}
.ibar [hidden]{display:none!important}
.ibar .tabs{display:flex;gap:2px;background:#EFEBE2;border-radius:9px;padding:2px}
html.emb h1.ihead{display:none}.ibar .tab{text-decoration:none;display:inline-block;line-height:1.35;font:500 13px system-ui;background:none;color:#3B434B;border:0;border-radius:7px;padding:4px 10px;cursor:pointer}.ibar .tab span{color:#5E656C;margin-left:3px;font-variant-numeric:tabular-nums}
.ibar .tab.on,.ibar .tab.on:hover{background:#fff;color:#1B1F23;box-shadow:0 1px 2px rgba(0,0,0,.08)}.ibar .tab:hover:not(.on){background:#F7F5F0}
.ibar select{font:13px system-ui;padding:4px 6px;border:1px solid #DDD6C8;border-radius:7px;background:#fff;max-width:260px}
"""


def tabs(S, v: dict, here: str, todos: int, n: dict) -> str:
    """The tabs of "To do and comments": To do (todo.py), Comments, and Mistakes and Highlights when there are some. The same row
    on both pages: a link where the other page is, a button where the list is already here. n: how many of each kind."""
    qs = "" if S.ROOT_OVERRIDE else "&v=" + S.e(v["name"])
    out = [f"<a class='tab{' on' if here == 'todo' else ''}' id=tabtodo href='/todo{qs.replace('&', '?', 1)}'>To do <span>{todos or ''}</span></a>"]
    for k, label in (("comment", "Comments"), ("check", "Mistakes"), ("highlight", "Highlights")):
        if n[k] or k == "comment":
            on = " on" if k == here else ""
            num = f"<span>{n[k] or ''}</span>"
            out.append(f"<a class=tab href='/issues?kind={k}{qs}'>{label} {num}</a>" if here == "todo" else f"<button type=button class='tab{on}' data-f={k}>{label} {num}</button>")
    return "<div class=tabs>" + "".join(out) + "</div>"


def tab_counts(S, root: Path) -> dict:
    """What the To do tab shows on the other tabs."""
    import imports as IM
    n, keys = {"comment": 0, "highlight": 0, "check": 0}, CK.bib_keys(root)
    for c in IM.chapters_of(S, root):
        if P.chapter_file(root, c["id"]).exists():
            it = collect(root, c["id"], False, keys)
            n["comment"] += len(it["comments"])
            n["highlight"] += len(it["highlights"])
            n["check"] += len(it["checks"]) + (c.get("unlinked_citations") or 0)
    if P.is_facing(root):
        import facing as FC
        n["comment"] += sum(open_threads(p) for x in FC.FM.read_contents(root) if x.kind == "facing" for p in FC.FM.part_files(root, x.target))
    return n


CSS = """
.it .k .sec{font-weight:600;color:#3B434B}
.more{position:relative;display:inline-flex}.mb{font:600 14px system-ui;background:none!important;border:0!important;color:#5E656C!important;padding:2px 8px!important;border-radius:6px;cursor:pointer;letter-spacing:1px}.mb:hover{background:#EFEBE2!important}
.mm{display:none;position:absolute;right:0;top:calc(100% + 4px);z-index:40;background:#fff;border:1px solid #DDD6C8;border-radius:9px;box-shadow:0 8px 24px rgba(0,0,0,.14);padding:6px;min-width:180px;flex-direction:column;gap:2px}
.more.on .mm{display:flex}.mm button{font:13px system-ui!important;text-align:left;background:none!important;border:0!important;padding:5px 8px!important;border-radius:6px;color:#A33B0E!important;margin:0!important;cursor:pointer}.mm button:hover{background:#FBE6DA!important}
.mm.opts{min-width:300px;padding:8px 10px;gap:6px}.mm.opts label{font:13.5px system-ui;display:flex;gap:6px;align-items:center}.mm .hint{font:12px/1.45 system-ui;color:#5E656C;border-top:1px solid #F0ECE3;padding-top:6px}
.mm kbd{font:600 11px ui-monospace,Menlo,monospace;background:#F5F2EA;border:1px solid #DDD6C8;border-radius:4px;padding:0 4px}
.chap{margin:22px 0 6px;display:flex;gap:12px;align-items:baseline}.chap h2{margin:0;font-size:19px}.chap .by{font-size:13px}
.it{background:#fff;border:1px solid #EAE5DA;border-radius:10px;padding:10px 14px;margin:6px 0;max-width:920px}
.it .k{font:12.5px system-ui;color:#7A6A45}.it .k.c{color:#5E656C}
.it .snip{font:16px/1.5 Georgia,serif;margin:3px 0}.it mark.hit{background:#FFE9A8;padding:0 2px;border-radius:3px}.it mark.hl{background:#FFF3CC;padding:0 1px}.it .cite{color:#6B7077;font-size:.88em;font-family:system-ui}.it sup{font-size:.7em;line-height:0;color:#B4651A}.it sup.x{color:inherit}.it sub{font-size:.7em;line-height:0}.it .psg{color:#1B1F23}
.it .acts{display:flex;gap:4px;flex-wrap:wrap;margin-top:6px;font:13px system-ui;align-items:center}
.it .acts>button,.it .acts>a{font:500 13px system-ui;padding:3px 8px;border:0;border-radius:6px;background:none;color:#1F5C73;cursor:pointer;text-decoration:none}.it .acts>button:hover,.it .acts>a:hover{background:#EEF3F5}
.it .acts>button.go{background:#EEF3F5;color:#1F5C73;font-weight:600}.it .acts>button.go:hover{background:#DCE8EC}
.it .acts .more{margin-left:auto}.it .acts>button[data-a=dup_delete]{color:#A33B0E}
.msg{margin:6px 0;font:14px/1.45 system-ui}.msg.reply{margin-left:22px;border-left:2px solid #E4DFD5;padding-left:10px}.msg b{margin-right:6px}.msg>i{color:#5B636B;font-style:normal;font-size:12px}.msg div b{margin:0}
.it textarea{width:100%;min-height:60px;font:14px system-ui;border:1px solid #CFC8B8;border-radius:6px;padding:6px 8px;margin-top:6px}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#1F2328;color:#fff;padding:8px 16px;border-radius:8px;font:14px system-ui;display:none;z-index:50;max-width:80vw}
.gone{opacity:.35;transition:opacity .3s}
.it.cur{outline:2px solid #1F5C73;outline-offset:1px}
#kbbar{position:sticky;top:0;z-index:20;background:rgba(252,251,248,.95);border-bottom:1px solid #E4DFD5;margin:0 -4px 8px;padding:6px 4px;font:13px system-ui;color:#5B636B;display:flex;gap:14px;flex-wrap:wrap}#kbbar kbd{font:600 12px ui-monospace,Menlo,monospace;background:#fff;border:1px solid #CFC8B8;border-radius:4px;padding:0 5px}
.it.chk.err{border-left:3px solid #B5301F}.it.chk.warn{border-left:3px solid #C98A00}.it.chk .k{color:#8A3B12;font-weight:600}
"""


def _chapter_title(c: dict) -> str:
    t = X.quotes(dashes(re.sub(r"[*_]|\s*//\s*", " ", c.get("short_title") or c.get("title") or c["id"])))
    return (f"{c['number']}. " if c.get("number") else "") + t


def page(S, v: dict, q: dict) -> tuple[int, bytes]:
    import imports as IM
    root = Path(v["path"])
    qs = "?v=" + S.e(v["name"])
    only = (q.get("chapter") or [""])[0]
    show_res = (q.get("resolved") or [""])[0] == "1"
    rows = IM.chapters_of(S, root)
    git_on = (root / ".git").exists()
    e = S.e
    totals = {"comments": 0, "highlights": 0, "citations": 0, "checks": 0, "priority": 0}
    keys = CK.bib_keys(root)
    kind = (q.get("kind") or [""])[0]
    secs, opts, chapters = [], "", 0

    def comment_card(cm: dict, data: str, show: str, top: str, T) -> str:
        ents = "".join(
            f"<div class='msg {'reply' if x['reply'] else ''}'><b>{e(x['who'])}</b><i>{e(x['when'].replace('T', ' ').rstrip('Z')[:16])}</i>"
            f"{' <i>(resolved)</i>' if x['resolved'] else ''}<div>{'<br>'.join(X.line(ln, T) for ln in x['lines'])}</div></div>" for x in cm["entries"])
        note = T.numbers[0].get(cm["note"])
        at = comment_place(T, cm)
        where = (f"{at} · " if at else "") + (f"on “{X.line(_anchor(cm['anchor']), T)}”" if cm["anchor"] else ((f"on note {note}" if note else "on a note") if cm["note"] else top))
        return (f"<div class=it data-kind=comment {data} data-idx={cm['idx']} data-sig='{cm['sig']}'><div class='k c'>{PRI if cm.get('priority') else ''}{where}</div>{ents}"
                f"<div class=acts><button data-a={'unresolve' if cm['resolved'] else 'resolve'} class=go>{'Reopen' if cm['resolved'] else 'Resolve'}</button><button data-a=reply>Reply</button>"
                f"<a href='{show}' target=_blank>Show in text</a>"
                "<span class=more><button type=button class=mb aria-label='More' title='More'>···</button><span class=mm><button data-a=delete>Delete thread…</button></span></span></div></div>")

    def section_of(x: dict) -> str:
        t = f"{x['sec']} {_short(x['sec_title'], 70)}".strip() if x["sec"] else ""
        return f"<b class=sec>§ {e(t)}</b> · " if t else ""

    parts, order = {}, {}
    if P.is_facing(root):                                # a translation: its parts too, in the order of the book
        import facing as FC
        for n, x in enumerate(FC.sidebar(root)):
            order[("part:" if x["kind"] == "facing" else "") + x["id"]] = n
            if x["kind"] == "facing":
                parts["part:" + x["id"]] = x["title"]
        rows = sorted(rows + [{"id": k} for k in parts], key=lambda c: order.get(c["id"], 10 ** 6))
    for c in rows:
        cid = c["id"]
        if cid in parts:
            stem = cid[5:]
            opts += f"<option value='{e(cid)}'{' selected' if cid == only else ''}>{e(parts[cid])}</option>"
            cms = part_comments(root, stem, show_res) if not only or cid == only else []
            if cms:
                totals["comments"] += len(cms)
                totals["priority"] += sum(1 for x in cms if x.get("priority"))
                secs.append(f"<div class=chap data-ch='{e(cid)}'><h2>{e(parts[cid])}</h2><span class=by><span class=cn>{len(cms)}</span> open · "
                            f"<a href='/facing/{e(stem)}{qs}' target=_blank>Read</a></span></div>"
                            + "".join(comment_card(x, f"data-part='{e(stem)}' data-side={x['side']}", f"/facing/{e(stem)}{qs}&cm={x['side']}{x['idx']}",
                                                   "at the top of the part", X.Text(root)).replace("<div class='k c'>", f"<div class='k c'>{section_of(x)}{e(x['side_name'])} · ", 1) for x in cms))
            continue
        if not (P.chapter_file(root, cid)).exists():
            continue
        opts += f"<option value='{e(cid)}'{' selected' if cid == only else ''}>{e(_chapter_title(c))}</option>"
        chapters += 1
        if only and cid != only:
            continue
        it = collect(root, cid, show_res, keys)
        cit = c.get("unlinked_citations") or 0
        n = len(it["comments"]) + len(it["highlights"]) + cit + len(it["checks"])       # TODO marks are on the To do tab
        for k in ("comments", "highlights", "checks"):
            totals[k] += len(it[k])
        totals["citations"] += cit
        totals["priority"] += sum(1 for x in it["comments"] if x.get("priority"))
        if not n:
            continue
        body, T = [], it["text"]
        for ck in it["checks"]:
            lvl = "err" if ck["level"] == "error" else "warn"
            data = f"data-kind=check data-ch='{e(cid)}' data-n={ck.get('n', 0)} data-key='{e(ck.get('key', ''))}' data-idx={ck.get('idx', -1)} data-sig='{ck.get('sig', '')}'"
            acts = ""
            if ck["kind"] == "note_missing":
                acts = ("<input type=text class=fntx placeholder='Write the note here…' style='flex:1;min-width:260px'>"
                        "<button data-a=fn_define class=go>Add this note</button><button data-a=fn_remove>Take the mark out of the text</button>"
                        f"<button data-a=edit data-b={ck['n']}>Edit paragraph</button>")
            elif ck["kind"] == "anchor":
                acts = (f"<button data-a=anchor_fix class=go>Move it to the last word</button>"
                        f"<a href='/read/{e(cid)}{qs}&b={ck['n']}' target=_blank>Show in text</a>")
            elif ck["kind"] == "comment_dup":
                acts = "<button data-a=dup_delete>Delete the copy</button>"
            elif ck["kind"] == "conflict":
                acts = f"<a href='/conflicts{qs}&chapter={e(cid)}'><b>Settle them</b></a>"
            elif ck["kind"] == "cite_missing":
                acts = f"<a href='/bib/new{qs}&key={e(ck['key'])}'>Add it to the Bibliography</a><button data-a=edit data-b={ck['n']}>Edit paragraph</button>"
            elif "n" in ck:
                acts = f"<a href='/read/{e(cid)}{qs}&b={ck['n']}' target=_blank>Show in text</a><button data-a=edit data-b={ck['n']}>Edit paragraph</button>"
            snip, where = check_passage(T, ck)
            body.append(f"<div class='it chk {lvl}' {data}><div class='k'>{'Needs fixing' if lvl == 'err' else 'Worth a look'}{' · ' + where if where else ''}</div>"
                        f"<div class=snip style='font-family:system-ui;font-size:15px'>{X.line(ck['text'], T) if ck['kind'] == 'anchor' else e(ck['text'])}</div>"
                        f"{f'<div class=snip><span class=psg>{snip}</span></div>' if snip else ''}<div class=acts>{acts}</div></div>")
        for cm in it["comments"]:
            body.append(comment_card(cm, f"data-ch='{e(cid)}'", f"/read/{e(cid)}{qs}&c={cm['idx']}", "at the top of the chapter", T))
        for h in it["highlights"]:
            snip, where = T.around(T.B[h["n"]].body, *h["at"], h["n"])
            body.append(
                f"<div class=it data-kind=highlight data-ch='{e(cid)}' data-n={h['n']} data-k={h['k']} data-sig='{h['sig']}'><div class=k>{where or 'In the text'}</div>"
                f"<div class=snip>{snip}</div><div class=acts><a href='/read/{e(cid)}{qs}&b={h['n']}&hl={h['k']}' target=_blank>Show in text</a>"
                f"<button data-a=hl_resolve class=go>Resolve (remove the marks)</button><button data-a=hl_comment>Turn into a comment</button>"
                f"<button data-a=edit data-b={h['n']}>Edit paragraph</button></div></div>")
        if cit:
            body.append(f"<div class=it data-kind=check><div class=k>citations</div><div class=snip>{cit} citation(s) the linker could not match to the bibliography.</div>"
                        f"<div class=acts><a href='/bib{qs}'>Open the Bibliography page</a></div></div>")
        secs.append(f"<div class=chap data-ch='{e(cid)}'><h2>{e(_chapter_title(c))}</h2><span class=by><span class=cn>{n}</span> open · "
                    f"<a href='/read/{e(cid)}{qs}' target=_blank>Read</a></span></div>" + "".join(body))
    several = opts.count("<option") > 1
    every = "All chapters" if not parts else "All parts and chapters" if chapters else "All parts"
    sel = f"<select id=chsel title='Which text to list'{'' if several else ' hidden'}><option value=''>{every}</option>{opts}</select>"
    n = {"comment": totals["comments"], "highlight": totals["highlights"], "check": totals["checks"] + totals["citations"]}
    kind = "check" if kind == "citation" else kind
    if kind not in n:                                    # a link to a text's open things: the first tab that has any
        kind = next((k for k in ("comment", "check", "highlight") if n[k]), "comment")
    elif not n[kind]:                                    # its last one was dealt with: the tab is gone
        kind = "comment"
    import todo as TD
    body = (S.nav(v, "todo") + f"<h1 class=ihead>{TITLE}</h1><div class=ibar>{tabs(S, v, kind, TD.count(S, v), n)}<span style='flex:1'></span>{sel}"
            "<span class=more><button type=button class=mb id=optb title='Options' aria-label='Options'>···</button><span class='mm opts'>"
            f"<label><input type=checkbox id=shres{' checked' if show_res else ''}> Show resolved comments</label>"
            + ("<label><input type=checkbox id=gitc> Save a version after every change</label>" if git_on else "")
            + "<span class=hint>Keys: <kbd>j</kbd> <kbd>k</kbd> move · <kbd>e</kbd> resolve · <kbd>r</kbd> reply · <kbd>o</kbd> show in text</span>"
              "<span class=hint>Write <b>!!</b>, or begin a comment with IMPORTANT, to make it a priority.</span></span></span></div>"
            "<span id=kbhint hidden></span>" + "".join(secs) + "<p id=nokind class=by hidden></p><div id=toast></div>"
            f"<script>const T={json.dumps(S.TOKEN)},V={json.dumps(v['name'])},KIND={json.dumps(kind)};{JS}</script>")
    return 200, S.page(TITLE, f"<style>{BAR_CSS}{CSS}</style>" + body)


JS = r"""
const $=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)];
const toast=(m,ms=3500,uid)=>{const t=$('#toast');t.textContent=m;t.style.display='block';
 if(uid){const b=document.createElement('button');b.textContent='Undo';b.style.cssText='margin-left:12px;background:#fff;color:#1F2328;border:0;border-radius:6px;padding:2px 10px;font:600 13px system-ui;cursor:pointer';
  b.onclick=async()=>{const j=await post('/undo/act',{id:uid});if(j.ok){tell();toast('Undone');setTimeout(()=>location.reload(),700)}else toast(j.error||'Could not undo',6000)};t.appendChild(b)}
 clearTimeout(toast.h);toast.h=setTimeout(()=>t.style.display='none',uid?12000:ms)};
// the count in the sidebar follows at once (several in a row: asked for once)
const tell=()=>{clearTimeout(tell.t);tell.t=setTimeout(()=>{try{parent!==window&&parent.postMessage({refresh:true},location.origin)}catch(e){}},600)};
const git=()=>$('#gitc')&&$('#gitc').checked?'1':'';
async function post(url,data){const r=await fetch(url+'?v='+encodeURIComponent(V),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:T},data))});return r.json()}
$('#chsel').onchange=e=>{const q=new URLSearchParams({v:V});if(e.target.value)q.set('chapter',e.target.value);if($('#shres').checked)q.set('resolved','1');if(kindNow)q.set('kind',kindNow);location='/issues?'+q}
$('#shres').onchange=()=>$('#chsel').onchange({target:$('#chsel')});
// the kind shown is kept in the address (?kind=comment), so a reload or another chapter stays on it
const none=()=>{$('#nokind').hidden=!!$(`.it[data-kind=${kindNow}]`);$('#nokind').textContent='No open '+({comment:'comments',highlight:'highlights',check:'mistakes'})[kindNow]+'.'};
let kindNow='';function showKind(f){kindNow=f;$$('.tab[data-f]').forEach(x=>x.classList.toggle('on',x.dataset.f===f));none();
 const q=new URLSearchParams(location.search);if(f)q.set('kind',f);else q.delete('kind');history.replaceState(null,'',location.pathname+'?'+q);
 $$('.it').forEach(i=>i.style.display=(!f||i.dataset.kind===f)?'':'none');$$('.chap').forEach(h=>{let n=h.nextElementSibling,any=0;while(n&&n.classList.contains('it')){if(n.style.display!=='none')any++;n=n.nextElementSibling}h.style.display=any?'':'none';const c=$('.cn',h);if(c){c.dataset.all=c.dataset.all||c.textContent;c.textContent=f?any:c.dataset.all}})}
$$('.tab[data-f]').forEach(c=>c.onclick=()=>showKind(c.dataset.f));showKind(KIND);
// ··· menus (options, and Delete on a card)
document.addEventListener('click',e=>{const mb=e.target.closest('.more>.mb');$$('.more.on').forEach(m=>{if(!mb||m!==mb.parentNode)m.classList.remove('on')});
 if(mb){mb.parentNode.classList.toggle('on');e.stopPropagation()}else if(!e.target.closest('.mm.opts'))$$('.more.on').forEach(m=>m.classList.remove('on'))},true);
var reloadWith=function(j){try{sessionStorage.setItem('ismsg',JSON.stringify({m:j.note+(j.commit?' · committed '+j.commit:''),u:j.undo}))}catch(e){}location.reload()};
try{const m=sessionStorage.getItem('ismsg');if(m){sessionStorage.removeItem('ismsg');const o=JSON.parse(m);toast(o.m,5000,o.u);tell()}}catch(e){}
function done(it,j){toast(j.note||'Done'+(j.commit?' · committed '+j.commit:''),5000,j.undo);it.classList.add('gone');tell();
 // one less on the tabs and beside the title of its text
 const less=c=>{if(c)c.textContent=Math.max(0,+c.textContent-1)||(c.closest('.tab')?'':0)};less($(`.tab[data-f=${it.dataset.kind}] span`));
 let h=it;while(h&&!h.classList.contains('chap'))h=h.previousElementSibling;const c=h&&$('.cn',h);if(c){less(c);if(c.dataset.all)c.dataset.all=Math.max(0,c.dataset.all-1)}
 setTimeout(()=>{it.remove();none();if(h&&!+c.textContent)h.style.display='none'},400)}
document.addEventListener('click',async e=>{const b=e.target.closest('.acts button');if(!b)return;const it=b.closest('.it'),a=b.dataset.a,d=it.dataset;
 if(a==='edit'){location='/read/'+d.ch+'?v='+encodeURIComponent(V)+'&b='+b.dataset.b+'&edit=1';return}
 if(a==='dup_delete'){if(!await ask('Delete the copy? The other comment stays. You can undo it right afterwards, or from the History page.'))return;
  const j=await post('/read/comment',{chapter:d.ch,idx:d.idx,sig:d.sig,action:'delete'});if(!j.ok){toast(j.error);return}reloadWith({note:'Duplicate comment deleted',undo:j.undo});return}
 if(d.kind==='comment'){
  // a translation's part keeps its comments in the files of its two sides
  const cpost=x=>post(d.part?'/facing/comment':'/read/comment',Object.assign({idx:d.idx,sig:d.sig},d.part?{part:d.part,side:d.side}:{chapter:d.ch},x));
  if(a==='reply'){let box=$('.rbox',it);if(box){box.remove();return}box=document.createElement('div');box.className='rbox';box.innerHTML='<textarea placeholder="Reply…"></textarea><div class=acts><button class=go>Send reply</button></div>';
   $('.acts',it).after(box);$('textarea',box).focus();$('button',box).onclick=async()=>{const t=$('textarea',box).value.trim();if(!t)return;
    const j=await cpost({action:'reply',text:t});if(!j.ok){toast(j.error);return}if(!j.sig){reloadWith({note:'Reply saved'});return}d.sig=j.sig;
    const m=document.createElement('div');m.className='msg reply';m.innerHTML='<b></b><i></i><div></div>';$('b',m).textContent=j.who;$('i',m).textContent=j.when.replace('T',' ').slice(0,16);$('div',m).textContent=t;$('.acts',it).before(m);box.remove();toast('Reply saved')};return}
  if(a==='delete'){if(!await ask('Delete this comment thread? You can undo it right afterwards, or from the History page.'))return;
   const j=await cpost({action:'delete'});if(!j.ok){toast(j.error);return}reloadWith({note:'Comment thread deleted',undo:j.undo});return}
  const j=await cpost({action:a});if(!j.ok){toast(j.error);return}done(it,{note:a==='resolve'?'Resolved':'Reopened',undo:j.undo});return}
 let data={action:a,chapter:d.ch,n:d.n,k:d.k,sig:d.sig,key:d.key,idx:d.idx,commit:git()};
 if(a==='fn_define'){data.text=$('.fntx',it).value;if(!data.text.trim()){toast('Write the note first');return}}
 if(a==='hl_comment'){let box=$('.rbox',it);if(box){box.remove();return}box=document.createElement('div');box.className='rbox';box.innerHTML='<textarea placeholder="What needs to be addressed?"></textarea><div class=acts><button class=go>Add comment</button></div>';
  $('.acts',it).after(box);$('textarea',box).focus();$('button',box).onclick=async()=>{data.text=$('textarea',box).value;const j=await post('/issues/act',data);if(!j.ok){toast(j.error);return}reloadWith(j)};return}
 const j=await post('/issues/act',data);if(!j.ok){toast(j.error);return}
 reloadWith(j)});
// ---- keyboard: j/k move through the items, e does the main thing (resolve, mark done), r replies, o shows it in the text
let cur=-1;const items=()=>$$('.it').filter(i=>i.style.display!=='none'&&!i.classList.contains('gone'));
function focusItem(n,scroll=true){const l=items();if(!l.length)return;n=Math.max(0,Math.min(l.length-1,n));$$('.it.cur').forEach(x=>x.classList.remove('cur'));cur=n;l[n].classList.add('cur');
 if(scroll)l[n].scrollIntoView({block:'center',behavior:'smooth'});const h=$('#kbhint');if(h)h.textContent='Item '+(n+1)+' of '+l.length}
document.addEventListener('keydown',e=>{if(e.target.closest('input,textarea,select')||e.metaKey||e.ctrlKey||e.altKey)return;const l=items();
 if(e.key==='j'){e.preventDefault();focusItem(cur+1)}else if(e.key==='k'){e.preventDefault();focusItem(cur<0?0:cur-1)}
 else if(cur>=0&&l[cur]){const it=l[cur];
  if(e.key==='e'){const b=$('.acts button.go',it);if(b){e.preventDefault();b.click()}}
  else if(e.key==='r'){const b=$('.acts button[data-a=reply]',it);if(b){e.preventDefault();b.click();setTimeout(()=>{const t=$('textarea',it);t&&t.focus()},50)}}
  else if(e.key==='o'){const a=$('.acts a[href]',it);if(a){e.preventDefault();a.click()}}
  else if(e.key==='Escape'){it.classList.remove('cur');cur=-1}}});
$$('.it').forEach(i=>i.addEventListener('click',e=>{if(e.target.closest('button,a,textarea,input'))return;const l=items();focusItem(l.indexOf(i),false)}));
const _rw=reloadWith;reloadWith=function(j){try{sessionStorage.setItem('iscur',String(Math.max(cur,0)))}catch(x){}_rw(j)};
try{const c=sessionStorage.getItem('iscur');if(c!==null){sessionStorage.removeItem('iscur');setTimeout(()=>focusItem(+c),50)}}catch(e){}
"""
