"""facing.py --- a facing translation in the app: the parallel text, the contents list, the layout, Word in and out.

    /facing/<part>          the Text view: both sides of one part side by side, row by row on the paragraph ids, a flag
                            where one side has no paragraph; each side can be edited in place. ?view=md shows the two
                            Markdown files side by side, each editable.
    /facing/data            JSON for that page (rows rendered by pandoc)
    POST /facing/save       one paragraph of one side (or a whole side file, in the Markdown view)
    POST /facing/fill       a missing paragraph: start it (an empty one), or mark it as left untranslated (and back)
    /facing-contents        the book in order (contents.yaml): chapters, facing parts, generated parts; add, move, remove;
                            the links from the chapters to paragraph ids, checked
    POST /facing-contents/save
    /facing-layout          the PDF and Word choices (project.yaml), and the exports
    POST /facing-layout/save
    POST /facing/export     the PDF of the book, or the Word table of a part (a make job)
    POST /facing/upload     a returned Word table (raw body), then /facing-import/<part>?f=<name>: what changed
    POST /facing/import     bring it in: dry run writes *_reviewed.md; apply=1 rewrites the two files

The model (paired files, ids, contents.yaml) is the engine's scripts/facing/facing_model.py, so the build scripts and
the app read the files the same way.
"""
from __future__ import annotations

import html as _html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import engine as E
import paths as P
import safesave as SV
import undo as UN
from texchars import dashes

sys.path.insert(0, str(E.ENGINE / "scripts" / "facing"))
import facing_model as FM  # noqa: E402

HERE = Path(__file__).resolve().parent
PART_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")
FROM = "markdown+smart+footnotes+fenced_divs+bracketed_spans+mark"


# ------------------------------------------------------------------ helpers
def entry_for(root: Path, stem: str) -> FM.Entry | None:
    """The contents entry of a facing part, by its file stem (01-prologue); a pair in text/ not yet listed works too."""
    if not PART_RE.match(stem or ""):
        return None
    for e in FM.read_contents(root):
        if e.kind == "facing" and e.stem == stem:
            return e
    st = FM.settings(root)
    lf, rf = FM.part_files(root, f"{st['text']}/{stem}", st)
    return FM.Entry("facing", f"{st['text']}/{stem}") if lf.exists() or rf.exists() else None


def sig(p: Path) -> str:
    try:
        s = p.stat()
        return f"{s.st_mtime_ns}-{s.st_size}"
    except OSError:
        return "none"


# ------------------------------------------------------------------ notes (definitions live outside the divs)
NOTE_DEF_RE = re.compile(r"^\[\^([^\]\s]+)\]:")


def note_defs(side: FM.Side) -> dict:
    """{key: (start, end, text)} for every note definition outside the blocks (line spans, end exclusive)."""
    inside = set()
    for b in side.blocks:
        inside.update(range(b.start, b.end))
    out, lines, i = {}, side.lines, 0
    while i < len(lines):
        m = NOTE_DEF_RE.match(lines[i]) if i not in inside else None
        if not m:
            i += 1
            continue
        j = i + 1
        while j < len(lines) and j not in inside and (lines[j].startswith(("    ", "\t")) or (not lines[j].strip() and j + 1 < len(lines) and lines[j + 1].startswith(("    ", "\t")))):
            j += 1
        out[m.group(1)] = (i, j, "\n".join(lines[i:j]))
        i = j
    return out


def _def_body(full: str) -> str:
    """'[^k]: text\\n    more' -> 'text\\n\\nmore' (what the note editor shows)."""
    s = NOTE_DEF_RE.sub("", full, count=1).lstrip()
    return "\n".join(ln[4:] if ln.startswith("    ") else ln.lstrip("\t") for ln in s.split("\n"))


def _def_full(key: str, body: str) -> str:
    ls = body.strip("\n").split("\n")
    return f"[^{key}]: " + ls[0] + "".join("\n" + ("    " + ln if ln.strip() else "") for ln in ls[1:])


def apply_notes(text: str, ns: dict) -> str:
    """The side file's text with the note editor's changes: {edited: {key: md}, added: [{key, md}], dropped: [key]}."""
    side = FM.parse_text(text)
    defs = note_defs(side)
    lines = list(side.lines)
    edits = []
    for k, md in (ns.get("edited") or {}).items():
        if k in defs:
            s, e, _ = defs[k]
            edits.append((s, e, _def_full(k, md).split("\n")))
    for k in ns.get("dropped") or []:
        if k in defs:
            s, e, _ = defs[k]
            e2 = e + (1 if e < len(lines) and not lines[e].strip() else 0)
            edits.append((s, e2, []))
    for s, e, new in sorted(edits, key=lambda x: -x[0]):
        lines[s:e] = new
    for a in ns.get("added") or []:
        if a.get("key") and a["key"] not in defs:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", _def_full(a["key"], a.get("md") or "")]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ rendering, block by block, remembered
_HTML: dict = {}


def _cache_file(root: Path) -> Path:
    return root / "build" / "facing" / "html-cache.json"


def _cache(root: Path) -> dict:
    k = str(root)
    if k not in _HTML:
        try:
            _HTML[k] = json.loads(_cache_file(root).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _HTML[k] = {}
    return _HTML[k]


def _cache_save(root: Path) -> None:
    c = _cache(root)
    if len(c) > 6000:                                     # forget the oldest half
        for k in list(c)[:3000]:
            del c[k]
    try:
        f = _cache_file(root)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def render_side(root: Path, path: Path, env: dict | None = None) -> dict:
    """{id: html} for one side file (pandoc with facing-html.lua; citations through the project's bibliography).
    Each block is rendered once and remembered (build/facing/html-cache.json) until its text, its notes, the
    bibliography or the filter change; only new or changed blocks go through pandoc. Note numbers start at 1 in
    each block: the page numbers them in order."""
    import hashlib
    if not path.exists():
        return {}
    side = FM.read_side(path)
    defs = note_defs(side)
    st = FM.settings(root)
    bib = root / st["bibliography"]
    csl = root / st["csl"] if st.get("csl") else None
    base = "|".join([sig(bib), sig(csl) if csl else "", sig(HERE / "facing-html.lua"), FROM])
    cache = _cache(root)
    keys, need = {}, []
    for b in side.blocks:
        refs = re.findall(r"\[\^([^\]\s]+)\]", b.text)
        raw = side.lines[b.start] if b.kind == "h" else f"::: {{#{b.id}}}\n{b.text}\n:::"
        h = hashlib.md5((base + "\x00" + raw + "\x00" + "\x00".join(defs[k][2] for k in refs if k in defs)).encode()).hexdigest()
        keys[b.id] = h
        if h not in cache:
            need.append((b, raw, refs))
    if need:
        used = sorted({k for _, _, refs in need for k in refs if k in defs})
        doc = "\n\n".join(raw for _, raw, _ in need) + "\n\n" + "\n\n".join(defs[k][2] for k in used) + "\n"
        args = ["pandoc", "-f", FROM, "-t", "html", "--wrap=none", f"--lua-filter={HERE / 'facing-html.lua'}"]
        if bib.exists() and bib.stat().st_size:
            args += ["--citeproc", f"--bibliography={bib}", "-M", "suppress-bibliography=true"]
            if csl and csl.exists():
                args.append(f"--csl={csl}")
        r = subprocess.run(args, input=doc, cwd=root, capture_output=True, text=True, env=env)
        got = {m.group(1): m.group(3) for m in re.finditer(r'<section data-fid="([^"]+)" data-kind="(\w)">(.*?)</section>', r.stdout, re.S)}
        for b, _, _ in need:
            if b.id in got:
                cache[keys[b.id]] = got[b.id]
        if got:
            _cache_save(root)
    return {bid: cache.get(h, "") for bid, h in keys.items()}


# a word as the chapters' count has it (status_report.WORD: "don't" is one, "neo-Platonic" two); accents typed as separate
# characters stay in their word. The page's words() counts the same drawn text with the same rule, so the two agree.
_WORD = re.compile(r"[^\W_][\w\u0300-\u036f]*(?:['’][^\W_][\w\u0300-\u036f]*)*")


# what a browser takes for a comment or a tag; an editor's <τὸ> is text to it, and to this count
_TAG = re.compile(r"<!--.*?-->|</?[A-Za-z](?:\"[^\"]*\"|'[^']*'|[^>\"'])*>", re.S)


def count_html(h: str) -> tuple[int, int]:
    """(words of the text, words of its notes) of one drawn section (render_side)."""
    n = lambda x: len(_WORD.findall(_html.unescape(_TAG.sub("", x))))      # noqa: E731
    text, _, notes = h.partition("<ol class=fnl>")
    return n(re.sub(r"<sup class=fn\b.*?</sup>", "", text)), n(notes)


def word_counts(root: Path, part: str, env: dict | None = None) -> dict:
    """{left: [text, notes], right: [text, notes]} of a part, headings included, comments and edition marks not."""
    out = {}
    for k, f in zip(("left", "right"), FM.part_files(root, part)):
        c = [count_html(h) for h in render_side(root, f, env).values()]
        out[k] = [sum(x[0] for x in c), sum(x[1] for x in c)]
    return out


def comments_in(md: str) -> list[dict]:
    import reader as RD
    _, cs = RD.parse_comments(md)
    return [{"anchor": c["anchor"], "occ": c["occ"], "note": c["note"], "resolved": c["resolved"], "sig": c["sig"], "k": c["idx"],
             "who": c["entries"][0]["who"], "when": (c["entries"][0]["when"] or "")[:10],
             "text": " ".join(c["entries"][0]["lines"]).strip(), "replies": len(c["entries"]) - 1,
             "thread": [{"who": e["who"], "when": (e["when"] or "")[:10], "text": " ".join(e["lines"]).strip()} for e in c["entries"]]}
            for c in cs]


def chunks(text: str) -> list[dict]:
    """A block's text in the pieces the editor draws: paragraphs (blank-line separated) and comment threads, which
    stay whole even when they hold blank lines. [{md, kind: text|comment, c?}]."""
    import reader as RD
    out: list[dict] = []
    pos = 0

    def plain(t: str) -> None:
        for para in re.split(r"\n[ \t]*\n", t):
            if para.strip():
                out.append({"md": para.strip("\n"), "kind": "text"})
    for m in RD.REVIEW_RE.finditer(text):
        plain(text[pos:m.start()])
        c = comments_in(m.group(0))
        out.append({"md": m.group(0), "kind": "comment", "c": c[0] if c else None})
        pos = m.end()
    plain(text[pos:])
    return out


def _side_json(b: FM.Block | None, html: dict, cids: dict | None = None) -> dict | None:
    if not b:
        return None
    title, body = FM.split_title(b.text) if b.kind == "p" else ("", b.text)
    return {"md": b.text, "html": html.get(b.id, ""), "title": title, "filled": FM.filled(b),
            "comments": [dict(c, idx=(cids or {}).get(b.id, 0) + c["k"]) for c in comments_in(b.text)] if "REVIEW" in b.text else [],
            "untranslated": b.untranslated, "kind": b.kind}


def _part(root: Path, form_or_q: dict):
    g = lambda k: (form_or_q.get(k) or [""])[0]           # noqa: E731
    e = entry_for(root, g("part"))
    if not e:
        return None
    st = FM.settings(root)
    lf, rf = FM.part_files(root, e.target, st)
    return e, st, lf, rf


def data(S, v: dict, q: dict) -> dict:
    root = Path(v["path"])
    stem = (q.get("part") or [""])[0]
    got = _part(root, q)
    if not got:
        return {"ok": False, "error": "No such part"}
    e, st, lf, rf = got
    left, right = FM.read_side(lf), FM.read_side(rf)
    rows = FM.align(left, right)
    env = S.tool_env(root)
    lh, rh = render_side(root, lf, env), render_side(root, rf, env)
    lc, rc = _comment_ids(left), _comment_ids(right)
    out = []
    for r in rows:
        out.append({"id": r.id, "kind": r.kind, "missing": r.missing,
                    "left": _side_json(r.left, lh, lc), "right": _side_json(r.right, rh, rc)})
    miss = {"left": sum(1 for r in rows if r.missing == "left"), "right": sum(1 for r in rows if r.missing == "right")}
    s = FM.status(root, e.target)
    if (q.get("raw") or [""])[0] == "1":
        SV.seen(lf, left.text(), sig(lf))
        SV.seen(rf, right.text(), sig(rf))
    return {"ok": True, "part": stem, "target": e.target, "title": FM.part_title(root, e),
            "own_title": e.extra.get("title") or right.meta.get("title") or left.meta.get("title") or "",
            "rows": out, "missing": miss, "progress": {"paras": s["paras"], "left": s["filled_left"], "right": s["filled_right"]},
            "names": {"left": st["left-name"], "right": st["right-name"]},
            "editors": {"left": side_who(left.meta, "left"), "right": side_who(right.meta, "right")},
            "me": _me(root),
            "langs": {"left": st["left"], "right": st["right"]},
            "files": {"left": lf.relative_to(root).as_posix(), "right": rf.relative_to(root).as_posix()},
            "sig": {"left": sig(lf), "right": sig(rf)},
            "comm": _comm(root, e.target),
            "raw": {"left": left.text(), "right": right.text()} if (q.get("raw") or [""])[0] == "1" else None}


def _comm(root: Path, part: str) -> dict:
    try:
        import commentary as CM
        return CM.for_part(root, part)
    except Exception:                                      # a commentary that cannot be read never stops the text
        return {}


def block_get(S, v: dict, q: dict) -> dict:
    """One block of one side for the editor: its title and paragraphs, the notes it refers to, citation labels."""
    import richapi as RA
    root = Path(v["path"])
    path, err = _side_path(root, q)
    if not path:
        return {"ok": False, "error": err}
    side = FM.read_side(path)
    bid = (q.get("id") or [""])[0]
    b = side.get(bid)
    if not b:
        return {"ok": False, "error": f"No paragraph {bid} in {path.name}"}
    defs = note_defs(side)
    title, body = FM.split_title(b.text) if b.kind == "p" else ("", b.text)
    refs = re.findall(r"\[\^([^\]\s]+)\]", b.text)
    notes = {k: {"md": _def_body(defs[k][2])} for k in refs if k in defs}
    keys = RA.cite_keys(b.text, *[n["md"] for n in notes.values()])
    return {"ok": True, "kind": b.kind, "title": title, "paras": FM.paragraphs(body) if b.kind == "p" else [body], "chunks": chunks(b.text),
            "notes": notes, "keys": sorted(set(defs) | set(refs)), "labels": RA.labels_for(root, keys), "sig": sig(path),
            "bsig": SV.seen(_block_key(path, bid), b.text)}


def _side_path(root: Path, form: dict) -> tuple[Path | None, str]:
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    e = entry_for(root, g("part"))
    which = g("side")
    if not e or which not in ("left", "right"):
        return None, "No such part or side"
    lf, rf = FM.part_files(root, e.target)
    return (lf if which == "left" else rf), ""


def save(S, v: dict, form: dict) -> dict:
    """One paragraph (id + text, or id + title + paras as JSON, + notes as JSON) or, with whole=1, the whole side file.
    Refused when the file changed since `sig`."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    path, err = _side_path(root, form)
    if not path:
        return {"ok": False, "error": err}
    with SV.LOCK:
        return _save(root, path, form, g)


CLASH = {"ok": False, "error": "The same words were changed here and elsewhere (another window, or Sync)", "clash": True, "stale": True}


def _save(root: Path, path: Path, form: dict, g) -> dict:
    """Two windows, or Sync, may have changed the file since the page read it: a section is compared with what it was
    when it was opened (bsig), a whole file with what the page had (sig), and both sets of changes are kept.
    Only the same words changed twice stop it, unless mine=1 (safesave.py)."""
    stale = bool(g("sig")) and g("sig") != sig(path)
    merged, bsig = False, ""
    old_error = {"ok": False, "error": "This file changed since the page was loaded (a sync, or another window). Reload to see it.", "stale": True}
    if g("whole") == "1":
        text = g("text").replace("\r\n", "\n")
        if not text.strip():
            return {"ok": False, "error": "The text is empty"}
        mine = new = text if text.endswith("\n") else text + "\n"
        if stale:
            was = SV.base(path, g("sig"))
            if was is None:
                return old_error
            new, merged = SV.merge(was, mine, path.read_text(encoding="utf-8"), g("mine") == "1")
            if new is None:
                return dict(CLASH)
    else:
        if stale and not g("bsig"):
            return old_error
        side = FM.read_side(path)
        bid = g("id")
        b = side.get(bid)
        if not b:
            return {"ok": False, "error": f"No paragraph {bid} in {path.name}"}
        if g("paras"):
            try:
                paras = [p.replace("\r\n", "\n").strip("\n") for p in json.loads(g("paras"))]
            except ValueError:
                return {"ok": False, "error": "bad request"}
            body = "\n\n".join(p for p in paras if p.strip())
            text = FM.join_title(g("title"), body) if b.kind == "p" else body
        else:
            text = g("text").replace("\r\n", "\n")
        if g("bsig") and SV.md5(b.text) != g("bsig"):
            was = SV.base(_block_key(path, bid), g("bsig"))
            if was is None:
                return old_error
            bsig = SV.seen(_block_key(path, bid), text)
            text, merged = SV.merge(was, text, b.text, g("mine") == "1")
            if text is None:
                return dict(CLASH)
            text = text.strip("\n")
        if re.search(r"^:{3,}", text, re.M):
            return {"ok": False, "error": "A line starting with ::: would end the paragraph early; use the Markdown view to change the divs."}
        new = FM.set_block(side, bid, text)
        if g("notes"):
            try:
                new = apply_notes(new, json.loads(g("notes")))
            except ValueError:
                pass
    uid = _put(root, path, new, f"edited {path.name}", 300)
    _forget(root)
    if g("whole") == "1":
        if not merged:
            SV.seen(path, new, sig(path))
            return {"ok": True, "sig": sig(path), "undo": uid}
        return {"ok": True, "sig": SV.seen(path, mine), "undo": uid, "merged": True}      # the page goes on from its own text
    b = FM.read_side(path).get(g("id"))
    return {"ok": True, "sig": sig(path), "undo": uid, "merged": merged,
            "bsig": bsig if merged else SV.seen(_block_key(path, g("id")), b.text if b else "")}


def _block_key(path: Path, bid: str) -> str:
    return f"{path}#{bid}"


# ------------------------------------------------------------------ lining the two sides up
def _paras(body: str) -> tuple[list[str], list[str]]:
    """A section's paragraphs (each with the comment threads after it) and, apart, the notes written inside it."""
    ps = FM.paragraphs(body)
    return [x for x in ps if not NOTE_DEF_RE.match(x)], [x for x in ps if NOTE_DEF_RE.match(x)]


def _split_defs(defs: list[str], moved: list[str]) -> tuple[list[str], list[str]]:
    """(the notes that stay, the notes whose marks are in the moved paragraphs)."""
    keys = set(re.findall(r"\[\^([^\]\s]+)\]", "\n\n".join(moved)))
    go = [d for d in defs if NOTE_DEF_RE.match(d).group(1) in keys]
    return [d for d in defs if d not in go], go


def align_action(S, v: dict, form: dict) -> dict:
    """action = newsec (side, id, at: paragraph index): that paragraph and the ones after it become a new section
    after this one, on that side; moveprev / movenext (side, id): the first paragraph to the end of the section
    before, the last to the start of the next (on that side); insert (id): an empty section after it on both sides;
    join (id): the next section's text into this one, on both sides; delete (id); renumber (id, to)."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    got = _part(root, form)
    if not got:
        return {"ok": False, "error": "No such part"}
    e, st, lf, rf = got
    left, right = FM.read_side(lf), FM.read_side(rf)
    rows = FM.align(left, right)
    ids = [r.id for r in rows]
    act, rid = g("action"), g("id")
    if rid not in ids:
        return {"ok": False, "error": f"No section {rid}"}
    k = ids.index(rid)
    sides = {"left": (left, lf), "right": (right, rf)}

    def body_of(b):
        return FM.split_title(b.text) if b.kind == "p" else ("", b.text)

    done: list[str] = []
    what = {"newsec": f"split section {rid}", "moveprev": f"moved a paragraph of {rid}", "movenext": f"moved a paragraph of {rid}",
            "insert": f"added a section after {rid}", "join": f"joined the section after {rid} to it", "delete": f"deleted section {rid}",
            "renumber": f"renumbered section {rid}"}.get(act, act)

    def write(path, text):
        done.append(_put(root, path, text, f"{what} in {path.name}"))

    undo = lambda: ",".join(x for x in done if x)        # noqa: E731

    if act in ("newsec", "moveprev", "movenext"):
        which = g("side")
        if which not in sides:
            return {"ok": False, "error": "No such side"}
        side, path = sides[which]
        b = side.get(rid)
        if not b or b.kind != "p":
            return {"ok": False, "error": "Only a paragraph section can be split or moved"}
        title, body = body_of(b)
        ps, defs = _paras(body)
        if act == "newsec":
            try:
                at = int(g("at"))
            except ValueError:
                at = 0
            if not 0 < at < len(ps):
                return {"ok": False, "error": "Choose a paragraph after the first"}
            nid = FM.next_id(ids, rid)
            d1, d2 = _split_defs(defs, ps[at:])
            text = FM.set_block(side, rid, FM.join_title(title, "\n\n".join(ps[:at] + d1)))
            text = FM.insert_block(FM.parse_text(text, path), nid, rid, "\n\n".join(ps[at:] + d2))
            write(path, text)
            _forget(root)
            return {"ok": True, "id": nid, "undo": undo()}
        # the neighbour on this side
        mine = [r.id for r in rows if side.get(r.id) and side.get(r.id).kind == "p"]
        j = mine.index(rid)
        nb_id = mine[j - 1] if act == "moveprev" and j > 0 else mine[j + 1] if act == "movenext" and j + 1 < len(mine) else None
        if not nb_id or not ps:
            return {"ok": False, "error": "There is no section " + ("before" if act == "moveprev" else "after") + " this one on this side"}
        nb = side.get(nb_id)
        nt, nbody = body_of(nb)
        nps, ndefs = _paras(nbody)
        if act == "moveprev":
            moved, ps = ps[0], ps[1:]
            nps = nps + [moved]
        else:
            moved, ps = ps[-1], ps[:-1]
            nps = [moved] + nps
        defs, go = _split_defs(defs, [moved])
        text = FM.set_block(side, rid, FM.join_title(title, "\n\n".join(ps + defs)))
        text = FM.set_block(FM.parse_text(text, path), nb_id, FM.join_title(nt, "\n\n".join(nps + ndefs + go)))
        write(path, text)
        _forget(root)
        return {"ok": True, "id": nb_id, "undo": undo()}
    if act == "insert":
        nid = FM.next_id(ids, rid)
        for which, (side, path) in sides.items():
            prev = next((ids[j] for j in range(k, -1, -1) if side.get(ids[j])), None)
            write(path, FM.insert_block(side, nid, prev, ""))
        _forget(root)
        return {"ok": True, "id": nid, "undo": undo()}
    if act == "join":
        if k + 1 >= len(ids):
            return {"ok": False, "error": "This is the last section"}
        nxt = ids[k + 1]
        for which, (side, path) in sides.items():
            a, b = side.get(rid), side.get(nxt)
            if not b:
                continue
            if b.kind != "p" or (a and a.kind != "p"):
                return {"ok": False, "error": "A heading cannot be joined"}
            if a:
                text = FM.set_block(side, rid, (a.text.strip("\n") + "\n\n" + b.text.strip("\n")).strip("\n"))
                text = FM.remove_block(FM.parse_text(text, path), nxt)
            else:
                text = FM.set_id(side, nxt, rid)
            write(path, text)
        _forget(root)
        return {"ok": True, "id": rid, "undo": undo()}
    if act == "delete":
        for which, (side, path) in sides.items():
            b = side.get(rid)
            if b:
                if b and b.text.strip() and g("force") != "1":
                    return {"ok": False, "error": "This section has text; delete it anyway?", "ask": True}
        for which, (side, path) in sides.items():
            if side.get(rid):
                write(path, FM.remove_block(FM.read_side(path), rid))
        _forget(root)
        return {"ok": True, "undo": undo()}
    if act == "renumber":
        to = g("to").strip()
        if not FM.ID_RE.match(to):
            return {"ok": False, "error": "A number may have letters, digits, dots and dashes (1, 1.3, 1.3a, App-1)"}
        if to in ids:
            return {"ok": False, "error": f"{to} is already a section of this part"}
        for which, (side, path) in sides.items():
            if side.get(rid):
                write(path, FM.set_id(side, rid, to))
        n = _relink(root, rid, to, done)
        _forget(root)
        return {"ok": True, "id": to, "links": n, "undo": undo()}
    return {"ok": False, "error": "Unknown action"}


def _relink(root: Path, old: str, new: str, done: list) -> int:
    """Links to a renumbered section in the one-language chapters: [..](#old) -> [..](#new)."""
    n = 0
    for e in FM.read_contents(root):
        if e.kind != "chapter":
            continue
        p = root / e.target
        try:
            t = p.read_text(encoding="utf-8")
        except OSError:
            continue
        t2, c = re.subn(r"\]\(#" + re.escape(old) + r"\)", f"](#{new})", t)
        if c:
            done.append(_put(root, p, t2, f"links to section {old} now to {new} in {p.name}"))
            n += c
    return n


def rename_part(S, v: dict, form: dict) -> dict:
    """The part's title, in both side files' front matter (and in contents.yaml if it names one)."""
    root = Path(v["path"])
    got = _part(root, form)
    if not got:
        return {"ok": False, "error": "No such part"}
    e, st, lf, rf = got
    t = " ".join((form.get("title") or [""])[0].split())
    if not t:
        return {"ok": False, "error": "Give it a title"}
    for p in (lf, rf):
        if not p.exists():
            continue
        s = p.read_text(encoding="utf-8")
        m = FM.FM_RE.match(s)
        q = json.dumps(t, ensure_ascii=False)
        if m:
            head = m.group(1)
            head = re.sub(r"(?m)^title:.*$", f"title: {q}", head) if re.search(r"(?m)^title:", head) else f"title: {q}\n" + head
            s = "---\n" + head + "\n---\n" + s[m.end():]
        else:
            s = f"---\ntitle: {q}\n---\n\n" + s
        _put(root, p, s, f"changed the title in {p.name}")
    if e.extra.get("title"):
        ents = FM.read_contents(root)
        for x in ents:
            if x.kind == "facing" and x.target == e.target:
                x.extra["title"] = t
        _put_contents(root, ents)
    _forget(root)
    return {"ok": True}


# ------------------------------------------------------------------ bringing in a text by its section numbers
def _text_of(root: Path, f: Path) -> tuple[str, str]:
    """A file as Markdown (Word, LibreOffice, RTF through pandoc). -> (markdown, error)."""
    ext = f.suffix.lower()
    if ext in (".md", ".markdown", ".txt"):
        return f.read_text(encoding="utf-8", errors="replace"), ""
    r = subprocess.run(["pandoc", str(f), "-t", "markdown-smart-simple_tables-multiline_tables-grid_tables", "--wrap=none"],
                       capture_output=True, text=True, cwd=root)
    if r.returncode:
        return "", "pandoc could not read it: " + (r.stderr or "").strip()[-200:]
    return r.stdout, ""


def bring(S, v: dict, form: dict) -> dict:
    """A text for one side, matched to the sections by their numbers. f: a file uploaded to build/facing/incoming;
    side; mode: fill (only empty sections and titles) or replace; apply=1 writes, else only says what would happen.
    A table with a column of numbers gives each section's title (or its text, when the cells are long)."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    got = _part(root, form)
    if not got:
        return {"ok": False, "error": "No such part"}
    e, st, lf, rf = got
    which = g("side")
    if which not in ("left", "right"):
        return {"ok": False, "error": "Choose a side"}
    f = incoming(root) / Path(g("f")).name
    if not f.exists():
        return {"ok": False, "error": "The file is gone; choose it again"}
    md, err = _text_of(root, f)
    if err:
        return {"ok": False, "error": err}
    path = lf if which == "left" else rf
    side = FM.read_side(path)
    rows = FM.align(FM.read_side(lf), FM.read_side(rf))
    order = [r.id for r in rows]
    tab, col = FM.sections_from_table(md, [st[f"{which}-name"], st[which]])
    as_titles = False
    if tab:
        avg = sum(len(x["text"]) for x in tab) / len(tab)
        as_titles = avg < 140
        secs = [{"id": x["id"], "title": x["text"] if as_titles else "", "body": "" if as_titles else x["text"]} for x in tab]
    else:
        secs = [s for s in FM.sections_from_markdown(md) if s["id"]]
    if not secs:
        return {"ok": False, "error": "No numbered sections found: the text needs a number at the start of each section "
                                      "(1. … or **1. Title** …), or a table with a column of numbers."}
    replace = g("mode") == "replace"
    filled = added = kept = titled = 0
    text = side.text()
    last = None
    for s in secs:
        cur = FM.parse_text(text, path)
        b = cur.get(s["id"])
        if b and b.kind == "h":
            if s["title"] or s["body"]:
                if replace or not b.text.strip() or b.text.strip() == "…":
                    text = FM.set_block(cur, s["id"], s["title"] or s["body"])
                    filled += 1
                else:
                    kept += 1
            last = s["id"]
            continue
        if b:
            t0, body0 = FM.split_title(b.text)
            t1 = t0 if (t0 and not replace) or not s["title"] else s["title"]
            if s["title"] and t1 == s["title"] and t0 != s["title"]:
                titled += 1
            if s["body"] and (replace or not body0.strip()):
                body1 = s["body"]
                filled += 1
            else:
                body1 = body0
                if s["body"]:
                    kept += 1
            new = FM.join_title(t1, body1)
            if new != b.text.strip("\n"):
                text = FM.set_block(cur, s["id"], new)
        else:
            # after the section before it on this side: by the book's order, else by the text's own order
            prev = None
            if s["id"] in order:
                for x in order[:order.index(s["id"])]:
                    if cur.get(x):
                        prev = x
            elif last and cur.get(last):
                prev = last
            elif cur.blocks:
                prev = cur.blocks[-1].id
            text = FM.insert_block(cur, s["id"], prev, FM.join_title(s["title"], s["body"]))
            added += 1
        last = s["id"]
    nothere = [x for x in order if FM.read_side(path).get(x) and x not in {s["id"] for s in secs}]
    res = {"ok": True, "sections": len(secs), "filled": filled, "added": added, "kept": kept, "titled": titled,
           "as": "titles" if as_titles else "text", "column": col, "unmatched": len(nothere), "file": f.name}
    if g("apply") == "1":
        res["undo"] = _put(root, path, text, f"brought in {f.name}")
        _forget(root)
        res["applied"] = True
    return res


def resection(S, v: dict, form: dict) -> dict:
    """Number one side from the section numbers in its own text ("**1. On faith**", "2. …"): each number begins a
    section with that id, the bold words after it are its title, unnumbered paragraphs join the section before.
    Refused while the other side has text (its numbers would no longer match) unless force=1."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    got = _part(root, form)
    if not got:
        return {"ok": False, "error": "No such part"}
    e, st, lf, rf = got
    which = g("side")
    if which not in ("left", "right"):
        return {"ok": False, "error": "Choose a side"}
    path, opath = (lf, rf) if which == "left" else (rf, lf)
    side, other = FM.read_side(path), FM.read_side(opath)
    if any(b.text.strip() for b in other.blocks) and g("force") != "1":
        return {"ok": False, "ask": True, "error": f"The {st[('right' if which == 'left' else 'left') + '-name']} side has text: "
                                                   "its paragraphs are numbered the old way and will no longer pair up. Go on anyway?"}
    joined = "\n\n".join(b.text for b in side.blocks if b.kind == "p" and b.text.strip())
    secs = FM.sections_from_markdown(joined)
    if not secs:
        return {"ok": False, "error": "No section numbers found at the start of the paragraphs (1. …, **1. Title** …)"}
    head = side.lines[:side.blocks[0].start] if side.blocks else list(side.lines)
    tail = side.lines[max(b.end for b in side.blocks):] if side.blocks else []
    body, n = [], 0
    for s in secs:
        sid = s["id"] or "0"
        body += ["", f"::: {{#{sid}}}"] + FM.join_title(s["title"], s["body"]).split("\n") + [":::"]
        n += 1
    while head and not head[-1].strip():
        head.pop()
    text = "\n".join(head + body + ([""] + tail if tail and any(x.strip() for x in tail) else [])) + "\n"
    bak = root / "build" / "facing" / (path.name + ".before-numbering")
    bak.parent.mkdir(parents=True, exist_ok=True)
    bak.write_text(side.text(), encoding="utf-8")
    _put(root, path, text, f"numbered {path.name} from its headings")
    if not any(b.text.strip() for b in other.blocks):     # an empty other side follows the new numbers
        ohead = other.lines[:other.blocks[0].start] if other.blocks else list(other.lines)
        while ohead and not ohead[-1].strip():
            ohead.pop()
        ob = []
        for s in secs:
            ob += ["", f"::: {{#{s['id'] or '0'}}}", ":::"]
        _put(root, opath, "\n".join(ohead + ob) + "\n", f"numbered {opath.name} like the other side")
    _forget(root)
    return {"ok": True, "sections": n, "backup": bak.relative_to(root).as_posix()}


def fill(S, v: dict, form: dict) -> dict:
    """A row missing on one side: action=start adds an empty paragraph there (after the row before it on that side);
    action=untranslated marks the other side's paragraph so the gap is meant; action=translate undoes that."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    e = entry_for(root, g("part"))
    if not e:
        return {"ok": False, "error": "No such part"}
    st = FM.settings(root)
    lf, rf = FM.part_files(root, e.target, st)
    left, right = FM.read_side(lf), FM.read_side(rf)
    rows = FM.align(left, right)
    rid, act, which = g("id"), g("action"), g("side")
    row = next((r for r in rows if r.id == rid), None)
    if not row or which not in ("left", "right"):
        return {"ok": False, "error": "No such row"}
    side, path = (left, lf) if which == "left" else (right, rf)
    other, opath = (right, rf) if which == "left" else (left, lf)
    if act == "start":
        if side.get(rid):
            return {"ok": True}
        prev = None
        for r in rows:
            if r.id == rid:
                break
            if side.get(r.id):
                prev = r.id
        if row.kind == "h":
            ob = other.get(rid)
            lines = list(side.lines)
            at = side.get(prev).end if prev else (side.blocks[0].start if side.blocks else len(lines))
            lines[at:at] = ["", f"{'#' * (ob.level or 1)} … {{#{rid}}}", ""]
            text = "\n".join(lines) + "\n"
        else:
            text = FM.insert_block(side, rid, prev, "")
        _put(root, path, text, f"started section {rid} in {path.name}")
    elif act in ("untranslated", "translate"):
        b = other.get(rid)
        if not b or b.kind != "p":
            return {"ok": False, "error": "Nothing to mark"}
        cls = [c for c in b.classes if c != "untranslated"] + (["untranslated"] if act == "untranslated" else [])
        _put(root, opath, FM.set_classes(other, rid, cls), f"section {rid}: {'left untranslated' if act == 'untranslated' else 'to be translated'}")
    else:
        return {"ok": False, "error": "Unknown action"}
    _forget(root)
    return {"ok": True}


def _put(root: Path, path: Path, text: str, action: str, coalesce: float = 0) -> str:
    """Write a file of the text so that it can be taken back (Saved versions, ⌘Z's toast): undo.py. -> the change's id."""
    path.parent.mkdir(parents=True, exist_ok=True)
    return UN.write(root, path, text.encode("utf-8"), action, path.name[:-3], coalesce)


def _put_contents(root: Path, entries: list) -> None:
    _put(root, FM.contents_file(root), FM.dump_contents(entries), "changed the contents")


def _forget(root: Path) -> None:
    try:
        import shell as SH
        for k in [k for k in SH._CACHE if k.split("\n")[0] == str(root)]:       # one per person on the web
            SH._CACHE.pop(k, None)
    except Exception:                                      # noqa: BLE001
        pass


def sidebar(root: Path) -> list[dict]:
    """The book in order for the sidebar: [{kind, id, title, missing}]; chapters by their id, parts by file stem."""
    import issues as IS
    import sections as SEC
    out = []
    for e in FM.read_contents(root):
        if e.kind == "facing":
            s = FM.status(root, e.target)
            out.append({"kind": "facing", "id": e.stem, "title": dashes(FM.part_title(root, e)),
                        "missing": s["missing_left"] + s["missing_right"], "status": s["status"],
                        "comments": sum(IS.open_threads(p) for p in FM.part_files(root, e.target)),
                        "sig": SEC.part_sig(root, e.target)})
        elif e.kind == "chapter":
            out.append({"kind": "chapter", "id": e.chapter_id, "title": "", "target": e.target})
        else:
            out.append({"kind": "generate", "id": e.target, "title": FM.GENERATED.get(e.target, e.target)})
    return out


# ------------------------------------------------------------------ the Text view
CSS = """
html,body{height:100%}main{max-width:none!important;padding:0!important;margin:0}
#fx{display:flex;flex-direction:column;height:100vh}
#bar{display:flex;align-items:center;gap:6px;height:40px;box-sizing:border-box;padding:0 14px;border-bottom:1px solid #E3DED3;background:#FBFAF7;position:relative;min-width:0}#bar #ttl{display:none}#wc{font:12px system-ui;color:#6A7178;white-space:nowrap;margin-right:4px;flex:none}#bar .seg{padding:2px}#bar .seg button{padding:2px 10px;font-size:12.5px}#more{font-size:16px!important;padding:2px 8px!important}#sb svg{vertical-align:-3px}#sb b{font-weight:600;margin-left:3px}
#bar h1{font:600 16px/1.3 -apple-system,system-ui,sans-serif!important;margin:0!important;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;cursor:text;border-radius:5px;padding:1px 4px}
#bar h1:hover{background:#EFEBE2}#bar h1 input{font:inherit;border:1px solid #BFD7E0;border-radius:5px;padding:0 4px;width:22em}
.seg{display:flex;background:#E7E2D6;border-radius:9px;padding:3px;gap:2px;flex:none}.seg button{border:0;background:none;color:#3B434B;font-weight:400;padding:3px 12px;border-radius:7px}
.seg button.on{background:#fff;color:#123E4F;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}
#prog{border-radius:99px;padding:3px 11px;font-size:12.5px;font-weight:600;cursor:pointer;border:1px solid #E3DED3;background:#fff;color:#3B434B;white-space:nowrap;flex:none}
#prog i{font-style:normal;color:#8A9096;font-weight:400}#prog.m{border-color:#E9D28A;background:#FFF4D6;color:#6B4A12}
#bar .sp{flex:1}#menu .mv{display:none}.mdv #menu .mv{display:flex}.mdv #menu .tv{display:none}
#menu{position:absolute;right:16px;top:44px;z-index:20;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 28px rgba(0,0,0,.16);padding:6px;min-width:280px;display:none}
#menu.on{display:block}#menu button{display:block;width:100%;text-align:left;border:0;background:none;color:#23272B;font-weight:400;padding:6px 10px;border-radius:6px;font-size:13.5px}
#menu button:hover{background:#EEF4F6}#menu hr{border:0;border-top:1px solid #EFEBE2;margin:5px 4px}#menu label{display:flex;gap:7px;align-items:center;padding:6px 10px;font-size:13.5px}
#hd,.frow{display:grid;grid-template-columns:var(--cols);gap:0 28px;padding:0 24px}
#hd{padding-top:9px;padding-bottom:7px;border-bottom:1px solid #E3DED3;background:#FBFAF7;align-items:center;font-size:13px;visibility:hidden}
#hd b{font-size:14px}#hd .f{color:#5E656C}#hd .h{display:flex;align-items:baseline;gap:8px;min-width:0}#hd .h .f{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#body{flex:1;display:flex;min-height:0}#main{flex:1;min-width:0;display:flex;flex-direction:column}.mdv #body{display:none}
#rows{flex:1;overflow:auto;padding-bottom:60px}
.frow.flash{animation:fl 1.4s}@keyframes fl{0%,40%{background:#FFF4D6}100%{background:transparent}}
.tb{border:0;background:transparent;font:600 13px system-ui;color:#3B434B;padding:4px 9px;border-radius:6px;cursor:pointer;flex:none;white-space:nowrap}.tb:hover{background:#EFEBE2}.tb[aria-pressed=true]{background:#DCE9EE;color:#123E4F}.mdv #aa,.mdv #sb{display:none}
body.focus #bar,body.focus #side,html.embed #bar,html.embed #side,html.embed #fwc{display:none!important}html.embed #fx{padding-top:8px;box-sizing:border-box}body.focus #main{max-width:1240px;margin:0 auto}body.focus #fx{padding-top:30px;box-sizing:border-box}#fwc{display:none;position:fixed;bottom:12px;left:50%;transform:translateX(-50%);z-index:30;font:12px system-ui;color:#8A9096;background:rgba(250,248,243,.92);padding:2px 10px;border-radius:9px}body.focus #fwc{display:block}#fpop{position:fixed;z-index:65;width:320px;display:none}#fpop.on{display:block}#fpop .card{box-shadow:0 10px 30px rgba(0,0,0,.16);margin:0}#side{position:relative;flex:0 0 var(--rpw,300px);border-left:1px solid #E3DED3;background:#F8F6F1;display:flex;flex-direction:column;min-height:0}.noside #side{display:none}
::highlight(flem){text-decoration:underline dotted #1F5C73 1.5px;text-underline-offset:3px;background-color:rgba(31,92,115,.07)}::highlight(flemon){background-color:rgba(31,92,115,.2)}
.cmn{display:block;margin:5px 0 0 3px;font:600 10.5px system-ui;color:#1F5C73;background:#E3EEF2;border:0;border-radius:5px;padding:1px 5px;cursor:pointer}.cmn:hover{background:#CFE2E9}
.card.lem{border-left:3px solid #1F5C73}.card.lem.on{border-color:#7FA9BA;border-left-color:#1F5C73;box-shadow:0 0 0 3px rgba(31,92,115,.15)}.card.lem .w{font-weight:600;font-family:'GFS Didot','Source Serif 4',Georgia,serif;font-size:14.5px;margin:1px 0 2px}
.card.lem textarea,.card.lem input{width:100%;box-sizing:border-box;font:13px/1.45 system-ui;border:1px solid #C9D9DF;border-radius:6px;padding:5px 7px;margin:4px 0}.card.lem textarea{min-height:90px;resize:vertical}
.card.lnone{border-style:dashed;cursor:default;color:#4A5158}.card.lnone a{cursor:pointer;color:#1F5C73;font-weight:600}.card.lnone .ids{display:flex;flex-wrap:wrap;gap:2px 8px;margin:3px 0 5px}#side,#sl,.card{min-width:0;overflow-wrap:anywhere}
#ledit{position:fixed;z-index:66;background:#fff;border:1px solid #9FC0CC;border-radius:12px;box-shadow:0 16px 40px rgba(0,0,0,.2);padding:12px 14px;font:13px/1.5 system-ui;display:flex;flex-direction:column;gap:6px}
#ledit .hd{display:flex;align-items:center;gap:8px}#ledit .k{font-size:12px;color:#5E656C}#ledit .k b{color:#1F5C73}#ledit .sp{flex:1}#ledit .seg{display:inline-flex;background:#EFEBE2;border-radius:7px;padding:2px}
#ledit .seg button{border:0;background:none;border-radius:5px;padding:2px 10px;font:12px system-ui;color:#3B434B;cursor:pointer}#ledit .seg button.on{background:#fff;color:#123E4F;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}
#ledit .w{font:600 16px/1.4 'GFS Didot','Source Serif 4',Georgia,serif}
#ledit .lb,#ledit .lt{min-height:220px;max-height:60vh;overflow:auto;resize:vertical;border:1px solid #C9D9DF;border-radius:8px;padding:10px 12px;outline:none;box-sizing:border-box;width:100%}
#ledit .lb{font:16px/1.6 'Source Serif 4',Georgia,serif;color:#23272B}#ledit .lb p{margin:0 0 .7em}#ledit .lb:focus,#ledit .lt:focus{border-color:#7FA9BA;box-shadow:0 0 0 3px rgba(31,92,115,.12)}
#ledit .lt{font:13px/1.55 ui-monospace,Menlo,monospace}#ledit .lh .rbar,#ledit .lh .rnote,#ledit .lh .rsrc{display:none!important}#ledit .lh .re{border:0;padding:0;background:none;box-shadow:none}#ledit .lh .rbody.lb{margin:0;background:#fff}#ledit .why{font-size:12px;color:#8A5A12}#ledit .why:empty{display:none}
#ledit .act{display:flex;align-items:center;gap:8px}#ledit .tip{font-size:11.5px;color:#8A9096}#ledit .act button{font:13px system-ui;border:1px solid #D6CFC0;background:#fff;border-radius:7px;padding:4px 12px;cursor:pointer}
#ledit .act button:not(.alt){background:#1F5C73;border-color:#1F5C73;color:#fff;font-weight:600}
#lpeek{position:fixed;z-index:64;width:400px;background:#fff;border:1px solid #C9D9DF;border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.16);padding:10px 12px;font:13px/1.5 system-ui;display:none}#lpeek.on{display:block}
#lpeek .k{font-size:11.5px;color:#5E656C}#lpeek .k b{color:#1F5C73}#lpeek .w{font:600 15px/1.4 'GFS Didot','Source Serif 4',Georgia,serif;margin:2px 0}#lpeek .tx{font:14px/1.55 'Source Serif 4',Georgia,serif;color:#2E3338;max-height:180px;overflow:auto}
#lpeek .act{display:flex;gap:14px;margin-top:6px}#lpeek .act button{border:0;background:none;padding:0;font:600 12px system-ui;color:#1F5C73;cursor:pointer}#lpeek .act .sp{flex:1}
#sf{display:flex;flex-wrap:wrap;gap:4px;padding:10px 12px 8px}#sf button{border:0;border-radius:99px;padding:2px 10px;font:12px system-ui;background:#ECE7DC;color:#3B434B;cursor:pointer}#sf button[aria-pressed=true]{background:#1F5C73;color:#fff;font-weight:600}
#sl{flex:1;overflow:auto;padding:0 12px 12px;display:flex;flex-direction:column;gap:8px}#sl .none{color:#8A9096;font-size:13px;margin:6px 2px}
.sfoot{font-size:12px;color:#5E656C;padding:8px 12px 12px;border-top:1px solid #E3DED3}
.card{background:#fff;border:1px solid #E3DED3;border-radius:10px;padding:8px 10px;font:13px/1.45 system-ui;color:#23272B;cursor:pointer}
.card.note.on{border-color:#1F5C73;box-shadow:0 0 0 3px rgba(31,92,115,.15)}sup.fn.hit,ol.fnl li.hit{background:#DCE9EE;border-radius:3px;box-shadow:0 0 0 3px #DCE9EE}#wire{position:fixed;left:0;top:0;width:100vw;height:100vh;pointer-events:none;z-index:6}.card .lostw{font-size:12px;color:#8A2A1B;background:#FBEDEA;border-radius:6px;padding:4px 7px;margin:2px 0 5px;display:flex;flex-direction:column;align-items:flex-start;gap:2px}.card .lostw .lk{padding:0;color:#1F5C73}.card.cm{background:#FFFDF2;border-color:#EAD9A0}.card.cm.on{border-color:#B8901C;box-shadow:0 0 0 3px rgba(233,210,138,.45)}.card.res{opacity:.65}.card.res.on{opacity:1}.card.new{border-color:#B8901C;cursor:auto}
.card .ch{display:flex;gap:6px;align-items:center;font-size:12px;margin-bottom:3px}.card .k{color:#5E656C}.chip{font-weight:600;border-radius:99px;padding:0 7px}.chip.left{background:#E4ECF0;color:#123E4F}.chip.right{background:#F8E3D3;color:#7A3A12}
.card .on{font-size:12px;color:#8A6A12;margin-bottom:3px}.card .who{display:flex;gap:6px;align-items:baseline}.card .who i{font-style:normal;font-size:11.5px;color:#8A9096}.card .tx{white-space:pre-wrap;margin:1px 0 4px}.card.note .tx{white-space:normal}.card.note .tx p{margin:0}
.card .rp{border-top:1px solid #F0E6C4;padding-top:4px;margin-left:8px}.card .act{display:flex;gap:6px;align-items:center;margin-top:4px}.card .act .sp{flex:1}
.card .lk{border:0;background:none;color:#1F5C73;font:600 12px system-ui;padding:2px 4px;cursor:pointer}.card .lk.bad{color:#A33B0E}.card .who .lk{margin-left:auto;font-weight:400}
.card textarea{width:100%;box-sizing:border-box;font:13px/1.45 system-ui;border:1px solid #CFC8B8;border-radius:6px;padding:5px 7px;min-height:60px;margin-top:4px}
.card .act{flex-wrap:wrap}.card .act button{white-space:nowrap;flex:none}.card .act button:not(.lk){font:12px system-ui;padding:3px 10px}
#ppop{position:fixed;z-index:40;width:340px;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 28px rgba(0,0,0,.16);padding:10px 12px;font:13px/1.45 system-ui;display:none}#ppop.on{display:block}
#ppop .pr+.pr{border-top:1px solid #EFEBE2;margin-top:8px;padding-top:8px}#ppop .pt span{color:#5E656C}#ppop .pi{display:flex;flex-wrap:wrap;gap:3px;margin:5px 0}#ppop .pid{border:1px solid #E3DED3;background:#FBFAF7;border-radius:5px;font:12px ui-monospace,Menlo,monospace;padding:1px 6px;cursor:pointer;color:#1F5C73}#ppop .alt{font-size:12.5px;padding:2px 10px}
#ppop .pi{max-height:154px;overflow-y:auto;overscroll-behavior:contain;gap:4px}#ppop .pid:hover,#ppop .ds:hover{background:#E6F0F3}#ppop .rg{display:inline-flex}#ppop .rg .pid:first-child{border-radius:5px 0 0 5px}#ppop .rg .pid:last-child{border-radius:0 5px 5px 0;border-left:0}#ppop .ds{border-radius:0;border:1px solid #E3DED3;border-left:0;background:#fff;font:12px system-ui;padding:1px 9px;cursor:pointer;color:#5E656C}#ppop .ds[aria-expanded=true]{background:#DCE9EE;color:#123E4F}
#ppop .pm{border-left:2px solid #DCE9EE;padding-left:7px}#ppop .pb{display:flex;gap:6px;margin-top:6px}#ppop .pb button:disabled{opacity:.4;cursor:default}#ppop .pg{display:flex;align-items:center;gap:8px;margin-bottom:9px}#ppop .pg input{width:140px;font:13px system-ui;padding:3px 8px;border:1px solid #D6CFC0;border-radius:7px;background:#FBFAF7}#ppop .pg .er{font-size:12.5px;color:#8A2A1B}
#ctx{position:fixed;z-index:70;display:none;min-width:220px;background:rgba(250,249,246,.98);border:1px solid #D6CFC0;border-radius:9px;box-shadow:0 10px 30px rgba(0,0,0,.18);padding:5px;font:13.5px system-ui;color:#23272B}
#ctx button{display:flex;width:100%;border:0;background:none;text-align:left;padding:4px 10px;border-radius:5px;font:inherit;color:inherit;cursor:default;font-weight:400}#ctx button:hover:not(:disabled){background:#1F5C73;color:#fff}#ctx button:disabled{color:#A9AEB3}
#ctx button span{margin-left:auto;padding-left:18px;color:#8A9096}#ctx button:hover span{color:#DCE9EE}#ctx hr{border:0;border-top:1px solid #E3DED3;margin:4px 6px}#ctx .h{font-size:11.5px;color:#8A9096;padding:3px 10px 1px}
.dov{position:fixed;inset:0;background:rgba(20,24,28,.3);z-index:70;display:flex;align-items:flex-start;justify-content:center;padding-top:8vh}
.dbox{display:flex;flex-direction:column;background:#F7F5F0;border-radius:14px;box-shadow:0 18px 50px rgba(0,0,0,.25);width:min(620px,94vw);overflow:hidden;font:14px system-ui}
.dh{display:flex;align-items:center;gap:10px;padding:16px 20px 12px;background:#fff;border-bottom:1px solid #ECE7DC}.dh h2{margin:0;font:600 18px 'Source Serif 4',Georgia,serif}.dh .sp{flex:1}.xb{border:0;background:none;font-size:20px;color:#6A7178;cursor:pointer;border-radius:6px;padding:2px 8px}
.dbd{flex:1 1 auto;padding:12px 20px;max-height:calc(100vh - 240px);overflow:auto}.dbd h3{font:600 15px Georgia,serif;color:#1F5C73;margin:16px 0 4px}.dbd .mono{font:12px ui-monospace,Menlo,monospace;color:#8A9096;font-weight:400;margin-left:6px}
.fr{display:grid;grid-template-columns:140px 1fr;gap:2px 10px;align-items:center;margin:6px 0}.fl{font-weight:600;font-size:13px;color:#4A4F55}.fr input{font:inherit;border:1px solid #CFC8B8;border-radius:6px;padding:5px 8px}.fr input:disabled{opacity:.5}.fn2{grid-column:2;font-size:12px;color:#7A8088}
.dbd .mini{border:0;background:none;color:#1F5C73;font:13px system-ui;padding:4px 0;cursor:pointer}.dbd textarea.yaml{width:100%;box-sizing:border-box;font:13px/1.5 ui-monospace,Menlo,monospace;min-height:120px;border:1px solid #CFC8B8;border-radius:6px;padding:6px 8px;margin-top:4px}
.dft{margin-top:auto;display:flex;gap:10px;align-items:center;padding:12px 20px;border-top:1px solid #ECE7DC;background:#fff}.dft .sp{flex:1}.dft .err{color:#A33B0E;font-size:13px}
.frow{padding-top:12px;padding-bottom:12px;border-top:1px solid #EFEBE2}
.frow .id{padding-top:3px}.idb{font:600 12px ui-monospace,Menlo,monospace;color:#5E656C;border:0;background:none;padding:2px 4px;border-radius:5px;cursor:pointer}
.idb:hover{background:#EFEBE2;color:#1F5C73}
.c{min-width:0;border-radius:6px;cursor:text;position:relative}.c:not(.open):hover{background:rgba(31,92,115,.035);box-shadow:0 0 0 6px rgba(31,92,115,.035)}
.c p{margin:0 0 .5em}.c p:last-child{margin-bottom:0}.c blockquote{margin:.3em 0 .5em 1.4em}.c .ftitle p{font-weight:600;margin-bottom:.3em}
.L{font:19px/1.6 'GFS Didot','Brill','Source Serif 4',Georgia,serif}.R{font:17px/1.6 'Source Serif 4',Georgia,serif}
.frow.h .c{font-weight:600;font-size:20px}
.ed{font:600 11px/1.3 system-ui;color:#7A5A1E;background:#F6EEDC;border-radius:4px;padding:1px 4px;text-decoration:none;white-space:nowrap;vertical-align:.12em}.ed[data-m]::before{content:attr(data-m)}
.lem:not(.card){text-decoration:underline dotted #7B5BA6 2px;text-underline-offset:4px}.card .lk.rm{color:#9B2C2C}#msg .undo{border:0;background:none;color:inherit;font:inherit;text-decoration:underline;cursor:pointer;padding:0 2px}
sup.fn{font:600 11px system-ui;color:#1F5C73;margin-left:1px}ol.fnl{margin:.5em 0 0;padding-left:1.4em;font:13px/1.45 system-ui;color:#4A5158}ol.fnl p{margin:0}
.cm{margin-top:8px;background:#FFF8DC;border:1px solid #E9D28A;border-radius:9px;padding:6px 10px;font:13px/1.45 system-ui;color:#23272B}.cm b{font-weight:600}.cm i{color:#8A6A12;font-style:normal}
.gap{background:#FFFDF5;border:1px dashed #E9D28A;border-radius:10px;padding:10px 12px;font:13.5px/1.45 system-ui;color:#6B4A12;cursor:auto}
.gap b{display:block;font-size:14px;margin-bottom:2px}.gap .bt{display:flex;gap:8px;margin-top:8px;flex-wrap:wrap}.gap button{font-size:12.5px;padding:3px 10px}
.untr{font:12.5px system-ui;color:#8A9096}.untr button{border:0;background:none;color:#1F5C73;font-weight:400;padding:0 4px;font-size:12.5px}
.empty{color:#A9AEB3;font-style:italic;font-size:15px}
/* the section being edited: the text as it reads, typed into in place */
#fmt{display:flex;align-items:center;min-width:0;flex:0 1 auto;overflow-x:auto;scrollbar-width:none}#fmt::-webkit-scrollbar{display:none}.mdv #fmt{display:none}#fmt.ghost .rbar button{opacity:.35;cursor:default}#fmt.ghost .rbar button:hover{background:none}
#fmt .rbar{display:flex;align-items:center;gap:3px;flex-wrap:nowrap;padding:0;border:0;background:none}
#fmt .rbar button{font:13px system-ui;height:28px;min-width:28px;border:0;background:none;border-radius:6px;cursor:pointer;padding:0 6px;color:#3B434B;white-space:nowrap}
#fmt .rbar button:hover{background:#EFEBE2}#fmt .rbar button.on{background:#DCE9EE;color:#123E4F}#fmt .rbar button:disabled{opacity:.4}#fmt .rbar .sep{width:1px;height:18px;background:#DDD6C6;margin:0 3px}#fmt .rbar .sp{display:none}
.c.open:before{content:'';position:absolute;left:-17px;top:0;bottom:0;width:3px;border-radius:2px;background:#9CC0CD}.R.open:before{background:#E0B48C}.nofmt #fmt{display:none!important}
.fed .re{border:0;background:none;border-radius:0}.fed .re .rnote{border-radius:6px}
.fed .re .rbody{padding:0;min-height:1.6em;max-height:none;overflow:visible;font:inherit;white-space:normal}
@supports (white-space-collapse:preserve-spaces){.fed .re .rbody{white-space-collapse:preserve-spaces;text-wrap-mode:wrap}}
#sf .sp{flex:1}#sf .vw{background:none;color:#5B636B;padding:2px 4px}#sf .vw:hover{color:#1F5C73}
.L{font-size:calc(19px * var(--fz,1))!important}.R{font-size:calc(17px * var(--fz,1))!important}#hd,.frow{width:100%;max-width:var(--maxw,none);margin-left:auto;margin-right:auto;box-sizing:border-box}
body.inshell #more{display:none!important}
.c .v h2,.c .v h3,.c .v h4,.fed .rbody h2,.fed .rbody h3,.fed .rbody h4{font-family:inherit;font-weight:600;line-height:1.3;margin:.9em 0 .4em;color:#1B1F23}.c .v h2,.fed .rbody h2{font-size:1.12em}.c .v h3,.fed .rbody h3{font-size:1.02em}.c .v h4,.fed .rbody h4{font-size:1em;font-style:italic}
.c .v>h2:first-child,.c .v>h3:first-child,.c .v>h4:first-child,.fed .rbody>h2:first-child,.fed .rbody>h3:first-child,.fed .rbody>h4:first-child{margin-top:0}
.fed .rbody p{margin:0 0 .5em}.fed .rbody>p:last-child,.fed .rbody>p:has(+.fnh[style*=none]){margin-bottom:0!important}.fed .rbody blockquote{margin:.3em 0 .5em 1.4em}.fed .rbody blockquote p{margin:0 0 .3em}
.fed .rbody>p:first-child:has(>strong:only-child){margin-bottom:.3em}
.fed .rbody:empty:before{font-style:italic;font-size:15px}
.fed .src{border-radius:4px;cursor:pointer}.fed .src:hover{background:#F6F3EC}.fed .src p{margin:0 0 .5em}.fed .src blockquote{margin:.3em 0 .5em 1.4em}
.fed .src textarea{width:100%;box-sizing:border-box;font:13px/1.55 ui-monospace,Menlo,monospace;border:1px solid #9CC0CD;border-radius:6px;padding:6px 8px;resize:none;margin:0 0 .5em}
.fed .fnh{border-top:1px solid #E3DED3;width:30%;margin:.6em 0 .3em}
.fed .fnote{font:13px/1.45 system-ui;color:#3B434B;padding-left:1.6em;position:relative;margin:0 0 .25em;outline:none}.fed .fnote:before{content:attr(data-num);position:absolute;left:0;font-weight:600;color:#1F5C73}
.fed .fnote.orph{opacity:.45;text-decoration:line-through}.fed .fnote:empty:after{content:'The note…';color:#A9AEB3}
.fed .re .rfn{display:inline;background:none;border:0;border-radius:0;padding:0 1px;margin:0;font:600 .62em system-ui;vertical-align:super;line-height:0;color:#1F5C73;cursor:pointer}.fed .re .rfn.on,.fed .re .rfn:hover{background:#DCE9EE;border-radius:3px}
/* comments: the words, and a bubble in the margin */
::highlight(fcm){background-color:#FFF0B3}::highlight(fcmon){background-color:#FFD95C}
.cmb{position:absolute;left:-26px;width:20px;height:18px;border:0;padding:0;background:none;cursor:pointer;font:600 9px/18px system-ui;color:#6B4A12;text-align:center}
.cmb:before{content:'';position:absolute;inset:0;background:#F2C94C;-webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 20 18'%3E%3Cpath d='M3 1h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H9l-4 4v-4H3a2 2 0 0 1-2-2V3a2 2 0 0 1 2-2z'/%3E%3C/svg%3E") center/contain no-repeat;z-index:-1}
.cmb{z-index:1}.cmb.res:before{background:#C9C2B1}.cmb:hover:before{background:#E0A800}
#cpop{position:fixed;z-index:35;width:320px;background:#FFFDF5;border:1px solid #E9D28A;border-radius:10px;box-shadow:0 10px 28px rgba(0,0,0,.16);padding:10px 12px;font:13px/1.45 system-ui;color:#23282D;display:none}
#cpop.on{display:block}#cpop .who{display:flex;gap:8px;align-items:baseline}#cpop .who i{color:#8A9096;font-style:normal;font-size:12px}#cpop .tag{font-size:11px;background:#EFEBE2;border-radius:99px;padding:0 7px}
#cpop .tx{margin:2px 0 6px;white-space:pre-wrap}#cpop .rp{border-top:1px solid #EFE6C6;padding-top:6px;margin-left:10px}#cpop .on{color:#8A6A12;font-size:12px;margin-top:4px}
/* row menu */
#rmenu{position:fixed;z-index:30;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 28px rgba(0,0,0,.16);padding:6px;min-width:230px;display:none}
#rmenu.on{display:block}#rmenu button{display:block;width:100%;text-align:left;border:0;background:none;color:#23272B;font-weight:400;padding:6px 10px;border-radius:6px;font-size:13.5px}
#rmenu button:hover{background:#EEF4F6}#rmenu .bad{color:#9B2C1F}#rmenu .h{font:600 12px system-ui;color:#5E656C;padding:4px 10px}
/* bring in a text */
#bring{position:fixed;inset:0;background:rgba(20,24,28,.28);z-index:40;display:none;align-items:flex-start;justify-content:center;padding-top:10vh}#bring.on{display:flex}
#bring .bx{background:#fff;border-radius:14px;box-shadow:0 18px 50px rgba(0,0,0,.25);width:min(540px,92vw);padding:18px 20px;font-size:14px}
#bring h2{margin:0 0 6px;font:600 17px system-ui}#bring p{margin:6px 0;color:#4A5158;font-size:13.5px}#bring label{display:flex;gap:8px;align-items:flex-start;margin:6px 0}
#bring .res{background:#F6F3EC;border-radius:8px;padding:8px 10px;margin-top:10px;font-size:13.5px;display:none}#bring .ft{display:flex;gap:8px;justify-content:flex-end;margin-top:14px}
#md{display:none;flex:1;min-height:0;grid-template-columns:1fr 1fr;gap:16px;padding:14px 20px}#md.on{display:grid}
#md .p{display:flex;flex-direction:column;min-height:0;border:1px solid #E3DED3;border-radius:10px;background:#fff;overflow:hidden}
#md .p .t{display:flex;gap:8px;align-items:center;padding:8px 12px;border-bottom:1px solid #E3DED3;background:#F8F6F1;font:13px system-ui}
#md .p .t .sp{flex:1}#md .p .t .n{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;flex:0 1 auto}#md .p .t label,#md .p .t .w{white-space:nowrap;flex:none}#md .sc{flex:1;min-height:0;overflow:auto}#md .sc .mde{border:0;border-radius:0;font-size:13px}#md .sc .mde-hl,#md .sc .mde-ta{padding-top:12px}
#md .p .t label{display:flex;gap:5px;align-items:center;color:#5E656C}
.mirror{position:absolute;visibility:hidden;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:break-word;top:0;left:-9999px}
#msg{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);background:#1B1F23;color:#fff;padding:7px 16px;border-radius:99px;font-size:13.5px;display:none;z-index:50}
.noid .frow,.noid #hd{--cols:minmax(0,1fr) minmax(0,1fr)!important}.noid .id{display:none}
"""

JS = r"""
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];let D=null,OPEN=null;
const msg=t=>{const m=$('#msg');m.textContent=t;m.style.display='block';clearTimeout(msg.t);msg.t=setTimeout(()=>m.style.display='none',3600)};
const post=(u,o)=>fetch(u+'?v='+encodeURIComponent(CFG.v),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:CFG.token,part:CFG.part},o))}).then(r=>r.json());
const other=s=>s==='left'?'right':'left';
async function load(raw){if(OPEN&&!(await OPEN.done()))return;for(const s of ['left','right'])if(!(await mdKeep(s)))return;if(typeof BLK!=='undefined')BLK.clear();const r=await fetch('/facing/data?part='+encodeURIComponent(CFG.part)+'&v='+encodeURIComponent(CFG.v)+(raw?'&raw=1':''));D=await r.json();if(!D.ok){$('#rows').textContent=D.error;return}OPEN=null;draw();if(raw)drawMd()}
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function head(){
 $('#ttl').textContent=document.title=RichEd.dashes(D.title);
 const P=D.progress,pg=$('#prog'),gl=P.paras-P.left,gr=P.paras-P.right;pg.className=(D.missing.left+D.missing.right)?'m':'';
 pg.innerHTML='';pg.append(D.names.left+' ',el('i','',P.left+' / '+P.paras),' · '+D.names.right+' ',el('i','',P.right+' / '+P.paras));
 pg.title=(gl||gr)?'Click: the next section still to do':'Every section has both sides';
 for(const s of ['left','right']){$('#h'+s+' b').textContent=D.names[s];const f=$('#h'+s+' .f');f.textContent=D.editors[s]||'';f.title=D.files[s]}
 $('#hd').style.visibility='visible';$('#sf [data-f=left]').textContent=D.names.left;$('#sf [data-f=right]').textContent=D.names.right;
 $('#m-bring-left').textContent='Bring in the '+D.names.left+' from a file…';$('#m-bring-right').textContent='Bring in the '+D.names.right+' from a file…';
 $('#m-num-left').textContent='Number the '+D.names.left+' from its section headings…';$('#m-num-right').textContent='Number the '+D.names.right+' from its section headings…'}
function draw(){head();const R=$('#rows'),y=R.scrollTop;R.innerHTML='';
 D.rows.forEach(r=>{const row=el('div','frow'+(r.kind==='h'?' h':''));row.id='r-'+r.id;const idc=el('div','id');
  if(r.kind!=='h'){const b=el('button','idb',r.id);b.type='button';b.title='Section '+r.id+': change its number, insert, join, delete';b.onclick=e=>{e.stopPropagation();rowMenu(r,b)};idc.append(b)}
  {const cm=(D.comm||{})[r.id];if(cm&&cm.length){const k=el('button','cmn','C '+cm.length);k.type='button';k.title=cm.length+' commentary note'+(cm.length>1?'s':'')+' on '+r.id;
   k.onclick=e=>{e.stopPropagation();FLT='lem';SEL='l'+r.id+'.0';sideSet(true);sideDraw();const c=$('#sl .card.on');if(c)c.scrollIntoView({block:'nearest',behavior:'smooth'})};idc.append(k)}}
  row.append(idc);
  for(const s of ['left','right']){const c=el('div','c '+(s==='left'?'L':'R'));c.lang=D.langs[s];c.dataset.side=s;const x=r[s];
   if(!x){if(r.missing===s){const g=el('div','gap');g.append(el('b','', 'No '+D.names[s]+' for '+r.id+' yet'));
     g.append(el('span','',s==='right'?'The PDF leaves a blank here until it is filled.':'The original is missing here; the translation has this section.'));
     const bt=el('div','bt');const a=el('button','','Start the '+D.names[s]);a.onclick=()=>fill(r.id,s,'start');bt.append(a);
     if(r.kind!=='h'){const u=el('button','alt','Leave untranslated');u.onclick=()=>fill(r.id,s,'untranslated');bt.append(u)}g.append(bt);c.append(g)}
    else{const o=r[other(s)];if(o&&o.untranslated){const u=el('div','untr','Left untranslated');const b=el('button','','Translate after all');b.onclick=()=>fill(r.id,s,'translate');u.append(b);c.append(u)}}
    row.append(c);continue}
   const h=el('div','v');h.innerHTML=x.html||(x.md.trim()?'<p class=empty>(being drawn…)</p>':'<p class=empty>Click to write the '+D.names[s]+'</p>');
   const f=h.firstElementChild;if(x.title&&f&&f.tagName==='P'&&f.children.length===1&&f.firstElementChild.tagName==='STRONG')f.classList.add('ftitlep'),f.style.fontWeight='600';
   c.append(h);
   c.onpointerdown=()=>{if(!c.classList.contains('open'))blockGet(r.id,s)};   // fetched as the button goes down: the box opens at once on the click
   c.onclick=e=>{if(e.target.closest('a,button,.fed')||c.classList.contains('open'))return;if(getSelection().toString())return;edit(r.id,s,c)};
   row.append(c)}
  R.append(row)});
 // footnote numbers run on through each side
 for(const s of ['L','R']){let n=0;$$('#rows .c.'+s).forEach(c=>{const map={};c.querySelectorAll('sup.fn').forEach(x=>{n++;map[x.dataset.n]=n;x.textContent=n});c.querySelectorAll('ol.fnl li').forEach(li=>{const v=map[li.getAttribute('value')];if(v)li.value=v})})}
 R.scrollTop=y;requestAnimationFrame(()=>{paintComments();sideDraw();words();paintLem();if(!draw.went){draw.went=1;const id=AT0;if(id)setTimeout(()=>goRow(id),60);else if(CM0)setTimeout(()=>window.__cmGo(CM0),60)}})}
// the words on each side, beside the progress (the same rule as count_html, which the sidebar uses)
function words(){const n=k=>$$('#rows .c.'+k+' .v').reduce((a,v)=>{const c=v.cloneNode(true);c.querySelectorAll('sup.fn,ol.fnl,.cmb,.empty').forEach(x=>x.remove());return a+(c.textContent.match(/[\p{L}\p{N}][\p{L}\p{N}\p{M}_]*(?:['’][\p{L}\p{N}][\p{L}\p{N}\p{M}_]*)*/gu)||[]).length},0);
 const l=n('L'),r=n('R'),f=x=>x.toLocaleString('en-US');const w=$('#wc');if(w){w.textContent=f(l)+' · '+f(r)+' words';w.title=D.names.left+' '+f(l)+' words, '+D.names.right+' '+f(r)+' words, notes not counted'}const fw=$('#fwc');if(fw)fw.textContent=D.names.left+' '+f(l)+' · '+D.names.right+' '+f(r)+' words'}
// ---- Focus (asked by the window): only the text, Text or Markdown; a comment opens as a pop-up by its words; the words at the bottom
// in a column beside the commentary (?embed=1): only the text, and it follows the commentary's lemma
if(/[?&]embed=1\b/.test(location.search))document.documentElement.classList.add('embed');
addEventListener('message',e=>{if(e.origin===location.origin&&e.data&&e.data.goto)goRow(e.data.goto)});
addEventListener('message',e=>{if(e.origin!==location.origin||!e.data||!('focus' in e.data))return;document.body.classList.toggle('focus',!!e.data.focus);fpopClose();requestAnimationFrame(()=>{if(D){paintComments();wire()}})});
function fpopClose(){const p=$('#fpop');if(p){p.classList.remove('on');p.innerHTML=''}}
function fpopShow(btn,rg){sideDraw();const k=$('#sl .card.on');if(!k)return;let p=$('#fpop');if(!p){p=el('div');p.id='fpop';document.body.append(p)}p.innerHTML='';p.append(k);p.classList.add('on');
 const rs=rg?[...rg.getClientRects()]:[],r=btn.getBoundingClientRect(),a=rs.length?rs[0]:r,z=rs.length?rs[rs.length-1]:r;let top=z.bottom+6;if(top+p.offsetHeight>innerHeight-12)top=Math.max(8,a.top-p.offsetHeight-6);
 p.style.left=Math.max(8,Math.min(innerWidth-336,a.left-20))+'px';p.style.top=top+'px'}
document.addEventListener('mousedown',e=>{if(!e.target.closest('#fpop,.cmb,.ask-ov,.modal,.rmenu'))fpopClose()});
async function fill(id,side,action){const j=await post('/facing/fill',{id,side,action});if(!j.ok){msg(j.error);return}await load();if(action==='start'){const c=document.querySelector('#r-'+CSS.escape(id)+' .c.'+(side==='left'?'L':'R'));if(c)edit(id,side,c)}}
// ---- editing one section in place, as it reads (as in a chapter's Edit view): no boxes; the text is typed into where it
// stands. A bold first paragraph is the section's title. Notes are typed into under the text, numbered as in the book;
// comment threads keep their place. Leaving the section (a click elsewhere, Esc) saves it.
const search=async q=>{const x=await fetch('/read/cite-search?q='+encodeURIComponent(q)+'&v='+encodeURIComponent(CFG.v||''));return ((await x.json()).hits||[]).map(h=>Object.assign(h,h.lib?{adopt:async()=>{const j=await post('/bib/adopt',{key:h.key,lib:h.libpath});return j.ok}}:{}))};
const NOTEDEF=/^\[\^([^\]\s]+)\]:[ \t]*/;
// the note marks in a text, in order; "[^k]:" at the start of a line is a note's own text, not a mark
const refKeys=t=>{const o=[];t.replace(/\[\^([^\]\s]+)\]/g,(m,k,i)=>{if(!(t[i+m.length]===':'&&(i===0||t[i-1]==='\n'))&&!o.includes(k))o.push(k);return m});return o};
const cellOf=(id,side)=>document.querySelector('#r-'+CSS.escape(id)+' .c.'+(side==='left'?'L':'R'));
function notesBefore(c){let n=0;const cls=c.classList.contains('L')?'L':'R';for(const x of $$('#rows .c.'+cls)){if(x===c)break;n+=x.querySelectorAll('sup.fn').length}return n}
const BLK=new Map();   // a section's Markdown, asked for when the pointer goes down on it (kept a few seconds)
function blockGet(id,side,take){const k=side+'|'+id,h=BLK.get(k);if(h&&Date.now()-h.t<8000){if(take)BLK.delete(k);return h.p}
 const p=fetch('/facing/block?part='+encodeURIComponent(CFG.part)+'&side='+side+'&id='+encodeURIComponent(id)+'&v='+encodeURIComponent(CFG.v)).then(r=>r.json());if(!take)BLK.set(k,{p,t:Date.now()});return p}
// one section opening at a time (a click that closes one and opens the next can arrive twice)
let OPENING=null;
async function edit(id,side,c){if(OPENING&&OPENING.id===id&&OPENING.side===side)return;const me={id,side};OPENING=me;try{return await edit0(id,side,c)}finally{if(OPENING===me)OPENING=null}}
async function edit0(id,side,c){
 if(OPEN){if(OPEN.id===id&&OPEN.side===side)return;if(!(await OPEN.done()))return}
 const j=await blockGet(id,side,true);
 if(!j.ok){msg(j.error);return}
 c=cellOf(id,side)||c;const base=notesBefore(c);c.classList.add('open');c.innerHTML='';const host=el('div','fed');c.append(host);
 const ED=RichEd.mount(host,{md:'',labels:j.labels,multi:true,allowNote:false,search,fnLabel:()=>'*'});
 const B=ED.body;B.innerHTML='';B.lang=D.langs[side];B.dataset.ph=j.kind==='h'?'A heading':'Write the '+D.names[side]+' here. A bold first line is the section’s title.';
 const fmt=$('#fmt');fmt.innerHTML='';fmt.classList.remove('ghost');fmt.append(ED.bar);document.body.classList.add('editing');
 const isH=j.kind==='h';
 // the pieces of the text
 const src=(md,what)=>{const w=el('div','src');w.contentEditable='false';w._md=md;
  const draw=()=>{w.innerHTML='';const m=w._md;if(/^>/.test(m)){const q=el('blockquote');m.split('\n').map(l=>l.replace(/^> ?/,'')).join('\n').split(/\n[ \t]*\n/).forEach(par=>{const p=el('p');
     par.split('\n').forEach((ln,i,all)=>{const s=el('span');RichEd.render(s,ln.replace(/\\$|  $/,'').trim(),j.labels,()=>'*');p.append(s);if(i<all.length-1)p.append(el('br'))});q.append(p)});w.append(q)}
   else{const p=el('p');RichEd.render(p,m.replace(/\s*\n\s*/g,' '),j.labels,()=>'*');w.append(p)}};
  draw();w.title='Click to edit this '+(what||'passage')+' as Markdown';
  w.onclick=e=>{if(w.classList.contains('raw'))return;e.stopPropagation();w.classList.add('raw');w.innerHTML='';const t=el('textarea');t.value=w._md;t.spellcheck=true;w.append(t);
   const fit=()=>{t.style.height='auto';t.style.height=(t.scrollHeight+2)+'px'};fit();t.focus();
   t.oninput=()=>{w._md=t.value.replace(/\s+$/,'');fit()};t.onkeydown=e2=>{e2.stopPropagation();if(e2.key==='Escape'||(e2.key==='Enter'&&(e2.metaKey||e2.ctrlKey))){e2.preventDefault();t.blur()}};
   t.onblur=()=>{w.classList.remove('raw');draw()}};return w};
 const toMd=e=>{if(e.classList.contains('src'))return e._md;if(/^H[2-4]$/.test(e.tagName))return '#'.repeat(+e.tagName[1])+' '+ED.mdOf(e).replace(/\s*\n\s*/g,' ').trim();if(e.tagName==='BLOCKQUOTE'){if(e.classList.contains('mq'))return [...e.children].map(p=>ED.mdOf(p).split('\n').map(l=>p.dataset.pf+l).join('\n')).join('\n>\n');return '> '+ED.mdOf(e)}
  return ED.mdOf(e)};
 // a heading line with text right under it (no blank line between): two pieces, put back together the same way
 function blocks(md){const m=/^(#{2,4}[ \t][^\n]*)\n(?![ \t]*\n)([\s\S]+)$/.exec(md);if(m&&!/^#/.test(m[2])){const h=block(m[1]);if(/^H[2-4]$/.test(h.tagName)){h.dataset.tight='1';return [h,block(m[2])]}}return [block(md)]}
 function block(md){let e=null;
  if(/^>/.test(md)&&md.split('\n').every(l=>/^>/.test(l))){
   if(!/\n/.test(md)&&/^> /.test(md)&&RichEd.roundTrips(md.slice(2))){e=el('blockquote');ED.draw(md.slice(2),e)}
   else{const ps=md.split('\n>\n').map(x=>{const L=x.split('\n'),pf=/^> /.test(L[0])?'> ':'>';return L.every(l=>l.startsWith(pf))?{pf,t:L.map(l=>l.slice(pf.length)).join('\n')}:null});
    if(ps.every(x=>x&&x.t&&RichEd.roundTrips(x.t))){e=el('blockquote');e.className='mq';ps.forEach(x=>{const p=el('p');p.dataset.pf=x.pf;ED.draw(x.t,p);e.append(p)})}}}
  else if(HEADRE.test(md)){const m=HEADRE.exec(md);if(RichEd.roundTrips(m[2])){e=el('h'+m[1].length);ED.draw(m[2],e)}}
  else if(RichEd.roundTrips(md)){e=el('p');ED.draw(md,e)}
  if(e&&toMd(e)!==md)e=null;
  return e||src(md,/^>/.test(md)?'quotation':'passage')}
 const cms=[];let prev=null;const orig0=[];
 const inner={};j.chunks.forEach(ch=>{if(ch.kind==='comment'){cms.push({md:ch.md,after:prev});return}const m=NOTEDEF.exec(ch.md);if(m){inner[m[1]]=ch.md.slice(m[0].length).replace(/\n[ \t]+/g,'\n');return}blocks(ch.md).forEach(e=>{B.append(e);prev=e})});
 const ep=()=>{const p=el('p');p.append(el('br'));return p};if(![...B.children].length)B.append(ep());
 // loose text or inline pieces right in the box become a paragraph
 function tidy(){let cur=null;[...B.childNodes].forEach(n=>{const loose=n.nodeType===3?n.textContent.trim()!=='':(n.nodeType===1&&!/^(P|DIV|BLOCKQUOTE|UL|OL|H[1-6]|PRE|TABLE)$/.test(n.tagName)&&!n.classList.contains('fnh')&&!n.classList.contains('fnote')&&!n.classList.contains('src'));
  if(loose){if(!cur){cur=el('p');n.before(cur)}cur.append(n)}else{if(n.nodeType===3)n.remove();cur=null}});
  B.querySelectorAll(':scope>div:not(.fnh):not(.fnote):not(.src)').forEach(d=>{const p=el('p');while(d.firstChild)p.append(d.firstChild);d.replaceWith(p)})}
 // the notes: under the text, typed into like it
 const nh=el('div','fnh');nh.contentEditable='false';B.append(nh);
 const fnote=(k,md)=>{let n;if(!/\n/.test(md)&&RichEd.roundTrips(md)){n=el('div','fnote');ED.draw(md,n)}else{n=src(md,'note');n.classList.add('fnote');n._note=true}n.dataset.key=k;return n};
 const refs=refKeys(j.chunks.map(x=>x.kind==='text'&&!NOTEDEF.test(x.md)?x.md:'').join('\n'));
 refs.forEach(k=>{if(k in inner)B.append(fnote(k,inner[k]));else if(j.notes[k])B.append(fnote(k,j.notes[k].md))});Object.keys(inner).filter(k=>!refs.includes(k)).forEach(k=>B.append(fnote(k,inner[k])));
 const keys=new Set(j.keys);
 function newKey(){const nums=[...keys].map(k=>/^([A-Za-z]*)(\d+)$/.exec(k)).filter(Boolean);const pre=nums.length?nums[nums.length-1][1]:(side==='left'?'a':'n');let n=1;while(keys.has(pre+n))n++;keys.add(pre+n);return pre+n}
 function number(){const num={};let k=base;B.querySelectorAll('.rfn').forEach(x=>{if(!(x.dataset.key in num))num[x.dataset.key]=++k;x.textContent=num[x.dataset.key]});
  B.querySelectorAll('.fnote').forEach(n=>{n.dataset.num=num[n.dataset.key]||'·';n.classList.toggle('orph',!(n.dataset.key in num))});nh.style.display=B.querySelector('.fnote')?'':'none'}
 number();
 // what the section is now
 const textEls=()=>{tidy();return [...B.children].filter(x=>!x.matches('.fnote,.fnh'))};
 function state(){const parts=[];const live=new Set(textEls());cms.filter(x=>!x.after||!live.has(x.after)).forEach(x=>{if(!x.after)parts.push(x.md)});
  let tight=false;textEls().forEach(e=>{const m=toMd(e).replace(/^\s+|\s+$/g,'');if(m){if(tight&&parts.length)parts[parts.length-1]+='\n'+m;else parts.push(m)}tight=!!m&&e.dataset.tight==='1'&&!cms.some(x=>x.after===e);cms.filter(x=>x.after===e).forEach(x=>parts.push(x.md))});
  cms.filter(x=>x.after&&!live.has(x.after)).forEach(x=>parts.push(x.md));
  const notes={};B.querySelectorAll('.fnote').forEach(n=>{notes[n.dataset.key]=(n._note?n._md:ED.mdOf(n)).replace(/^\s+|\s+$/g,'')});
  const own={};Object.keys(notes).forEach(k=>{if(!j.notes[k]){own[k]=notes[k];delete notes[k]}});const used=new Set(refKeys(parts.join('\n')));Object.entries(own).filter(([k])=>used.has(k)).forEach(([k,m])=>parts.push('[^'+k+']: '+m.split('\n').join('\n    ')));  return {text:isH?parts.join(' '):parts.join('\n\n'),notes,used:[...used]}}
 const s0=JSON.stringify(state());
 // the formatting row: Body · Heading ▾ · Quote before the inline tools, Footnote beside Citation. Splitting the section and
 // moving paragraphs are in the right-click menu (OPEN.split / OPEN.moveprev / OPEN.movenext)
 function addNote(){if(isH)return;if(!B.contains(getSelection().anchorNode)){msg('Put the cursor in the text first');return}const k=newKey();ED.insertMd('[^'+k+']');const n=fnote(k,'');B.append(n);number();const later=[...B.querySelectorAll('.fnote')].find(x=>x!==n&&+x.dataset.num>+n.dataset.num);if(later)later.before(n);
  const r=document.createRange();r.selectNodeContents(n);r.collapse(true);const s=getSelection();s.removeAllRanges();s.addRange(r);n.scrollIntoView({block:'nearest'})}
 const caretEl=()=>{const s=getSelection();if(!s.rangeCount||!B.contains(s.anchorNode))return null;let x=s.anchorNode;while(x&&x.parentNode!==B)x=x.parentNode;return x&&x.nodeType===1&&textEls().includes(x)?x:null};
 const isTitle=e=>!!e&&e.tagName==='P'&&textEls()[0]===e&&textEls().length>0&&/^\*\*[\s\S]+\*\*$/.test(toMd(e).trim());
 const unbold=e=>{const b=e.querySelector(':scope>strong');if(b){while(b.firstChild)b.before(b.firstChild);b.remove()}};
 const caretEnd=x=>{const r=document.createRange();r.selectNodeContents(x);r.collapse(false);const s=getSelection();s.removeAllRanges();s.addRange(r)};
 function setBlock(k){const e=caretEl();if(!e||e.classList.contains('src')){msg('Put the cursor in a paragraph first');return}let x=e;
  if(k==='title'){if(textEls()[0]!==e){msg('A section’s title is its first paragraph: put the cursor there');return}
   if(e.tagName!=='P'){x=el('p');while(e.firstChild)x.append(e.firstChild);e.replaceWith(x)}if(!isTitle(x)){const b=el('strong');while(x.firstChild)b.append(x.firstChild);x.append(b)}}
  else if(/^h[2-4]$/.test(k)){if(isTitle(e))unbold(e);if(e.tagName!==k.toUpperCase()){x=el(k);while(e.firstChild)x.append(e.firstChild);if(e.dataset.tight)x.dataset.tight=e.dataset.tight;e.replaceWith(x)}}
  else if(/^H[2-4]$/.test(e.tagName)){x=el(k==='quote'?'blockquote':'p');while(e.firstChild)x.append(e.firstChild);e.replaceWith(x)}
  else if(k==='quote'&&e.tagName!=='BLOCKQUOTE'){if(isTitle(e))unbold(e);x=el('blockquote');while(e.firstChild)x.append(e.firstChild);e.replaceWith(x)}
  else{if(e.tagName==='BLOCKQUOTE'&&!e.classList.contains('mq')){x=el('p');while(e.firstChild)x.append(e.firstChild);e.replaceWith(x)}else if(isTitle(e))unbold(e)}
  caretEnd(x);B.dispatchEvent(new Event('input',{bubbles:true}));blockState()}
 let bBody=null,bHead=null,bQuote=null;
 if(!isH){const blk=(icon,title,fn,caret)=>{const b=ED.button({icon,caret},title,fn);ED.lead.append(b);return b};
  bBody=blk('body','Body text',()=>setBlock('body'));
  bHead=blk('heading','Heading (## ### ####) or the section’s bold title',()=>{const e=caretEl(),t=isTitle(e),hn=e&&/^H[2-4]$/.test(e.tagName)?e.tagName:'';RichEd.popMenu(bHead,[{label:'Body text',on:!!e&&!t&&!hn&&e.tagName==='P',fn:()=>setBlock('body')},null,
   {label:'Heading 2',on:hn==='H2',style:'font-weight:650;font-size:1.12em',fn:()=>setBlock('h2')},{label:'Heading 3',on:hn==='H3',style:'font-weight:650',fn:()=>setBlock('h3')},{label:'Heading 4',on:hn==='H4',style:'font-weight:650;font-style:italic',fn:()=>setBlock('h4')},null,{label:'Bold section title',on:t,style:'font-weight:650',fn:()=>setBlock('title')}])},true);
  bQuote=blk('quote','Block quotation',()=>{const e=caretEl();setBlock(e&&e.tagName==='BLOCKQUOTE'?'body':'quote')});
  ED.lead.append(el('span','sep'));
  const bN=ED.button({icon:'note'},'Footnote (⌥⌘F): one at the cursor',addNote);bN.dataset.fmt='fn';const ci=ED.bar.querySelector('button[data-fmt=cite]');if(ci)ci.before(bN)}
 function blockState(){if(!bBody)return;const e=caretEl(),hn=!!e&&/^H[2-4]$/.test(e.tagName),t=isTitle(e)||hn,q=!!e&&e.tagName==='BLOCKQUOTE';bHead.classList.toggle('on',t);RichEd.headLevel(bHead,hn?+e.tagName[1]:0);bQuote.classList.toggle('on',q);bBody.classList.toggle('on',!!e&&!t&&!q)}
 document.addEventListener('selectionchange',()=>{if(B.isConnected)blockState()});
 const caretIdx=()=>{const s=getSelection();if(!s.rangeCount)return -1;let x=s.anchorNode;while(x&&x.parentNode!==B)x=x.parentNode;const L=textEls();const i=L.indexOf(x);if(i<0)return -1;
  const title=L[0]&&L[0].tagName==='P'&&/^\*\*[\s\S]+\*\*$/.test(toMd(L[0]).trim())&&L.length>1;return i-(title?1:0)};
 const split=async()=>{const at=caretIdx();if(at<1){msg('Put the cursor in a later paragraph: it and the ones after it become the new section');return}act('newsec',{at})};
 // footnote chips lead to their note; numbers follow typing
 B.addEventListener('click',e=>{const f=e.target.closest('.rfn');if(f){e.preventDefault();e.stopPropagation();const n=B.querySelector('.fnote[data-key="'+CSS.escape(f.dataset.key)+'"]');if(n){const r=document.createRange();r.selectNodeContents(n);r.collapse(false);const s=getSelection();s.removeAllRanges();s.addRange(r);n.scrollIntoView({block:'nearest',behavior:'smooth'})}}},true);
 B.addEventListener('input',()=>number());
 B.addEventListener('keydown',e=>{if(e.metaKey&&e.altKey&&e.code==='KeyF'){e.preventDefault();addNote();return}if(e.metaKey&&e.altKey&&e.code==='KeyC'){e.preventDefault();ED.citation();return}
  if(e.key==='Escape'&&!host.querySelector('.rpop')){e.preventDefault();done()}else if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();done()}
  else if(e.key==='Enter'&&isH){e.preventDefault()}});
 // what is typed is saved a moment later, with the section still open; leaving it saves the rest and draws it
 let BS=j.bsig,S0=s0,SAVED=false,DROPS=false,timer=0,sv=null;
 const payload=(st,final,mine)=>{const ns={edited:{},added:[],dropped:[]};Object.entries(st.notes).forEach(([k,m])=>{if(j.notes[k]){if(j.notes[k].md!==m)ns.edited[k]=m}else ns.added.push({key:k,md:m})});
  const gone=Object.keys(j.notes).filter(k=>!st.used.includes(k));DROPS=gone.length>0&&!final;if(final)ns.dropped=gone;return {side,id,text:st.text,notes:JSON.stringify(ns),sig:D.sig[side],bsig:BS,mine:mine||''}};
 async function keep(final){clearTimeout(timer);while(sv)await sv;const st=state(),now=JSON.stringify(st);if(now===S0&&!(final&&DROPS))return true;
  sv=(async()=>{const send=m=>post('/facing/save',payload(st,final,m)).catch(()=>({ok:false,off:true,error:'Not saved: the app did not answer. Your words are still here; it keeps trying.'}));let r=await send('');
   if(!r.ok&&r.clash&&final&&await ask(r.error+'. Keep the words you have here? (The other version stays in Saved versions.)','Keep mine'))r=await send('1');
   if(!r.ok){msg(r.error);if(r.off)timer=setTimeout(()=>keep(false),4000);return false}
   D.sig[side]=r.sig;BS=r.bsig;S0=now;SAVED=true;Object.entries(st.notes).forEach(([k,m])=>{if(j.notes[k])j.notes[k].md=m});return true})();
  const ok=await sv;sv=null;return ok}
 B.addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(()=>keep(false),1200)});
 let busy=null;
 async function done(){if(busy)return busy;busy=(async()=>{const st=state();document.body.classList.remove('editing');ghost();
   if(JSON.stringify(st)===S0&&!DROPS&&!sv){clearTimeout(timer);OPEN=null;if(SAVED)await load();else draw();return true}
   if(!(await keep(true))){document.body.classList.add('editing');$('#fmt').innerHTML='';$('#fmt').classList.remove('ghost');$('#fmt').append(ED.bar);busy=null;return false}
   OPEN=null;msg('Saved');await load();return true})();return busy}
 async function act(a,extra){if(!(await done()))return;const r=await post('/facing/align',Object.assign({action:a,side,id},extra||{}));if(!r.ok){msg(r.error);return}await load();
  const t=document.getElementById('r-'+(r.id||id));if(t)t.scrollIntoView({block:'nearest',behavior:'smooth'});msg(a==='newsec'?'New section '+r.id:'Moved to '+r.id)}
 // the text survives closing the window: whatever was typed goes out as the page leaves
 setTimeout(()=>{if(typeof paintLem==='function')paintLem()},80);
 OPEN={id,side,done,ED,isH,note:addNote,split,moveprev:()=>act('moveprev'),movenext:()=>act('movenext'),keep:()=>keep(false),flush:()=>{const st=state();if(JSON.stringify(st)===S0&&!DROPS)return;const b=new URLSearchParams(Object.assign({token:CFG.token,part:CFG.part},payload(st,true))).toString();
  fetch('/facing/save?v='+encodeURIComponent(CFG.v),{method:'POST',keepalive:b.length<60000,headers:{'Content-Type':'application/x-www-form-urlencoded'},body:b}).catch(()=>{})}};
 // the caret where the click was
 B.focus({preventScroll:true});const at=NEXTAT;NEXTAT=null;let put=false;if(at&&document.caretRangeFromPoint){const r=document.caretRangeFromPoint(at.x,at.y);if(r&&B.contains(r.startContainer)&&!(r.startContainer.parentElement||B).closest('.src')){const s=getSelection();s.removeAllRanges();s.addRange(r);put=true}}
 if(!put){const L=textEls();const last=L[L.length-1];if(last&&!last.classList.contains('src')){const r=document.createRange();r.selectNodeContents(last);r.collapse(false);const s=getSelection();s.removeAllRanges();s.addRange(r)}}}
addEventListener('pagehide',()=>{if(OPEN&&OPEN.flush)OPEN.flush();for(const s of ['left','right'])mdFlush(s)});
// the window asks for this before Sync, a saved version, or another page
window.__flush=async()=>{if(OPEN&&!(await OPEN.keep()))return false;for(const s of ['left','right'])if(!(await mdKeep(s)))return false;return true};
document.addEventListener('mousedown',e=>{if(!OPEN)return;const c=cellOf(OPEN.id,OPEN.side);if(!c||c.contains(e.target)||e.target.closest('.rmenu,#fmt,#bring,#rmenu,#menu,#more,#msg,.bibed,.modal,#bar button,#side,#ppop,#ctx,.dov,.cmb'))return;
 const to=e.target.closest&&e.target.closest('#rows .c');const row=to&&to.closest('.frow');const go=to&&row&&!e.target.closest('a,button')&&to.querySelector('.v')?{id:row.id.slice(2),side:to.dataset.side,x:e.clientX,y:e.clientY}:null;
 if(go){e.preventDefault();blockGet(go.id,go.side)}
 OPEN.done().then(ok=>{if(ok&&go&&!OPEN){const c2=cellOf(go.id,go.side);if(c2){NEXTAT={x:go.x,y:go.y};edit(go.id,go.side,c2)}}})},true);
let NEXTAT=null;
// a button pressed while typing keeps the cursor where it was
document.addEventListener('mousedown',e=>{if(OPEN&&e.target.closest('#bar button,#sf button,.cmb,#ppop button'))e.preventDefault()},true);
// ---- comments, in the text: the words underlined, a bubble in the margin on their line, the thread on a click
function paintComments(){if(window.CSS&&CSS.highlights)CSS.highlights.delete('fcm');const ranges=[];$$('#rows .cmb').forEach(b=>b.remove());
 D.rows.forEach(r=>{for(const s of ['left','right']){const x=r[s];if(!x||!(x.comments||[]).length)continue;const c=cellOf(r.id,s);if(!c||c.classList.contains('open'))continue;const v=c.querySelector('.v');if(!v)continue;
  const used=[];x.comments.forEach(m=>{const rg=findWords(v,m.anchor,m.occ);if(rg&&!m.resolved)ranges.push(rg);
   const cr=c.getBoundingClientRect();let top=8;if(rg){const rr=rg.getClientRects()[0];if(rr)top=rr.top-cr.top}
   while(used.some(u=>Math.abs(u-top)<22))top+=22;used.push(top);
   const b=el('button','cmb'+(m.resolved?' res':''),m.replies?String(m.replies+1):'');b.type='button';b.style.top=top+'px';b.title=m.who+': '+m.text;b.onclick=e=>{e.stopPropagation();SEL='c'+s+m.idx;if(document.body.classList.contains('focus')){fpopShow(b,rg);if(window.CSS&&CSS.highlights&&rg&&window.Highlight)CSS.highlights.set('fcmon',new Highlight(rg));return}sideSet(true);sideDraw();const k=$('#sl .card.on');if(k)k.scrollIntoView({block:'nearest',behavior:'smooth'});if(window.CSS&&CSS.highlights&&rg&&window.Highlight)CSS.highlights.set('fcmon',new Highlight(rg))};c.append(b)})}});
 if(window.CSS&&CSS.highlights&&window.Highlight&&ranges.length)CSS.highlights.set('fcm',new Highlight(...ranges))}
function findWords(root,anchor,occ){if(!anchor)return null;const norm=t=>t.replace(/[‘’]/g,"'").replace(/[“”]/g,'"').replace(/[\s\u00a0]/g,' ').normalize('NFC');
 const nodes=[],tw=document.createTreeWalker(root,NodeFilter.SHOW_TEXT,{acceptNode:n=>n.parentElement.closest('sup.fn,ol.fnl')?NodeFilter.FILTER_REJECT:NodeFilter.FILTER_ACCEPT});let n,all='';
 while((n=tw.nextNode())){nodes.push([n,all.length]);all+=n.nodeValue}
 const hay=norm(all).toLowerCase(),q=norm(anchor.replace(/\[\^[^\]]*\]|\[@[^\]]*\]|[*_]/g,'').split(/\.\.\.|…/)[0]).replace(/ +/g,' ').trim().toLowerCase();if(!q)return null;
 let a=hay.indexOf(q);for(let o=1;o<(occ||1)&&a>=0;o++){const a2=hay.indexOf(q,a+1);if(a2<0)break;a=a2}if(a<0)return null;
 const at=i=>{for(let k=nodes.length-1;k>=0;k--)if(nodes[k][1]<=i)return [nodes[k][0],Math.min(i-nodes[k][1],nodes[k][0].nodeValue.length)];return null};
 const s=at(a),e=at(a+q.length);if(!s||!e)return null;const r=document.createRange();try{r.setStart(s[0],s[1]);r.setEnd(e[0],e[1])}catch(x){return null}return r}
function cardFor(b,m,rg){const p=$('#cpop');p.innerHTML='';(m.thread||[{who:m.who,when:m.when,text:m.text}]).forEach((t,i)=>{const d=el('div',i?'rp':'');const h=el('div','who');h.append(el('b','',t.who),el('i','',t.when||''));if(!i&&m.resolved)h.append(el('span','tag','resolved'));d.append(h,el('div','tx',RichEd.dashes(t.text)));p.append(d)});
 if(m.anchor)p.append(el('div','on','On “'+m.anchor+'”'));
 const rc=b.getBoundingClientRect();p.style.left=Math.min(innerWidth-340,rc.right+6)+'px';p.style.top=Math.max(8,rc.top-4)+'px';p.classList.add('on');
 if(window.CSS&&CSS.highlights&&rg&&window.Highlight)CSS.highlights.set('fcmon',new Highlight(rg))}
document.addEventListener('mousedown',e=>{if(e.target.closest('#side,.cmb'))return;if(window.CSS&&CSS.highlights)CSS.highlights.delete('fcmon');WOFF=true;wire()});
addEventListener('resize',()=>{clearTimeout(paintComments.t);paintComments.t=setTimeout(()=>D&&paintComments(),150)});

// ---- a note card: its note and its number in the text lit up
function noteEls(x){const c=cellOf(x.id,x.side);if(!c)return [];const li=[...c.querySelectorAll('ol.fnl li')].find(l=>l.value==x.n);const sp=[...c.querySelectorAll('sup.fn')].find(s=>s.textContent==String(x.n));return [sp,li].filter(Boolean)}
function noteOff(){$$('.hit').forEach(e=>e.classList.remove('hit'))}
function showNote(x){noteOff();const es=noteEls(x);if(!es.length){goRow(x.id);return}es.forEach(e=>e.classList.add('hit'));(es[0]).scrollIntoView({behavior:'smooth',block:'center'})}
// ---- the chosen card and what it is about, joined by a line (as in Edit): under the words, out past the text, to the card
function wireTarget(){if(!SEL||WOFF)return null;const x=items().find(i=>i.key===SEL);if(!x)return null;
 if(x.t==='lem'){const rg=lemRange(x);return rg?{rects:[...rg.getClientRects()].filter(r=>r.width>0),col:'#1F5C73'}:null}
 if(x.t==='note'){const es=noteEls(x);const li=es.find(e=>e.tagName==='LI')||es[0];return li?{rects:[li.getBoundingClientRect()],col:'#1F5C73'}:null}
 const c=cellOf(x.id,x.side);const v=c&&c.querySelector('.v');const rg=v&&findWords(v,x.m.anchor,x.m.occ);if(!rg)return null;
 return {rects:[...rg.getClientRects()].filter(r=>r.width>0),col:'#C9A227'}}
let WR=0;function wire(){cancelAnimationFrame(WR);WR=requestAnimationFrame(wireNow)}
function wireNow(){let s=document.getElementById('wire');const t=wireTarget();const card=SEL&&$('#sl .card[data-key="'+CSS.escape(SEL)+'"]');
 const off=()=>{if(s)s.innerHTML=''};if(!t||!t.rects.length||!card||document.body.classList.contains('noside')||document.body.classList.contains('focus')){off();return}
 const rows=$('#rows').getBoundingClientRect(),sl=$('#sl').getBoundingClientRect(),r=t.rects[0],cr=card.getBoundingClientRect();
 if(r.bottom<rows.top||r.top>rows.bottom||cr.bottom<sl.top+4||cr.top>sl.bottom-4){off();return}
 if(!s){s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.id='wire';s.setAttribute('aria-hidden','true');document.body.appendChild(s)}
 // the right end of the last line of the words (or of the note's box), at its middle
 const L=t.rects[t.rects.length-1],x0=L.right+(t.col==='#1F5C73'?2:1),y1=L.top+L.height/2,xm=Math.max(x0+10,$('#main').getBoundingClientRect().right-8),x2=cr.left,y2=Math.max(sl.top+8,Math.min(sl.bottom-8,cr.top+Math.min(cr.height/2,28)));
 s.innerHTML='<path d="M'+x0+' '+y1+'H'+xm+'L'+(x2-6)+' '+y2+'H'+x2+'" fill="none" stroke="'+t.col+'" stroke-width="1.4" stroke-opacity=".7"/><circle cx="'+x0+'" cy="'+y1+'" r="2.6" fill="'+t.col+'"/>'}
document.addEventListener('scroll',()=>wire(),true);addEventListener('resize',()=>wire());
// ---- the formatting row when no section is open: the same buttons, greyed out
let GHOST=null;function ghost(){const f=$('#fmt');f.innerHTML='';f.classList.add('ghost');
 if(!GHOST){try{const h=el('div');const G=RichEd.mount(h,{md:'',labels:{},multi:true,allowNote:false,fnLabel:()=>'*'});
   [['body','Body text'],['heading','Heading',1],['quote','Block quotation']].forEach(([i,t,c])=>G.lead.append(G.button({icon:i,caret:!!c},t,()=>{})));G.lead.append(el('span','sep'));
   const ci=G.bar.querySelector('button[data-fmt=cite]');const bN=G.button({icon:'note'},'Footnote',()=>{});if(ci)ci.before(bN);
   GHOST=G.bar.cloneNode(true);GHOST.querySelectorAll('button,select,input').forEach(b=>{b.disabled=true});GHOST.title='Click into a section to edit it'}catch(e){GHOST=el('div','rbar')}}
 f.append(GHOST)}
ghost();
// ---- the section menu (its number)
function rowMenu(r,b){const m=$('#rmenu');m.innerHTML='';const rc=b.getBoundingClientRect();m.style.left=(rc.left)+'px';m.style.top=(rc.bottom+4)+'px';
 const it=(t,f,cls)=>{const x=el('button',cls||'',t);x.type='button';x.onclick=async()=>{m.classList.remove('on');await f()};m.append(x)};
 m.append(el('div','h','Section '+r.id));
 it('Change its number…',async()=>{const to=await askText('New number for section '+r.id+'. It changes on both sides, and links to it in the chapters follow.',r.id,'Change');if(!to||to===r.id)return;const j=await post('/facing/align',{action:'renumber',id:r.id,to});if(!j.ok){msg(j.error);return}await load();msgUndo('Now '+to+(j.links?' ('+j.links+' link'+(j.links>1?'s':'')+' updated)':''),j.undo,'Number changed back')});
 it('Insert an empty section after it',async()=>{const j=await post('/facing/align',{action:'insert',id:r.id});if(!j.ok){msg(j.error);return}await load();msg('Added section '+j.id)});
 it('Join with the next section',async()=>{const j=await post('/facing/align',{action:'join',id:r.id});if(!j.ok){msg(j.error);return}await load();msgUndo('Joined',j.undo,'Two sections again')});
 it('Delete this section',async()=>{let j=await post('/facing/align',{action:'delete',id:r.id});if(!j.ok&&j.ask){if(!(await ask('Section '+r.id+' has text. Delete it on both sides?','Delete')))return;j=await post('/facing/align',{action:'delete',id:r.id,force:'1'})}if(!j.ok){msg(j.error);return}await load();msgUndo('Deleted '+r.id,j.undo,'Section '+r.id+' is back')},'bad');
 m.classList.add('on')}
document.addEventListener('mousedown',e=>{if(!e.target.closest('#rmenu,.idb'))$('#rmenu').classList.remove('on');if(!e.target.closest('#menu,#more'))$('#menu').classList.remove('on')});
// ---- what is still to do on each side: the pill opens a list; "Next" goes to the next one below where you are
const todo=s=>D.rows.filter(x=>x.kind==='p'&&(!x[s]||!x[s].filled)&&!(x[other(s)]&&x[other(s)].untranslated));
// the sections in order, cut into runs of those still to do: [[1.4], [2.1, 2.2, 2.3]]
const runs=(all,L)=>{const S=new Set(L),out=[];let on=false;for(const x of all){if(S.has(x)){if(!on)out.push([]);out[out.length-1].push(x);on=true}else on=false}return out};
// where you are, as a place in that order: the section last gone to until you scroll or click elsewhere, else the one at the top
function placeNow(all){const R=$('#rows');let id=R.dataset.at;
 if(!id&&document.body.classList.contains('mdv')){const y=sc('right').scrollTop+40;for(const m of marks('right'))if(m.y<=y||!id)id=m.id}
 else if(!id){const top=R.getBoundingClientRect().top;const e=$$('#rows>.frow:not(.h)').find(e=>e.getBoundingClientRect().bottom>top+40);id=e&&e.id.slice(2)}
 return Math.max(0,all.indexOf(id))}
function goTop(id){if(document.body.classList.contains('mdv')){$('#rows').dataset.at=id;LEAD=null;for(const s of ['left','right']){const m=marks(s).find(m=>m.id===id);if(m){const b=sc(s);b.scrollTop=SET[s]=Math.min(Math.max(0,Math.round(m.y-8)),b.scrollHeight-b.clientHeight)}}}else goRow(id,'start')}
let ppNav=()=>{};
$('#prog').onclick=e=>{e.stopPropagation();const p=$('#ppop');if(p.classList.toggle('on')===false)return;p.innerHTML='';ppNav=()=>{};if(!D)return;
 const all=D.rows.filter(x=>x.kind==='p').map(x=>x.id),nav=[],go=id=>{goTop(id);ppNav()};
 const chip=(id,c)=>{const a=el('button','pid'+(c||''),id);a.type='button';a.title='Go to '+id;a.onclick=()=>go(id);return a};
 {const f=el('div','pg'),i=el('input'),er=el('span','er');i.type='text';i.placeholder='Go to section…';i.setAttribute('aria-label','Go to a section by its number');i.autocomplete='off';i.spellcheck=false;
  const nz=t=>t.trim().toLowerCase().replace(/^§\s*/,'');
  i.oninput=()=>{er.textContent=''};i.onkeydown=e=>{if(!e.metaKey&&!e.ctrlKey)e.stopPropagation();if(e.key==='Escape'){p.classList.remove('on');$('#prog').focus()}
   if(e.key==='Enter'&&!e.isComposing&&nz(i.value)){const id=all.find(x=>nz(x)===nz(i.value));if(id===undefined)er.textContent='No section '+i.value.trim();else{er.textContent='';go(id);i.select()}}};
  f.append(i,er);p.append(f);if(!OPEN)setTimeout(()=>i.focus(),0)}
 for(const s of ['left','right']){const L=todo(s).map(x=>x.id),r=el('div','pr');const t=el('div','pt');t.append(el('b','',D.names[s]),' ',el('span','',L.length?L.length+' of '+D.progress.paras+' sections still without text':'every section has text'));r.append(t);
  if(L.length){const ids=el('div','pi'),more=el('div','pi pm');more.style.display='none';
   // a run is its first and last number; the dash between them opens the numbers in between
   runs(all,L).forEach(g=>{if(g.length===1){ids.append(chip(g[0]));return}
    const w=el('span','rg');w.append(chip(g[0]));
    if(g.length>2){const d=el('button','ds','–');d.type='button';d.title=(g.length-2)+' more in between: click to pick one';d.setAttribute('aria-label',d.title);d.setAttribute('aria-expanded','false');
     d.onclick=()=>{const was=d.getAttribute('aria-expanded')==='true';ids.querySelectorAll('.ds').forEach(x=>x.setAttribute('aria-expanded','false'));more.innerHTML='';more.style.display=was?'none':'';if(!was){d.setAttribute('aria-expanded','true');g.forEach(x=>more.append(chip(x)));more.scrollTop=0}};w.append(d)}
    w.append(chip(g[g.length-1]));ids.append(w)});
   const bt=el('div','pb'),N=new Set(L),step=(label,find,title)=>{const n=el('button','alt',label);n.type='button';n.title=title;n.onclick=()=>{const x=find();if(x!==undefined)go(x)};nav.push(()=>{n.disabled=find()===undefined});bt.append(n)};
   step('Previous ↑',()=>all.slice(0,placeNow(all)).reverse().find(x=>N.has(x)),'The section without '+D.names[s]+' text above where you are now');
   step('Next ↓',()=>all.slice(placeNow(all)+1).find(x=>N.has(x)),'The next section without '+D.names[s]+' text, below where you are now');
   r.append(ids,more,bt)}p.append(r)}
 ppNav=()=>nav.forEach(f=>f());ppNav();
 const rc=$('#prog').getBoundingClientRect();p.style.left=Math.max(8,Math.min(rc.left,innerWidth-p.offsetWidth-8))+'px';p.style.top=(rc.bottom+6)+'px'};
document.addEventListener('scroll',()=>{if($('#ppop').classList.contains('on')){clearTimeout(ppNav.t);ppNav.t=setTimeout(()=>ppNav(),100)}},{passive:true,capture:true});
// #rows data-at: the section last gone to (the sidebar's list marks it too); scrolling, clicking or typing in the text ends it
['wheel','touchmove','pointerdown','keydown'].forEach(k=>document.addEventListener(k,e=>{if(!(e.target.closest&&e.target.closest('#ppop')))delete $('#rows').dataset.at},{passive:true,capture:true}));
function goRow(id,at){const e=document.getElementById('r-'+id);if(!e)return;$('#rows').dataset.at=id;const far=Math.abs(e.getBoundingClientRect().top)>innerHeight*4;e.scrollIntoView({behavior:far?'auto':'smooth',block:at||(e.offsetHeight>$('#rows').clientHeight*.8?'start':'center')});e.classList.add('flash');setTimeout(()=>e.classList.remove('flash'),1400)}
document.addEventListener('mousedown',e=>{if(!e.target.closest('#ppop,#prog'))$('#ppop').classList.remove('on')});
// ---- the formatting row: shown or hidden (remembered, as in a chapter's Edit view); ⇧⌘T
function aaSet(on){document.body.classList.toggle('nofmt',!on);$('#aa').setAttribute('aria-pressed',on);try{localStorage.setItem('ve-aa',on?'1':'0')}catch(e){}}
aaSet((()=>{try{return localStorage.getItem('ve-aa')!=='0'}catch(e){return true}})());
$('#aa').onclick=()=>aaSet(document.body.classList.contains('nofmt'));
document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.shiftKey&&!e.altKey&&e.code==='KeyT'){e.preventDefault();aaSet(document.body.classList.contains('nofmt'))}});
// ---- the sidebar: notes and comments of this part, both sides
let FLT='all',SEL=null,NEWC=null,WOFF=false;
function sideSet(on){document.body.classList.toggle('noside',!on);$('#sb').setAttribute('aria-pressed',on);try{localStorage.setItem('facing-side',on?'1':'0')}catch(e){}requestAnimationFrame(()=>D&&paintComments())}
sideSet((()=>{try{return localStorage.getItem('facing-side')!=='0'}catch(e){return true}})());
window.veGrip&&veGrip($('#side'),'ve-rpw','left',220,600);
$('#sb').onclick=()=>sideSet(document.body.classList.contains('noside'));
function items(){const out=[];D.rows.forEach(r=>{for(const s of ['left','right']){const x=r[s];if(!x)continue;
  (x.comments||[]).forEach(m=>out.push({t:'cm',side:s,id:r.id,m,key:'c'+s+m.idx}));
  const c=cellOf(r.id,s);if(c&&!c.classList.contains('open'))c.querySelectorAll('ol.fnl li').forEach(li=>out.push({t:'note',side:s,id:r.id,n:li.value,html:li.innerHTML,key:'n'+s+r.id+li.value}))}
  ((D.comm||{})[r.id]||[]).forEach((L,k)=>out.push({t:'lem',side:L.side||'',id:r.id,L,k,key:'l'+r.id+'.'+k}))});return out}
function sideDraw(){const L=$('#sl');if(!L||!D)return;const all=items();const ncm=all.filter(x=>x.t==='cm'&&!x.m.resolved).length;$('#sb').innerHTML=RichEd.icon('comment')+(ncm?'<b>'+ncm+'</b>':'');$('#sb').title='Notes and comments, beside the text'+(ncm?' ('+ncm+' open comment'+(ncm>1?'s':'')+')':'');
 $$('#sf button[data-f]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.f===FLT));L.innerHTML='';
 if(NEWC)L.append(newCard());
 const keep=x=>(vwApply.res||x.t!=='cm'||!x.m.resolved)&&(FLT==='all'||(FLT==='left'||FLT==='right'?x.side===FLT:x.t===FLT));const shown=all.filter(keep);if(NEWL)L.append(newLemCard());
 if(!shown.length&&!NEWC)L.append(el('p','none',FLT==='lem'?'No commentary on this part yet. Select words in the text and right-click → Add commentary note (⌥⌘L).':FLT==='cm'||FLT==='all'?'No comments yet. Select words in the text and right-click → Comment.':'Nothing here.'));
 shown.forEach(x=>L.append(x.t==='cm'?cmCard(x):x.t==='lem'?lemCard(x):noteCard(x)));if(FLT==='lem'&&shown.length)L.append(lemNone());WOFF=false;wire()}
$$('#sf button[data-f]').forEach(b=>b.onclick=()=>{FLT=b.dataset.f;sideDraw()});
// ---- View options, shared with papers and volumes (the window keeps them): resolved comments, text size, line length
function vwGet(){try{return JSON.parse(localStorage.getItem('ve-review')||'{}')||{}}catch(e){return {}}}
function vwApply(o){o=o||vwGet();const r=document.documentElement.style;r.setProperty('--fz',{s:.9,m:1,l:1.1}[o.size]||1);r.setProperty('--maxw',{n:'1040px',m:'1320px',w:'none'}[o.width]||'none');
 const res=o.res==='1';if(res!==vwApply.res){vwApply.res=res;if(D)sideDraw()}}
vwApply.res=vwGet().res==='1';vwApply();
addEventListener('message',e=>{if(e.origin===location.origin&&e.data&&e.data.view)vwApply(e.data.view)});
$('#sfv').onclick=async()=>{const c=await post('/facing/comment',{action:'purge',dry:'1'}).catch(()=>({})),l=(c.left||{}).n||0,r=(c.right||{}).n||0;
 const its=[{label:'Show resolved comments',on:vwApply.res,fn:()=>{const o=vwGet();o.res=vwApply.res?'0':'1';try{localStorage.setItem('ve-review',JSON.stringify(o))}catch(e){}vwApply(o)}},null];
 if(l&&r)its.push({head:'Remove resolved comments'},{label:D.names.left+' only ('+l+')…',fn:()=>purge('left')},{label:D.names.right+' only ('+r+')…',fn:()=>purge('right')},{label:'Both sides ('+(l+r)+')…',fn:()=>purge('both')});
 else its.push({label:'Remove resolved comments…',off:!(l+r),fn:()=>purge(l?'left':'right')});RichEd.popMenu($('#sfv'),its)};
// the resolved threads of one side's file, or of both, taken out in one go; counted again after the open section is saved
async function purge(s){if(OPEN&&!(await OPEN.done()))return;const c=await post('/facing/comment',{action:'purge',dry:'1'});if(!c.ok){msg(c.error);return}
 const n=s==='both'?c.left.n+c.right.n:c[s].n;if(!n){msg('No resolved comments');return}
 if(!(await ask('Remove '+(n===1?'the resolved comment':'the '+n+' resolved comments')+' from '+(s==='both'?'both sides ('+D.names.left+' and '+D.names.right+')':'the '+D.names[s]+' side')+' of this part? Replies go too. Open comments stay.','Remove')))return;
 const j=await post('/facing/comment',{action:'purge',side:s,'sig-left':c.left.sig,'sig-right':c.right.sig});if(!j.ok){msg(j.error);return}
 SEL=null;await load();msgUndo(j.n===1?'Resolved comment removed':j.n+' resolved comments removed',j.undo,'Comments back')}
// in the workspace its ··· (top right, as for papers and volumes) carries this menu: the page's own ⋯ is hidden
try{if(parent!==window&&parent.document.getElementById('moreb'))document.body.classList.add('inshell')}catch(e){}
window.__moreItems=()=>[...$('#menu').children].map(x=>{if(x.tagName==='HR')return null;if(getComputedStyle(x).display==='none')return undefined;
 if(x.tagName==='BUTTON')return x.textContent.trim()?{label:x.textContent.trim(),title:x.title,fn:()=>x.click()}:undefined;
 const cb=x.querySelector('input[type=checkbox]');if(cb)return {label:x.textContent.trim(),on:cb.checked,fn:()=>cb.click()};return undefined}).filter(x=>x!==undefined);
const chip=s=>{const c=el('span','chip '+s,D.names[s]);return c};
function noteCard(x){const d=el('div','card note'+(SEL===x.key?' on':''));d.dataset.key=x.key;const h=el('div','ch');h.append(chip(x.side),el('span','k','Note '+x.n+' · '+x.id));d.append(h);const t=el('div','tx');t.innerHTML=x.html;d.append(t);
 d.onclick=()=>{SEL=SEL===x.key?null:x.key;sideDraw();if(SEL)showNote(x);else noteOff()};return d}
function cmCard(x){const m=x.m,d=el('div','card cm'+(m.resolved?' res':'')+(SEL===x.key?' on':''));d.dataset.key=x.key;
 const h=el('div','ch');h.append(chip(x.side),el('span','k','Comment · '+x.id+(m.resolved?' · resolved':'')));d.append(h);
 if(m.anchor)d.append(el('div','on','on “'+m.anchor+'”'));
 {const home=lostHome(x);if(home!==undefined){d.classList.add('lost');const w=el('div','lostw');w.append(el('span','','These words are no longer in sect. '+x.id+(home?'; they are in sect. '+home+'.':'.')));
  if(home){const mv=el('button','lk','Move the comment to '+home);mv.type='button';mv.onclick=ev=>{ev.stopPropagation();cAct(x,'move',{to:home})};w.append(mv)}d.append(w)}}
 (m.thread||[]).forEach((t,i)=>{const e=el('div',i?'ent rp':'ent');const w=el('div','who');w.append(el('b','',t.who),el('i','',t.when||''));e.append(w);const tx=el('div','tx',RichEd.dashes(t.text));e.append(tx);
  if(SEL===x.key&&t.who===D.me){const ed=el('button','lk','Edit');ed.type='button';ed.onclick=ev=>{ev.stopPropagation();const ta=el('textarea');ta.value=t.text;tx.replaceWith(ta);ed.remove();ta.focus();
   const r=el('div','act');const ok=el('button','','Save'),no=el('button','alt','Cancel');ok.type=no.type='button';r.append(el('span','sp'),no,ok);ta.after(r);
   no.onclick=e2=>{e2.stopPropagation();sideDraw()};ok.onclick=e2=>{e2.stopPropagation();cAct(x,'edit',{entry:i,text:ta.value})};
   ta.onkeydown=e2=>{e2.stopPropagation();if(e2.key==='Enter'&&(e2.metaKey||e2.ctrlKey))ok.click();if(e2.key==='Escape')no.click()}};w.append(ed)}
  d.append(e)});
 if(SEL===x.key){const a=el('div','act');const lk=(t,f,c)=>{const b=el('button','lk'+(c?' '+c:''),t);b.type='button';b.onclick=ev=>{ev.stopPropagation();f()};a.append(b)};
  lk('Reply',()=>{if(d.querySelector('textarea'))return;const ta=el('textarea');ta.placeholder='Reply… (⌘↩ sends)';const r=el('div','act');const ok=el('button','','Send'),no=el('button','alt','Cancel');ok.type=no.type='button';r.append(el('span','sp'),no,ok);a.before(ta,r);ta.focus();
   no.onclick=e2=>{e2.stopPropagation();ta.remove();r.remove()};ok.onclick=e2=>{e2.stopPropagation();cAct(x,'reply',{text:ta.value})};ta.onclick=e2=>e2.stopPropagation();
   ta.onkeydown=e2=>{e2.stopPropagation();if(e2.key==='Enter'&&(e2.metaKey||e2.ctrlKey))ok.click();if(e2.key==='Escape')no.click()}});
  lk(m.resolved?'Reopen':'Resolve',()=>cAct(x,m.resolved?'unresolve':'resolve'));a.append(el('span','sp'));
  lk('Delete',async()=>{if(await ask('Delete this comment and its replies?','Delete'))cAct(x,'delete')},'bad');d.append(a)}
 d.onclick=()=>{SEL=SEL===x.key?null:x.key;noteOff();sideDraw();if(SEL){goRow(x.id);showAnchor(x)}};return d}
// undefined: the words are where the comment is; '' : nowhere on that side; otherwise the section they are in
function lostHome(x){const m=x.m;if(!m.anchor)return undefined;const c=cellOf(x.id,x.side);const v=c&&c.querySelector('.v');if(!v||c.classList.contains('open')||findWords(v,m.anchor,m.occ))return undefined;
 for(const r of D.rows){if(r.id===x.id)continue;const o=cellOf(r.id,x.side);const ov=o&&o.querySelector('.v');if(ov&&findWords(ov,m.anchor,1))return r.id}return ''}
function showAnchor(x){const c=cellOf(x.id,x.side);const v=c&&c.querySelector('.v');const rg=v&&findWords(v,x.m.anchor,x.m.occ);if(window.CSS&&CSS.highlights&&window.Highlight){if(rg)CSS.highlights.set('fcmon',new Highlight(rg));else CSS.highlights.delete('fcmon')}}
async function cAct(x,action,extra){if(OPEN&&!(await OPEN.done()))return;const j=await post('/facing/comment',Object.assign({side:x.side,idx:x.m.idx,sig:x.m.sig,action},extra||{}));
 if(!j.ok){msg(j.error);return}const k=x.key;await load();if(action!=='delete')SEL=k;sideDraw();msg({reply:'Reply added',resolve:'Resolved',unresolve:'Reopened',delete:'Comment deleted',edit:'Comment changed',move:'Comment moved to '+((extra||{}).to||'')}[action])}
// a new comment on the words selected
function selInfo(){const s=getSelection();if(!s.rangeCount||s.isCollapsed)return null;const r=s.getRangeAt(0);let n=r.startContainer;n=n.nodeType===1?n:n.parentElement;const c=n&&n.closest('.c');
 if(!c||!c.contains(r.endContainer))return null;const row=c.closest('.frow');const host=c.querySelector('.v')||c.querySelector('.rbody');if(!host)return null;
 const phrase=s.toString().replace(/\s+/g,' ').trim();if(!phrase)return null;
 const pre=document.createRange();pre.selectNodeContents(host);pre.setEnd(r.startContainer,r.startOffset);
 const skip=e=>e.closest&&e.closest('sup.fn,ol.fnl,.fnote,.rfn,.fnh');const txt=(()=>{let t='';const tw=document.createTreeWalker(host,NodeFilter.SHOW_TEXT,{acceptNode:x=>skip(x.parentElement)?NodeFilter.FILTER_REJECT:NodeFilter.FILTER_ACCEPT});let x;while((x=tw.nextNode())){if(pre.comparePoint(x,0)>=0&&!(x===r.startContainer))break;t+=x===r.startContainer?x.nodeValue.slice(0,r.startOffset):x.nodeValue}return t})();
 const lo=txt.replace(/\s+/g,' ').toLowerCase(),p=phrase.toLowerCase();let occ=1,i=lo.indexOf(p);while(i>=0){occ++;i=lo.indexOf(p,i+1)}
 return {side:c.dataset.side,id:row.id.slice(2),phrase,occ}}
function newComment(){const x=selInfo();if(!x){msg('Select the words the comment is about first');return}NEWC=x;FLT=FLT==='note'?'all':FLT;sideSet(true);sideDraw();setTimeout(()=>{const t=$('#sl .card.new textarea');if(t)t.focus()},0)}
function newCard(){const x=NEWC,d=el('div','card cm new');const h=el('div','ch');h.append(chip(x.side),el('span','k',x.id));d.append(h,el('div','on','on “'+x.phrase+'”'));
 const ta=el('textarea');ta.placeholder='Your comment… (⌘↩ saves)';d.append(ta);const r=el('div','act');const ok=el('button','','Comment'),no=el('button','alt','Cancel');ok.type=no.type='button';r.append(el('span','sp'),no,ok);d.append(r);
 no.onclick=()=>{NEWC=null;sideDraw()};ok.onclick=async()=>{if(!ta.value.trim()){ta.focus();return}if(OPEN&&!(await OPEN.done()))return;const j=await post('/facing/comment',{action:'new',side:x.side,id:x.id,phrase:x.phrase,occ:x.occ,text:ta.value});
  if(!j.ok){msg(j.error);return}NEWC=null;await load();msg('Comment added')};
 ta.onkeydown=e=>{e.stopPropagation();if(e.key==='Enter'&&(e.metaKey||e.ctrlKey))ok.click();if(e.key==='Escape')no.click()};return d}
document.addEventListener('keydown',e=>{if(e.metaKey&&e.altKey&&e.code==='KeyM'){e.preventDefault();newComment()}});

// ---- the commentary: lemmata on this part's sections (commentary.py); their words underlined, a peek on hover,
// cards under the Commentary chip, and a new note from selected words (right-click → Add commentary note, ⌥⌘L)
let NEWL=null,LEMR=[],LPK=null;
const HEADRE=/^(#{2,4})[ \t]+(\S[^\n]*?)[ \t]*$/;
// a section to go to on opening (?at=1.3, from a commentary link or the To do list), read before the address is tidied
const AT0=new URLSearchParams(location.search).get('at')||decodeURIComponent(location.hash.slice(1));
const CM0=new URLSearchParams(location.search).get('cm');
// an "N open comments" clicked (the workspace calls this, or ?cm=1): the panel with this part's comments, the first open one
// chosen and in view; ?cm=left3 names one. false: not in this view, so the page is opened again in the Text view
window.__cmGo=k=>{if(!D||!D.rows||document.body.classList.contains('mdv'))return false;const all=items().filter(x=>x.t==='cm'),x=all.find(x=>x.key==='c'+k)||all.find(x=>!x.m.resolved);
 if(!x){msg('No open comments');return true}
 FLT='cm';SEL=x.key;sideSet(true);sideDraw();const c=$('#sl .card.on');if(c)c.scrollIntoView({block:'nearest'});goRow(x.id);showAnchor(x);return true};
function lemRange(x){const c=cellOf(x.id,x.side||'left');const v=c&&(c.classList.contains('open')?c.querySelector('.fed'):c.querySelector('.v'));if(!v||!x.L.words)return null;
 const parts=x.L.words.split(/\.\.\.|…/).map(t=>t.trim()).filter(Boolean);if(!parts.length)return null;const a=findWords(v,parts[0],1);if(!a)return null;if(parts.length===1)return a;
 const z=findAfter(v,parts[parts.length-1],a);if(!z)return a;const r=document.createRange();r.setStart(a.startContainer,a.startOffset);r.setEnd(z.endContainer,z.endOffset);return r}
function findAfter(v,w,after){for(let o=1;o<20;o++){const r=findWords(v,w,o);if(!r)return null;if(r.compareBoundaryPoints(Range.START_TO_END,after)>=0)return r}return null}
function paintLem(){if(!window.CSS||!CSS.highlights||!window.Highlight)return;CSS.highlights.delete('flem');LEMR=[];
 items().filter(x=>x.t==='lem'&&x.side).forEach(x=>{const rg=lemRange(x);if(rg)LEMR.push({rg,x})});if(LEMR.length)CSS.highlights.set('flem',new Highlight(...LEMR.map(o=>o.rg)));lemOn()}
function lemOn(){if(!window.CSS||!CSS.highlights||!window.Highlight)return;CSS.highlights.delete('flemon');const o=LEMR.find(o=>o.x.key===SEL||(LPK&&o.x.key===LPK.key));if(o)CSS.highlights.set('flemon',new Highlight(o.rg))}
function chOpen(L){const u='/write/'+encodeURIComponent(L.chapter)+'?at='+encodeURIComponent((L.label||'')+' '+L.words);let go=null;try{go=parent.__go}catch(e){}if(typeof go==='function')go(u);else location.href=u}
// removing a note takes its lemma heading and text out of the commentary chapter (one undoable edit)
async function lemRemove(x){const w=x.L.words.length>50?x.L.words.slice(0,49)+'…':x.L.words;
 if(!(await ask('Remove the commentary note on “'+w+'” ('+x.id+')? Its lemma and text come out of the commentary chapter.','Remove')))return false;
 if(OPEN&&!(await OPEN.done()))return false;const j=await post('/commentary/remove',{chapter:x.L.chapter,line:x.L.line,id:x.id});if(!j.ok){msg(j.error);return false}
 SEL=null;lpHide();await load();msgUndo('Commentary note removed',j.undo);return true}
function msgUndo(t,uid,back){msg(t);if(!uid)return;const m=$('#msg'),b=el('button','undo','Undo');b.type='button';b.onclick=async()=>{m.style.display='none';for(const id of uid.split(',')){const k=await post('/undo/act',{id});if(!k.ok){await load();msg(k.error);return}}await load();msg(back||'Commentary note back')};m.append(' ',b);clearTimeout(msg.t);msg.t=setTimeout(()=>m.style.display='none',8000)}
async function lemSave(x,body){if(OPEN&&!(await OPEN.done()))return false;const j=await post('/commentary/save',{chapter:x.L.chapter,line:x.L.line,id:x.id,body});if(!j.ok){msg(j.error);return false}await load();msg('Commentary note saved');return true}
function lemEditor(x,at){lpHide();let p=$('#ledit');if(p)p.remove();p=el('div');p.id='ledit';p.setAttribute('role','dialog');p.setAttribute('aria-label','Commentary note on '+x.id);document.body.append(p);
 const md0=(x.L.body||'').trim();const paras=t=>t.trim()?t.trim().split(/\n[ \t]*\n/):[''];const ok0=paras(md0).every(q=>RichEd.roundTrips(q));let mode=ok0?'text':'md';
 const head=el('div','hd');const k=el('div','k');k.append(el('b','','Commentary'),' · '+x.id);const seg=el('span','seg');const bT=el('button','','Text'),bM=el('button','','Markdown');[bT,bM].forEach(b=>{b.type='button';seg.append(b)});
 head.append(k,el('span','sp'),seg);const w=el('div','w',x.L.words);w.lang=D.langs[x.side||'left'];
 // the editor the text uses (citations as chips, links, languages), without its formatting row: the right-click menu has it
 const host=el('div','lh');const H=RichEd.mount(host,{md:'',labels:Object.assign({},x.L.labels||{}),multi:true,allowNote:false,search});const box=H.body;box.classList.add('lb');box.lang='en';const ta=el('textarea','lt');ta.spellcheck=true;const note=el('div','why');
 const act=el('div','act');const no=el('button','alt','Cancel'),sv=el('button','','Save');no.type=sv.type='button';act.append(el('span','tip','Right-click for bold, italic and more · ⌘↩ saves'),el('span','sp'),no,sv);
 p.append(head,w,host,ta,note,act);
 const toBox=t=>{box.innerHTML='';paras(t).forEach(q=>{const e=el('p');H.draw(q,e);box.append(e)})};
 const fromBox=()=>[...box.children].map(e=>H.mdOf(e).replace(/\s+$/,'')).filter(t=>t.trim()).join('\n\n');
 const cur=()=>mode==='text'?fromBox():ta.value.trim();
 const show=()=>{box.style.display=mode==='text'?'':'none';ta.style.display=mode==='md'?'':'none';bT.classList.toggle('on',mode==='text');bM.classList.toggle('on',mode==='md');(mode==='text'?box:ta).focus()};
 bT.onclick=()=>{if(mode==='text')return;if(!paras(ta.value).every(q=>RichEd.roundTrips(q))){note.textContent='This note uses Markdown the visual editor does not handle, so it stays as Markdown.';return}note.textContent='';toBox(ta.value);mode='text';show()};
 bM.onclick=()=>{if(mode==='md')return;ta.value=fromBox();mode='md';show()};
 if(ok0)toBox(md0);else{ta.value=md0;note.textContent='This note uses Markdown the visual editor does not handle, so it is shown as Markdown.'}
 ta.value=ta.value||md0;
 const close=()=>{p.remove();ctxHide()};no.onclick=close;sv.onclick=async()=>{sv.disabled=true;if(await lemSave(x,cur()))close();else sv.disabled=false};
 p.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();sv.click()}else if(e.altKey&&(e.metaKey||e.ctrlKey)&&e.code==='KeyC'&&mode==='text'){e.preventDefault();H.citation()}else if(e.key==='Escape'){e.preventDefault();close()}});
 box.addEventListener('contextmenu',e=>{if(e.shiftKey)return;e.preventDefault();lemCtx(e,box,H)});
 try{document.execCommand('defaultParagraphSeparator',false,'p')}catch(e){}
 show();const W=Math.min(620,innerWidth-24);p.style.width=W+'px';const r=at||{left:innerWidth/2-W/2,top:120,bottom:120};
 p.style.left=Math.max(12,Math.min(innerWidth-W-12,r.left-10))+'px';let top=r.bottom+6;if(top+p.offsetHeight>innerHeight-12)top=Math.max(12,r.top-p.offsetHeight-6);p.style.top=top+'px';
 if(mode==='text'){const g=document.createRange();g.selectNodeContents(box);g.collapse(false);const s2=getSelection();s2.removeAllRanges();s2.addRange(g)}}
// bold, italic and the rest for the note's editor, from the right-click menu
function lemCtx(e,box,H){CTX.innerHTML='';const sel=getSelection().toString();const add=(label,key,fn,off)=>{const b=el('button','',label);b.type='button';if(key)b.append(el('span','',key));b.disabled=!!off;b.onmousedown=x=>x.preventDefault();b.onmouseenter=subClose;b.onclick=()=>{ctxHide();fn();box.focus()};CTX.append(b)};
 add('Cut','⌘X',()=>document.execCommand('cut'),!sel);add('Copy','⌘C',()=>document.execCommand('copy'),!sel);add('Paste','⌘V',async()=>{try{document.execCommand('insertText',false,await navigator.clipboard.readText())}catch(x){msg('Press ⌘V to paste')}});CTX.append(el('hr'));
 add('Bold','⌘B',()=>document.execCommand('bold'),!sel);add('Italic','⌘I',()=>document.execCommand('italic'),!sel);add('Strikethrough','',()=>document.execCommand('strikeThrough'),!sel);add('Superscript','',()=>document.execCommand('superscript'),!sel);
 CTX.append(el('hr'));add('Citation…','⌥⌘C',()=>H.citation());add('Link…','⌘K',()=>box.dispatchEvent(new KeyboardEvent('keydown',{key:'k',metaKey:true,bubbles:true})));
 const ml=el('button','','Mark language');ml.type='button';ml.append(el('span','','▸'));ml.disabled=!sel;ml.onmousedown=x=>x.preventDefault();CTX.append(ml);
 const mark=c=>{ctxHide();const s=getSelection();if(!s.rangeCount||s.isCollapsed)return;const r=s.getRangeAt(0);if(!box.contains(r.commonAncestorContainer))return;
  if(!c){const n=(r.commonAncestorContainer.nodeType===1?r.commonAncestorContainer:r.commonAncestorContainer.parentElement).closest('.rlang');if(n&&box.contains(n))n.replaceWith(...n.childNodes);return}
  const sp=el('span','rlang');sp.lang=c;sp.dataset.lang=c;sp.dataset.attr='{lang='+c+'}';sp.append(r.extractContents());r.insertNode(sp);box.normalize()};
 const sub=()=>{if(!ml.disabled)RichEd.popMenu(ml,RichEd.langItems([D.langs.left,D.langs.right],'',mark,async()=>{ctxHide();const c=await askText('The language’s code (BCP 47), for example grc, la, he','','Mark');if(c&&/^[A-Za-z]{2,3}(-[A-Za-z0-9]+)*$/.test(c.trim()))mark(c.trim())}),{sub:true})};ml.onmouseenter=sub;ml.onclick=sub;
 CTX.append(el('div','h','⇧-right-click: spelling suggestions'));CTX.style.display='block';const w=CTX.offsetWidth,h=CTX.offsetHeight;CTX.style.left=Math.min(e.clientX,innerWidth-w-8)+'px';CTX.style.top=Math.min(e.clientY,innerHeight-h-8)+'px'}
function lemEdit(host,x,after){const ta=el('textarea');ta.value=x.L.body||'';const r=el('div','act');const ok=el('button','','Save'),no=el('button','alt','Cancel');ok.type=no.type='button';r.append(el('span','sp'),no,ok);
 host.append(ta,r);ta.focus();ta.onclick=e=>e.stopPropagation();ta.onkeydown=e=>{e.stopPropagation();if(e.key==='Enter'&&(e.metaKey||e.ctrlKey))ok.click();if(e.key==='Escape')no.click()};
 no.onclick=e=>{e.stopPropagation();after&&after()};ok.onclick=async e=>{e.stopPropagation();if(await lemSave(x,ta.value))lpHide()}}
function lemCard(x){const L=x.L,d=el('div','card lem'+(SEL===x.key?' on':''));d.dataset.key=x.key;const h=el('div','ch');if(x.side)h.append(chip(x.side));h.append(el('span','k',x.id+' · lemma'+(x.side?'':' · words not found in '+x.id)));d.append(h);
 const w=el('div','w',L.words);w.lang=D.langs[x.side||'left'];d.append(w);
 if(SEL===x.key){const t=el('div','tx',RichEd.dashes(L.plain)||'(no note yet)');d.append(t);const a=el('div','act');const lk=(t2,f)=>{const b=el('button','lk',t2);b.type='button';b.onclick=ev=>{ev.stopPropagation();f()};a.append(b);return b};
  lk('Edit here',()=>{const r=d.getBoundingClientRect();lemEditor(x,{left:r.left-630,top:r.top,bottom:r.top-6})});a.append(el('span','sp'));lk('Remove',()=>lemRemove(x)).classList.add('rm');lk('Open →',()=>chOpen(L)).title='Open in Commentary';d.append(a)}
 else d.append(el('div','tx',RichEd.dashes(L.plain).slice(0,140)+((L.plain||'').length>140?'…':'')));
 d.onclick=()=>{SEL=SEL===x.key?null:x.key;noteOff();sideDraw();lemOn();if(SEL)goRow(x.id)};return d}
function lemNone(){const no=D.rows.filter(r=>r.kind!=='h'&&!((D.comm||{})[r.id]||[]).length).map(r=>r.id);const d=el('div','card lnone');if(!no.length){d.textContent='Every section has a commentary note.';return d}
 d.append(el('div','k','No commentary yet on '+no.length+' section'+(no.length==1?'':'s')+':'));const p=el('div','ids');const order=D.rows.filter(r=>r.kind!=='h').map(r=>r.id);const runs=[];no.forEach(id=>{const k=order.indexOf(id),L=runs[runs.length-1];if(L&&order.indexOf(L[1])===k-1)L[1]=id;else runs.push([id,id])});
 runs.forEach(([a0,a1])=>{const a=el('a','',a0===a1?a0:a0+'–'+a1);a.title='Go to '+a0;a.onclick=()=>goRow(a0);p.append(a)});d.append(p,el('div','k','Select words there and right-click → Add commentary note (⌥⌘L).'));return d}
function newLem(){const x=selInfo();if(!x){msg('Select the words the note is on first');return}NEWL=x;FLT='lem';SEL=null;sideSet(true);sideDraw();setTimeout(()=>{const t=$('#sl .card.new textarea');if(t)t.focus()},0)}
function newLemCard(){const x=NEWL,d=el('div','card lem new');const h=el('div','ch');h.append(chip(x.side),el('span','k','New commentary note · '+x.id));d.append(h);
 const w=el('input');w.value=x.phrase;w.title='The lemma: the words of the text the note is on (A … B for a longer stretch)';const ta=el('textarea');ta.placeholder='The note… (⌘↩ saves)';d.append(w,ta);
 const r=el('div','act');const ok=el('button','','Add to the Commentary'),no=el('button','alt','Cancel');ok.type=no.type='button';r.append(el('span','sp'),no,ok);d.append(r);
 [w,ta].forEach(i=>{i.onclick=e=>e.stopPropagation();i.onkeydown=e=>{e.stopPropagation();if(e.key==='Enter'&&(e.metaKey||e.ctrlKey||i===w)){e.preventDefault();ok.click()}if(e.key==='Escape')no.click()}});
 no.onclick=()=>{NEWL=null;sideDraw()};ok.onclick=async()=>{if(!w.value.trim()){w.focus();return}if(OPEN&&!(await OPEN.done()))return;
  const j=await post('/commentary/add',{id:x.id,words:w.value,body:ta.value});if(!j.ok){msg(j.error);return}NEWL=null;await load();msg('Added to the Commentary')};return d}
document.addEventListener('keydown',e=>{if(e.metaKey&&e.altKey&&e.code==='KeyL'){e.preventDefault();newLem()}});
// a cross-reference at the caret of the open section: anything in the book (xref.js, /xref/targets)
function xrefHere(){if(!OPEN){msg('Click into a section first');return}const O=OPEN,s=getSelection(),R=s.rangeCount?s.getRangeAt(0).cloneRange():null;
 XRef.crossRef($('#fmt'),()=>'',t=>{if(R){const x=getSelection();x.removeAllRanges();x.addRange(R)}O.ED.insertMd(t)},{book:'/xref/targets?v='+encodeURIComponent(CFG.v)})}
document.addEventListener('keydown',e=>{if(e.metaKey&&e.altKey&&e.code==='KeyR'){e.preventDefault();xrefHere()}});
// another edition's page or line begins at the caret: [W 24]{.ed}; the next page is offered from the last one entered
async function edHere(){if(!OPEN)return;const O=OPEN,s=getSelection(),R=s.rangeCount?s.getRangeAt(0).cloneRange():null;if(R)R.collapse(true);
 let last='';try{last=localStorage.getItem('ve-ed')||''}catch(e){}const m=/^(.*?)(\d+)$/.exec(last);
 const v=await askText('Page or line of the edition that begins here. For example: W 24 (page 24), or W 24.5 (its line 5). W is a short name for the edition.',m?m[1]+(+m[2]+(m[1].endsWith('.')?5:1)):'','Add');
 const t=(v||'').replace(/[\[\]{}]/g,'').trim();if(!t||OPEN!==O)return;try{localStorage.setItem('ve-ed',t)}catch(e){}
 if(R){const x=getSelection();x.removeAllRanges();x.addRange(R)}
 // a space after it at the start of a word, none inside one
 let sp='';if(R&&R.startContainer.nodeType===3){const d=R.startContainer.data,k=R.startOffset;if(/\S/.test(d.charAt(k))&&!/[^\s\u200b]/.test(d.charAt(k-1)))sp=' '}
 O.ED.insertMd('['+t+']{.ed}'+sp)}
// the peek: hovering underlined words shows their note; it stays while the pointer is on it
function lpHide(){const p=$('#lpeek');if(p)p.classList.remove('on');LPK=null;lemOn()}
function lpShow(o,ev){let p=$('#lpeek');if(!p){p=el('div');p.id='lpeek';document.body.append(p);p.onmouseleave=()=>{clearTimeout(lpShow.t);lpShow.t=setTimeout(lpHide,250)};p.onmouseenter=()=>clearTimeout(lpShow.t)}
 if(LPK&&LPK.key===o.x.key&&p.classList.contains('on'))return;LPK=o.x;const x=o.x,all=(D.comm||{})[x.id]||[];p.innerHTML='';
 const k=el('div','k');k.append(el('b','','Commentary'),' · '+x.id+(all.length>1?' · '+(x.k+1)+' of '+all.length+' notes on this section':''));const w=el('div','w',x.L.words);w.lang=D.langs[x.side||'left'];
 const t=el('div','tx',RichEd.dashes(x.L.plain)||'(no note yet)');const a=el('div','act');const b=(t2,f)=>{const q=el('button','',t2);q.type='button';q.onclick=ev2=>{ev2.stopPropagation();f()};a.append(q)};
 b('Open in Commentary →',()=>chOpen(x.L));b('Edit here',()=>{const r=p.getBoundingClientRect();lemEditor(x,{left:r.left,top:r.top,bottom:r.top-6})});a.append(el('span','sp'));b('Remove',()=>lemRemove(x));
 p.append(k,w,t,a);p.classList.add('on');const rs=[...o.rg.getClientRects()],z=rs[rs.length-1]||{bottom:ev.clientY,left:ev.clientX},a0=rs[0]||z;
 let top=z.bottom+6;if(top+p.offsetHeight>innerHeight-10)top=Math.max(8,a0.top-p.offsetHeight-6);p.style.top=top+'px';p.style.left=Math.max(8,Math.min(innerWidth-410,a0.left-10))+'px';lemOn()}
document.addEventListener('mousemove',e=>{if(!LEMR.length||e.buttons)return;if(e.target.closest('#lpeek'))return;const inR=e.target.closest('#rows');
 const o=inR&&LEMR.find(o=>[...o.rg.getClientRects()].some(r=>e.clientX>=r.left-1&&e.clientX<=r.right+1&&e.clientY>=r.top-1&&e.clientY<=r.bottom+2));
 clearTimeout(lpShow.t);if(o)lpShow.t=setTimeout(()=>lpShow(o,e),280);else if($('#lpeek.on'))lpShow.t=setTimeout(lpHide,350)});
document.addEventListener('mousedown',e=>{if(!e.target.closest('#lpeek'))lpHide()});
const lemSoon=()=>{clearTimeout(lemSoon.t);lemSoon.t=setTimeout(paintLem,250)};
document.addEventListener('input',e=>{if(e.target.closest&&e.target.closest('#rows'))lemSoon()},true);
document.addEventListener('focusin',e=>{if(e.target.closest&&e.target.closest('#rows'))lemSoon()},true);
// the lemma at the caret (or under the selection), for the right-click menu in an open section
function lemAtCaret(){const s=getSelection();if(!s.rangeCount)return null;const r=s.getRangeAt(0);
 return LEMR.find(o=>{try{return o.rg.compareBoundaryPoints(Range.START_TO_END,r)>=0&&o.rg.compareBoundaryPoints(Range.END_TO_START,r)<=0}catch(e){return false}})||null}
// ---- the right-click menu, as in a chapter's Edit view
const CTX=$('#ctx');const subClose=()=>document.querySelectorAll('.rmenu.sub').forEach(m=>m.close?m.close():m.remove());function ctxHide(){CTX.style.display='none';subClose()}
document.addEventListener('contextmenu',e=>{if(e.shiftKey||!e.target.closest('#rows .c'))return;e.preventDefault();CTX.innerHTML='';
 const sel=getSelection().toString(),ed=OPEN&&e.target.closest('.c.open');const bar=ed&&$('#fmt .rbar');const fb=k=>bar&&[...bar.querySelectorAll('button')].find(b=>b.dataset.fmt===k||b.textContent===k);
 const add=(label,key,fn,off)=>{const b=el('button','',label);b.type='button';if(key)b.append(el('span','',key));b.disabled=!!off;b.onmousedown=x=>x.preventDefault();b.onmouseenter=subClose;b.onclick=()=>{ctxHide();fn()};CTX.append(b)};const hr=()=>CTX.append(el('hr'));
 add('Cut','⌘X',()=>document.execCommand('cut'),!sel||!ed);add('Copy','⌘C',()=>document.execCommand('copy'),!sel);
 add('Paste','⌘V',async()=>{try{const t=await navigator.clipboard.readText();document.execCommand('insertText',false,t)}catch(x){msg('Press ⌘V to paste')}},!ed);hr();
 add('Comment','⌥⌘M',newComment,!sel);add('Add commentary note','⌥⌘L',newLem,!sel);{const o=lemAtCaret();if(o)add('Commentary note on “'+(o.x.L.words.length>28?o.x.L.words.slice(0,26)+'…':o.x.L.words)+'”','',()=>lpShow(o,e))}
 if(ed){const O=OPEN;add('Footnote','⌥⌘F',()=>O.note(),O.isH);add('Citation…','⌥⌘C',()=>O.ED.citation());add('Cross-reference…','⌥⌘R',()=>xrefHere());if(O.side==='left')add('Edition’s page or line…','',()=>edHere());hr();
  add('Bold','⌘B',()=>document.execCommand('bold'),!sel);add('Italic','⌘I',()=>document.execCommand('italic'),!sel);
  const ml=el('button','','Mark language');ml.type='button';ml.append(el('span','','▸'));ml.disabled=!sel&&!O.ED.langAt();ml.onmousedown=x=>x.preventDefault();CTX.append(ml);
  const sub=()=>{if(ml.disabled)return;const cur=O.ED.langAt();RichEd.popMenu(ml,RichEd.langItems([D.langs.left,D.langs.right],cur,c=>{ctxHide();O.ED.markLang(c)},async()=>{ctxHide();const c=await askText('The language’s code (BCP 47), for example grc, la, he, syc, ar, de','','Mark');if(c&&/^[A-Za-z]{2,3}(-[A-Za-z0-9]+)*$/.test(c.trim()))O.ED.markLang(c.trim());else if(c)msg('That is not a language code')}),{sub:true})};
  ml.onmouseenter=sub;ml.onclick=sub;
  if(!O.isH){hr();add('Split section here','',()=>O.split());add('First paragraph to the section before','',()=>O.moveprev());add('Last paragraph to the section after','',()=>O.movenext())}}
 else{hr();add('Edit this section','',()=>{const c=e.target.closest('.c');c&&c.click()})}
 const h=el('div','h','⇧-right-click: spelling suggestions');CTX.append(h);
 CTX.style.display='block';const w=CTX.offsetWidth,ht=CTX.offsetHeight;CTX.style.left=Math.min(e.clientX,innerWidth-w-8)+'px';CTX.style.top=Math.min(e.clientY,innerHeight-ht-8)+'px'});
document.addEventListener('mousedown',e=>{if(!CTX.contains(e.target)&&!e.target.closest('.rmenu'))ctxHide()});document.addEventListener('keydown',e=>{if(e.key==='Escape')ctxHide()});addEventListener('scroll',ctxHide,true);
// ---- the part's details: its title; each file's title and who works on it; each file's front matter as YAML
async function detailsOpen(){if(OPEN&&!(await OPEN.done()))return;const j=await fetch('/facing/details?part='+encodeURIComponent(CFG.part)+'&v='+encodeURIComponent(CFG.v)).then(r=>r.json());if(!j.ok){msg(j.error);return}
 const ov=el('div','dov'),b=el('div','dbox');ov.append(b);document.body.append(ov);if(window.veWin)veWin(b,'part');const close=()=>ov.remove();ov.addEventListener('mousedown',e=>{if(e.target===ov)close()});
 const hd=el('div','dh');hd.append(el('h2','',j.title),el('span','sp'));const x=el('button','xb','×');x.type='button';x.onclick=close;hd.append(x);b.append(hd);
 const bd=el('div','dbd');b.append(bd);const field=(lab,val,ph,note)=>{const r=el('label','fr');r.append(el('span','fl',lab));const i=el('input');i.value=val||'';if(ph)i.placeholder=ph;r.append(i);if(note)r.append(el('span','fn2',note));bd.append(r);return i};
 const T=field('Part title',j.own_title,j.sides.right.title||j.sides.left.title||'','In the contents, the sidebar and the PDF’s running heads. Empty: the English title.');
 const RF=field('Passages',j.refs,'e.g. 1.1–5','Shown before the title, e.g. “1.1–5 Prologue”');const F={};
 let stage=j.stage||'',stages=j.stages;const sr=el('div','fr'),sc=el('div');sr.append(el('span','fl','Stage'),sc);bd.append(sr);
 const sdraw=()=>StageEd.chips(sc,stages,stage,k=>{stage=k;sdraw()},()=>StageEd.open({v:CFG.v,token:CFG.token,onSaved:async(r,moves)=>{stages=r.stages;stage=moves[stage||'stub']||stage;
  const n=await fetch('/facing/details?part='+encodeURIComponent(CFG.part)+'&v='+encodeURIComponent(CFG.v)).then(r=>r.json());if(n.ok){stages=n.stages;for(const s of ['left','right'])j.sides[s].sig=n.sides[s].sig;if(r.moved.includes(CFG.part)){j.stage=stage;load(CFG.view==='md')}}
  sdraw();try{parent.stagesChanged&&parent.stagesChanged()}catch(e){}}}));sdraw();
 for(const s of ['left','right']){const S=j.sides[s];const h3=el('h3','');h3.append(S.name+' ',el('span','mono',S.file));bd.append(h3);
  F[s]={t:field('Title on its pages',S.title,'(the part title)'),w:field(s==='left'?'Edited by':'Translated by',S.who,'nobody named','Saved as “'+S.key+':” in the file’s front matter. Left empty, no name is shown.'),
   o:field(s==='left'?'Edition followed':'Source',S.source,s==='left'?'e.g. Ferrante 2013':'e.g. revised from Hicks (Loeb, 1925)','Saved as “source:”.')};
  const yl=el('button','mini','Edit the front matter as YAML…');yl.type='button';bd.append(yl);const fs=['t','w','o'];
  yl.onclick=async()=>{if(F[s].y){if(F[s].y.value!==S.yaml&&!(await ask('Put away the YAML without its changes?','Put away')))return;F[s].y.remove();F[s].y=null;fs.forEach(k=>F[s][k].disabled=false);yl.textContent='Edit the front matter as YAML…';return}
   const ta=el('textarea','yaml');ta.value=S.yaml;ta.spellcheck=false;yl.before(ta);F[s].y=ta;fs.forEach(k=>F[s][k].disabled=true);yl.textContent='Hide the YAML (back to the fields)';ta.focus()}}
 const ft=el('div','dft');const err=el('span','err');const no=el('button','alt','Cancel'),ok=el('button','','Save');no.type=ok.type='button';ft.append(err,el('span','sp'),no,ok);b.append(ft);no.onclick=close;
 ok.onclick=async()=>{const o={title:T.value};for(const s of ['left','right']){o[s+'-sig']=j.sides[s].sig;if(F[s].y)o[s+'-yaml']=F[s].y.value;else{o[s+'-title']=F[s].t.value;o[s+'-who']=F[s].w.value;o[s+'-source']=F[s].o.value}}o.refs=RF.value;if(stage!==(j.stage||''))o.stage=stage;
  const r=await post('/facing/details-save',o);if(!r.ok){err.textContent=r.error;return}close();await load(CFG.view==='md');msg('Details saved');try{parent.refreshShell&&parent.refreshShell()}catch(e){}};
 setTimeout(()=>T.focus(),0)}
// ---- the title, the More menu
$('#ttl').onclick=()=>{const h=$('#ttl');if(h.querySelector('input'))return;const i=el('input');i.value=D.own_title||D.title;h.innerHTML='';h.append(i);i.focus();i.select();
 const done=async ok=>{if(ok&&i.value.trim()&&i.value.trim()!==(D.own_title||D.title)){const j=await post('/facing/rename',{title:i.value});if(!j.ok)msg(j.error);await load(CFG.view==='md')}else head()};
 i.onkeydown=e=>{if(e.key==='Enter')done(true);if(e.key==='Escape')done(false)};i.onblur=()=>done(true)};
$('#more').onclick=()=>$('#menu').classList.toggle('on');
$('#menu').onclick=e=>{const b=e.target.closest('button');if(!b)return;$('#menu').classList.remove('on');const a=b.id.slice(2);
 if(a==='goline')goLine();else if(a==='details')detailsOpen();else if(a==='wordout')wordOut();else if(a==='wordin')$('#pick').click();else if(a.startsWith('bring-'))bringOpen(a.slice(6));else if(a.startsWith('num-'))numberSide(a.slice(4))};
async function wordOut(){const j=await post('/facing/export',{kind:'docx'});if(j.ok)location.href=j.job;else msg(j.error)}
async function numberSide(s){if(!(await ask('Number the '+D.names[s]+' by the section numbers at the start of its paragraphs (1. …, **1. Title** …)? Each number starts a section, the bold words after it become its title, and paragraphs without a number join the section before. A copy of the file as it is now is kept in build/facing.','Number it')))return;
 let j=await post('/facing/resection',{side:s});if(!j.ok&&j.ask){if(!(await ask(j.error,'Go on')))return;j=await post('/facing/resection',{side:s,force:'1'})}if(!j.ok){msg(j.error);return}await load(CFG.view==='md');msg(j.sections+' sections, numbered from the text')}
$('#ids').onchange=e=>{document.body.classList.toggle('noid',!e.target.checked);localStorage.setItem('facing-ids',e.target.checked?'1':'0')};
if(localStorage.getItem('facing-ids')==='0'){$('#ids').checked=false;document.body.classList.add('noid')}
// ---- bring in a text for one side, matched by section number
let BR=null;
function bringOpen(s){BR={side:s,f:''};const B=$('#bring');B.classList.add('on');if(window.veWin)veWin(B.querySelector('.bx'),'bring',{axis:'x'});$('#bring h2').textContent='Bring in the '+D.names[s]+' from a file';$('#bfile').value='';$('#bres').style.display='none';$('#bgo').disabled=true;$('#bname').textContent=''}
$('#bx').onclick=()=>$('#bring').classList.remove('on');
$('#bpick').onclick=()=>$('#bfile').click();
$('#bfile').onchange=async e=>{const f=e.target.files[0];if(!f)return;$('#bname').textContent=f.name+' …';
 const r=await fetch('/facing/upload?kind=text&part='+encodeURIComponent(CFG.part)+'&name='+encodeURIComponent(f.name)+'&v='+encodeURIComponent(CFG.v),{method:'POST',headers:{'X-Token':CFG.token},body:f}).then(r=>r.json());
 if(!r.ok){$('#bname').textContent=r.error;return}BR.f=r.name;$('#bname').textContent=f.name;check()};
$$('#bring input[name=bmode]').forEach(x=>x.onchange=()=>BR.f&&check());
async function check(){const mode=$('#bring input[name=bmode]:checked').value;const j=await post('/facing/bring',{side:BR.side,f:BR.f,mode});const o=$('#bres');o.style.display='block';
 if(!j.ok){o.textContent=j.error;$('#bgo').disabled=true;return}
 const bits=[j.sections+' numbered '+(j.as==='titles'?'titles':'sections')+' found'+(j.column?' (column “'+j.column+'”)':'')];
 if(j.as==='titles')bits.push(j.titled+' title'+(j.titled==1?'':'s')+' to set');else bits.push(j.filled+' section'+(j.filled==1?'':'s')+' to fill');
 if(j.added)bits.push(j.added+' new section'+(j.added==1?'':'s')+' (numbers the part does not have yet)');if(j.kept)bits.push(j.kept+' left as they are (they already have text)');
 o.textContent=bits.join(' · ')+'.';$('#bgo').disabled=false}
$('#bgo').onclick=async()=>{const mode=$('#bring input[name=bmode]:checked').value;const j=await post('/facing/bring',{side:BR.side,f:BR.f,mode,apply:'1'});if(!j.ok){msg(j.error);return}
 $('#bring').classList.remove('on');await load(CFG.view==='md');msgUndo('Brought in '+j.file,j.undo,'Taken out again')};
// ---- the Markdown view: both files, each editable, scrolled together by section
const MDE={},MDO={},MDT={},MDS={};   // the editors, the text as last saved, the timers, a save under way
const sc=s=>$('#m'+s+' .sc');
const lacks=async ks=>{const j=await (await fetch('/bib/lib-find?keys='+encodeURIComponent(ks.join(','))+'&v='+encodeURIComponent(CFG.v||''))).json();if(!j.ok)throw 0;return ks.filter(k=>!j.have.includes(k))};
for(const s of ['left','right']){const ta=$('#m'+s+' textarea');const box=el('div','sc');ta.before(box);box.append(ta);MDE[s]=MDEd.mount(ta,{search,lacks,onInput:()=>{MAP[s]=null;clearTimeout(MDT[s]);MDT[s]=setTimeout(()=>mdKeep(s),1200)}})}
function drawMd(){for(const s of ['left','right']){MDE[s].set(D.raw[s]);MDO[s]=MDE[s].value();$('#m'+s+' .n').textContent=D.files[s].split('/').pop();$('#m'+s+' .n').title=D.files[s];$('#m'+s+' .w').textContent=D.names[s]}MAP={}}
// each file saves itself a moment after typing stops
const mdDirty=s=>MDO[s]!=null&&CFG.view==='md'&&MDE[s].value()!==MDO[s];
async function mdKeep(s,say){clearTimeout(MDT[s]);while(MDS[s])await MDS[s];if(!mdDirty(s)){if(say)msg('Saved '+D.files[s]);return true}
 MDS[s]=(async()=>{const t=MDE[s].value(),send=m=>post('/facing/save',{side:s,whole:'1',text:t,sig:D.sig[s],mine:m}).catch(()=>({ok:false,off:true,error:'Not saved: the app did not answer. Your words are still here; it keeps trying.'}));let j=await send('');
  if(!j.ok&&j.clash&&await ask(j.error+'. Keep the words you have here? (The other version stays in Saved versions.)','Keep mine'))j=await send('1');
  if(!j.ok){msg(j.error);if(j.off)MDT[s]=setTimeout(()=>mdKeep(s,true),4000);return false}D.sig[s]=j.sig;MDO[s]=t;if(j.merged)msg('Saved. Changes made elsewhere are in the file too; switch to Text to see them.');else if(say)msg('Saved '+D.files[s]);return true})();
 const ok=await MDS[s];MDS[s]=null;return ok}
function mdFlush(s){if(!mdDirty(s))return;const b=new URLSearchParams({token:CFG.token,part:CFG.part,side:s,whole:'1',text:MDE[s].value(),sig:D.sig[s]}).toString();
 fetch('/facing/save?v='+encodeURIComponent(CFG.v),{method:'POST',keepalive:b.length<60000,headers:{'Content-Type':'application/x-www-form-urlencoded'},body:b}).catch(()=>{})}
for(const s of ['left','right'])$('#m'+s+' button').onclick=()=>mdKeep(s,true);
// ⌘L and ⋯ ▸ Go to line…: in the file the caret was in last
let MLAST='left';for(const s of ['left','right'])$('#m'+s+' textarea').addEventListener('focus',()=>{MLAST=s});
async function goLine(){const s=MLAST,n=parseInt(await askText('Go to line in '+D.files[s].split('/').pop()+' (1 to '+MDE[s].lines()+')','','Go'),10);if(n>0){LEAD=s;MDE[s].goLine(n)}}
window.__goLine=()=>{if(CFG.view!=='md'||!D)return false;goLine();return true};
document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&!e.shiftKey&&!e.altKey&&e.key.toLowerCase()==='l'&&!document.querySelector('.ask-ov')&&window.__goLine())e.preventDefault()},true);
{const x=$('#numl input');x.checked=MDEd.lineNumbers();x.onchange=()=>{MDEd.lineNumbers(x.checked);MAP={}}}
let MAP={},SYNC=localStorage.getItem('facing-sync')!=='0',LEAD=null,SET={left:null,right:null};
{const x=$('#syncl input');x.checked=SYNC;x.onchange=()=>{SYNC=x.checked;localStorage.setItem('facing-sync',SYNC?'1':'0');if(SYNC){LEAD='left';follow('left')}}}
function marks(s){const ta=$('#m'+s+' textarea');if(MAP[s]&&MAP[s].v===ta.value&&MAP[s].w===ta.clientWidth)return MAP[s].m;
 const hl=$('#m'+s+' .mde-hl');if(hl){const re=/^:{3,}\s*\{[^}]*#([^\s}]+)[^}]*\}|^#{1,6} .*\{[^}]*#([^\s}]+)[^}]*\}/,top=hl.getBoundingClientRect().top;const out=[];
  hl.querySelectorAll('.ln').forEach(l=>{const m=re.exec(l.textContent);if(m)out.push({id:m[1]||m[2],y:l.getBoundingClientRect().top-top})});MAP[s]={v:ta.value,w:ta.clientWidth,m:out};return out}
 // where each section starts, in pixels: a hidden copy of the text with a marker at each ::: {#id}
 const cs=getComputedStyle(ta),mi=el('div','mirror');['font','lineHeight','paddingLeft','paddingRight','paddingTop','letterSpacing','tabSize'].forEach(k=>mi.style[k]=cs[k]);mi.style.width=ta.clientWidth+'px';
 const v=ta.value,re=/^:{3,}\s*\{[^}]*#([^\s}]+)[^}]*\}|^#{1,6} .*\{[^}]*#([^\s}]+)[^}]*\}/gm;let m,last=0;const ids=[];
 while((m=re.exec(v))){mi.append(document.createTextNode(v.slice(last,m.index)));const sp=el('span');sp.dataset.id=m[1]||m[2];mi.append(sp);ids.push(sp);last=m.index}
 mi.append(document.createTextNode(v.slice(last)));document.body.append(mi);const out=ids.map(sp=>({id:sp.dataset.id,y:sp.offsetTop}));mi.remove();
 MAP[s]={v:ta.value,w:ta.clientWidth,m:out};return out}
function follow(s){const a=sc(s),b=sc(other(s));if(SET[s]!=null&&Math.abs(a.scrollTop-SET[s])<=1){SET[s]=null;return}SET[s]=null;if(!SYNC||(LEAD&&LEAD!==s))return;const A=marks(s),B=marks(other(s));if(!A.length||!B.length)return;
 const y=a.scrollTop+8;let k=0;while(k+1<A.length&&A[k+1].y<=y)k++;const cur=A[k],nxt=A[k+1];const f=nxt?Math.max(0,Math.min(1,(y-cur.y)/((nxt.y-cur.y)||1))):0;
 const bi=B.findIndex(x=>x.id===cur.id);if(bi<0)return;const bn=nxt?B.find(x=>x.id===nxt.id):null;const by=B[bi].y+(bn?(bn.y-B[bi].y)*f:(y-cur.y));
 const t=Math.min(Math.max(0,Math.round(by-8)),b.scrollHeight-b.clientHeight);if(Math.abs(b.scrollTop-t)<1)return;SET[other(s)]=t;b.scrollTop=t}
for(const s of ['left','right']){const ta=$('#m'+s+' textarea'),box=sc(s);const lead=()=>{LEAD=s};['wheel','pointerdown','pointerenter','touchstart'].forEach(ev=>box.addEventListener(ev,lead,{passive:true}));['keydown','focus'].forEach(ev=>ta.addEventListener(ev,lead,{passive:true}));box.addEventListener('scroll',()=>follow(s),{passive:true});ta.addEventListener('input',()=>{MAP[s]=null})}
addEventListener('resize',()=>{MAP={}});
function view(m){CFG.view=m;$$('#views button').forEach(b=>b.classList.toggle('on',b.dataset.v===m));$('#md').classList.toggle('on',m==='md');document.body.classList.toggle('mdv',m==='md');$('#hd').style.display=m==='md'?'none':'';$('#rows').style.display=m==='md'?'none':'';
 history.replaceState(null,'',location.pathname+(m==='md'?'?view=md':'')+(CFG.v?(m==='md'?'&':'?')+'v='+encodeURIComponent(CFG.v):''));load(m==='md')}
$$('#views button').forEach(b=>b.onclick=async()=>{if(await window.__flush())view(b.dataset.v)});
$('#pick').onchange=async e=>{const f=e.target.files[0];if(!f)return;msg('Reading '+f.name+'…');const r=await fetch('/facing/upload?part='+encodeURIComponent(CFG.part)+'&name='+encodeURIComponent(f.name)+'&v='+encodeURIComponent(CFG.v),{method:'POST',headers:{'X-Token':CFG.token},body:f}).then(r=>r.json());
 if(!r.ok){msg(r.error);return}location.href='/facing-import/'+encodeURIComponent(CFG.part)+'?f='+encodeURIComponent(r.name)+(CFG.v?'&v='+encodeURIComponent(CFG.v):'')};
view(CFG.view);
"""


def page(S, v: dict, stem: str, q: dict) -> tuple[int, bytes]:
    root = Path(v["path"])
    e = entry_for(root, stem)
    if not e:
        return 404, S.page("Not found", "<h1>No such part of the text</h1>")
    cfg = {"part": stem, "v": "" if S.ROOT_OVERRIDE else v["name"], "token": S.TOKEN,
           "view": "md" if (q.get("view") or [""])[0] == "md" else "text"}
    body = (f"<style>{CSS}</style><div id=fx style='--cols:44px minmax(0,1fr) minmax(0,1fr)'>"
            "<div id=bar><h1 id=ttl title='Click to rename this part'>…</h1><button type=button class=tb id=aa aria-pressed=true title='Show or hide the formatting buttons (⇧⌘T)'>Aa</button><div id=fmt></div><span class=sp></span><span id=wc></span>"
            "<button type=button id=prog aria-haspopup=dialog></button><button type=button class=tb id=sb aria-pressed=true title='Notes and comments, beside the text'></button>"
            "<div class=seg id=views><button type=button data-v=text>Text</button><button type=button data-v=md>Markdown</button></div>"
            "<button type=button class=tb id=more aria-haspopup=menu title='Details of this part, Word files, numbering'>⋯</button>"
            "<div id=menu role=menu><button type=button id=m-details>Details of this part…</button><hr><button type=button id=m-bring-left></button><button type=button id=m-bring-right></button>"
            "<button type=button id=m-num-left></button><button type=button id=m-num-right></button><hr>"
            "<button type=button id=m-wordout title='This part as a Word table, to send to the co-translator'>Word file to send…</button>"
            "<button type=button id=m-wordin title='A Word table that came back: each row goes into its own file by its number'>Bring back a Word file…</button><hr>"
            "<label class=tv><input type=checkbox id=ids checked> Section numbers in the margin</label><label class=mv id=syncl title='Keep the two files at the same section as you scroll'><input type=checkbox class=sync> Scroll the two files together</label><label class=mv id=numl><input type=checkbox> Line numbers</label><button type=button class=mv id=m-goline title='⌘L'>Go to line…</button></div>"
            "<input type=file id=pick accept='.docx' hidden></div>"
            "<div id=body><div id=main><div id=hd><span></span><div class=h id=hleft><b></b><span class=f></span></div><div class=h id=hright><b></b><span class=f></span></div></div>"
            "<div id=rows><p class=by style='padding:30px'>Loading…</p></div></div><aside id=side aria-label='Notes and comments'><div id=sf><button type=button data-f=all>All</button><button type=button data-f=left></button><button type=button data-f=right></button><button type=button data-f=cm>Comments</button><button type=button data-f=note>Notes</button><button type=button data-f=lem>Commentary</button><span class=sp></span><button type=button class=vw id=sfv title='Show resolved comments'>View ▾</button></div><div id=sl></div><div class=sfoot>Select words and right-click → Comment (⌥⌘M). Each comment and note is saved in its side’s file.</div></aside></div>"
            "<div id=md><div class=p id=mleft><div class=t><b class=n></b><span class=w></span><span class=sp></span><button type=button>Save</button></div><textarea spellcheck=false></textarea></div>"
            "<div class=p id=mright><div class=t><b class=n></b><span class=w></span><span class=sp></span><button type=button>Save</button></div><textarea spellcheck=false></textarea></div></div>"
            "</div><div id=fwc aria-live=polite></div><div id=rmenu role=menu></div><div id=ppop role=dialog></div><div id=ctx role=menu></div><div id=msg></div>"
            "<div id=bring role=dialog aria-modal=true><div class=bx><h2></h2>"
            "<p>Each section of the file goes into the section with the same number: <b>1.</b> or <b>§ 1</b> or <b>**1. Title**</b> at the start of a paragraph, "
            "or a table with a column of numbers (§, No.) and one for this language. Bold words after the number become the title; paragraphs without a number belong to the section before.</p>"
            "<p><button type=button class=alt id=bpick>Choose a file…</button> <span id=bname></span><input type=file id=bfile accept='.md,.markdown,.txt,.docx,.odt,.rtf' hidden></p>"
            "<label><input type=radio name=bmode value=fill checked><span>Fill only what is empty (titles and text already there stay)</span></label>"
            "<label><input type=radio name=bmode value=replace><span>Replace what is there with the file’s text</span></label>"
            "<div class=res id=bres></div><div class=ft><button type=button class=alt id=bx>Cancel</button><button type=button id=bgo disabled>Bring it in</button></div></div></div>"
            "<script src=/static/richedit.js></script><script src=/static/xref.js></script><script src=/static/mdedit.js></script><script src=/static/stages.js></script>"
            f"<script>const CFG={json.dumps(cfg)};{JS}</script>")
    return 200, S.page(dashes(FM.part_title(root, e)), body)


# ------------------------------------------------------------------ Contents
def contents_data(S, v: dict) -> dict:
    root = Path(v["path"])
    items = []
    for e in FM.read_contents(root):
        it = {"kind": e.kind, "target": e.target, "extra": e.extra}
        if e.kind == "facing":
            s = FM.status(root, e.target)
            it.update(title=dashes(FM.part_title(root, e)), status=s["status"], id=e.stem, file=e.target + ".*")
        elif e.kind == "chapter":
            p = root / e.target
            t = ""
            try:
                m = FM.FM_RE.match(p.read_text(encoding="utf-8"))
                t = (FM._flat_yaml(m.group(1)).get("title") or "") if m else ""
            except OSError:
                pass
            it.update(title=dashes(t) or Path(e.target).stem, status="Chapter" if p.exists() else "File missing", id=e.chapter_id, file=e.target)
        else:
            it.update(title=FM.GENERATED.get(e.target, e.target), status="Made at export", id=e.target,
                      file="from " + Path(FM.settings(root)["bibliography"]).name if e.target == "bibliography" else "from links in the chapters")
        items.append(it)
    links = FM.check_links(root)
    return {"ok": True, "items": items, "links": {"total": len(links), "broken": [x for x in links if not x["ok"]]},
            "names": {k: FM.settings(root)[k] for k in ("left-name", "right-name")}}


def contents_save(S, v: dict, form: dict) -> dict:
    """op=order (items: JSON list of {kind, target}), op=add-part (name, refs), op=add-chapter (name), op=add-generated (what)."""
    import volumes as VOLS
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0].strip()         # noqa: E731
    st = FM.settings(root)
    entries = FM.read_contents(root)
    op = g("op")
    if op == "order":
        try:
            want = json.loads(g("items"))
        except ValueError:
            return {"ok": False, "error": "bad list"}
        old = {(e.kind, e.target): e for e in entries}
        new = [old[(x["kind"], x["target"])] for x in want if (x.get("kind"), x.get("target")) in old]
        _put_contents(root, new)
    elif op == "add-part":
        name = VOLS.slug(g("name")).lower()
        if not name:
            return {"ok": False, "error": "Give the part a name"}
        n = 1 + sum(1 for e in entries if e.kind == "facing")
        stem = name if re.match(r"^\d", name) else f"{n:02d}-{name}"
        target = f"{st['text']}/{stem}"
        lf, rf = FM.part_files(root, target, st)
        if lf.exists() or rf.exists():
            return {"ok": False, "error": f"{lf.name} is already there"}
        title = g("name").strip()
        first = g("first") or f"{n}.1"
        if not FM.ID_RE.match(first):
            return {"ok": False, "error": "The first paragraph number can have letters, digits, dots and hyphens"}
        lf.parent.mkdir(parents=True, exist_ok=True)
        lf.write_text(VOLS.side_md(title, g("refs"), st["left"], rf.name, [(first, "")]), encoding="utf-8")
        rf.write_text(VOLS.side_md(title, g("refs"), st["right"], lf.name, []), encoding="utf-8")
        e = FM.Entry("facing", target, {"refs": g("refs")} if g("refs") else {})
        at = _insert_at(entries, "facing")
        entries.insert(at, e)
        _put_contents(root, entries)
    elif op == "add-chapter":
        name = VOLS.slug(g("name")).lower()
        if not name:
            return {"ok": False, "error": "Give the chapter a name"}
        rel = f"{P.chapters_rel(root)}/{name}.md"
        p = root / rel
        if p.exists():
            return {"ok": False, "error": f"{rel} is already there"}
        p.parent.mkdir(parents=True, exist_ok=True)
        body = VOLS.FACING_EXTRAS["comm"][3] if g("kind") == "commentary" else "Write here."
        p.write_text(VOLS.CHAPTER_MD.format(title=json.dumps(g("name").strip(), ensure_ascii=False), body=body), encoding="utf-8")
        entries.insert(_insert_at(entries, "chapter"), FM.Entry("chapter", rel))
        _put_contents(root, entries)
    elif op == "add-generated":
        what = g("what")
        if what not in FM.GENERATED:
            return {"ok": False, "error": "Unknown"}
        if any(e.kind == "generate" and e.target == what for e in entries):
            return {"ok": False, "error": f"{FM.GENERATED[what]} is already in the book"}
        entries.append(FM.Entry("generate", what))
        _put_contents(root, entries)
    elif op == "remove":
        k, t = g("kind"), g("target")
        if not any(e.kind == k and e.target == t for e in entries):
            return {"ok": False, "error": "It is no longer in the contents"}
        entries = [e for e in entries if not (e.kind == k and e.target == t)]
        _put_contents(root, entries)
        if g("trash") == "1" and k in ("chapter", "facing"):
            import trash as TR
            files = list(FM.part_files(root, t, st)) if k == "facing" else [root / t]
            went = []
            for f in files:
                if f.exists():
                    try:
                        went.append(TR.trash(root, f))
                    except (OSError, ValueError) as x:
                        _forget(root)
                        return {"ok": False, "error": f"Taken out of the contents, but {f.name} could not be moved to the Trash: {x}"}
            _forget(root)
            return {"ok": True, "trashed": len(went), "where": went[0] if went else ""}
    else:
        return {"ok": False, "error": "Unknown"}
    _forget(root)
    return {"ok": True}


def _insert_at(entries: list, kind: str) -> int:
    """New parts go after the last part; new chapters before the generated ones at the end."""
    if kind == "facing":
        last = max((i for i, e in enumerate(entries) if e.kind == "facing"), default=-1)
        if last >= 0:
            return last + 1
    i = len(entries)
    while i > 0 and entries[i - 1].kind == "generate":
        i -= 1
    return i


C_CSS = """
.lst{display:flex;flex-direction:column;gap:6px;margin:14px 0 18px;max-width:760px}
.it{display:flex;align-items:center;gap:10px;background:#fff;border:1px solid #E3DED3;border-radius:10px;padding:8px 12px}
.it .tag{font-size:11.5px;font-weight:600;border-radius:99px;padding:1px 8px;flex:none}
.tag.chapter{background:#ECE7DC;color:#3B434B}.tag.facing{background:#E4ECF0;color:#123E4F}.tag.generate{background:#EAF4EC;color:#245C2F}
.it .t{flex:1;min-width:0}.it .t a{font-weight:600;text-decoration:none;color:#23272B}.it .t a:hover{text-decoration:underline}.it .f{display:block;font:12px ui-monospace,Menlo,monospace;color:#5E656C}
.it .s{font-size:12.5px;color:#5E656C;white-space:nowrap}.it .s.m{color:#6B4A12;font-weight:600}
.it .mv{display:flex;gap:2px}.it .mv button{border:0;background:none;color:#5E656C;font-weight:400;padding:2px 6px;border-radius:6px}.it .mv button:hover{background:#F1EEE6;color:#123E4F}
.add{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:20px}.add button{font-size:13px;padding:5px 12px}
.links{max-width:760px}.links li{font-size:13.5px}
"""

C_JS = r"""
const $=s=>document.querySelector(s);let D;
const post=o=>fetch('/facing-contents/save?v='+encodeURIComponent(CFG.v),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:CFG.token},o))}).then(r=>r.json());
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
const LAB={chapter:'Chapter',facing:'⇆ Facing',generate:'Generated'};
async function load(){D=await fetch('/facing-contents/data?v='+encodeURIComponent(CFG.v)).then(r=>r.json());draw()}
function draw(){const L=$('#lst');L.innerHTML='';
 D.items.forEach((x,i)=>{const r=el('div','it');r.append(el('span','tag '+x.kind,LAB[x.kind]));const t=el('div','t');
  const a=el('a','',x.title);a.href=x.kind==='facing'?'/facing/'+encodeURIComponent(x.id)+(CFG.v?'?v='+encodeURIComponent(CFG.v):''):x.kind==='chapter'?'/read/'+encodeURIComponent(x.id)+(CFG.v?'?v='+encodeURIComponent(CFG.v):''):'#';
  if(x.kind==='generate')a.onclick=e=>e.preventDefault();a.target='_top';
  if(x.kind!=='generate'){a.target='';a.onclick=e=>{try{if(parent&&parent.openChapter&&x.kind==='chapter'){e.preventDefault();parent.openChapter(x.id,'text')}else if(parent&&parent.go&&x.kind==='facing'){e.preventDefault();parent.go('/facing/'+encodeURIComponent(x.id))}}catch(_){}}}
  t.append(a,el('span','f',x.file));r.append(t);r.append(el('span','s'+(/missing|only/.test(x.status)?' m':''),x.status));
  const mv=el('div','mv');const up=el('button','','↑');up.title='Earlier';up.disabled=!i;up.onclick=()=>move(i,-1);const dn=el('button','','↓');dn.title='Later';dn.disabled=i===D.items.length-1;dn.onclick=()=>move(i,1);
  const rm=el('button','','✕');rm.title='Take out of the book (the files stay)';rm.onclick=async()=>{const files=x.kind==='facing'?'both side files':x.kind==='chapter'?'its file':'';
   const a=await ask('Take “'+x.title+'” out of the contents?'+(files?' Keep '+files+' in the folder, or move '+(x.kind==='facing'?'them':'it')+' to the Trash (you can get '+(x.kind==='facing'?'them':'it')+' back from there, or from Saved versions).':''),'Take out',files?'Move to Trash':'');
   if(!a)return;const j=await post({op:'remove',kind:x.kind,target:x.target,trash:a==='extra'?'1':''});if(j&&j.ok===false)ask(j.error,'OK');load()};
  mv.append(up,dn,rm);r.append(mv);L.append(r)});
 const k=$('#links');k.innerHTML='';const b=D.links.broken;
 if(!D.links.total)k.append(el('p','by','No links to paragraph numbers yet. In a chapter, [1.3a](#1.3a) links to paragraph 1.3a; in the PDF it prints with its page and line.'));
 else if(!b.length)k.append(el('p','ok',D.links.total+' link'+(D.links.total===1?'':'s')+' to paragraph numbers, all pointing somewhere.'));
 else{k.append(el('p','warn',b.length+' of '+D.links.total+' links point to a paragraph number that is not in the text:'));const u=el('ul');b.forEach(x=>u.append(el('li','',x.chapter+', line '+x.line+': #'+x.id+(x.text&&x.text!==x.id?' (“'+x.text+'”)':''))));k.append(u)}}
async function move(i,d){const it=D.items.slice();const [x]=it.splice(i,1);it.splice(i+d,0,x);await post({op:'order',items:JSON.stringify(it.map(y=>({kind:y.kind,target:y.target})))});load()}
$('#apart').onclick=async()=>{const n=await askText('Name of the new part (e.g. thales):');if(!n)return;const f=await askText('Its first paragraph number (e.g. 1.22):','');const refs=await askText('The passages it covers, for the contents (e.g. 1.22–44):','');const j=await post({op:'add-part',name:n,first:f||'',refs:refs||''});if(!j.ok)ask(j.error);load()};
$('#achap').onclick=async()=>{const n=await askText('Title of the new chapter (e.g. Appendix):');if(!n)return;const j=await post({op:'add-chapter',name:n});if(!j.ok)ask(j.error);load()};
$('#acomm').onclick=async()=>{const n=await askText('Title of the commentary chapter:','Commentary');if(!n)return;const j=await post({op:'add-chapter',name:n,kind:'commentary'});if(!j.ok)ask(j.error);load()};
$('#abib').onclick=async()=>{const j=await post({op:'add-generated',what:'bibliography'});if(!j.ok)ask(j.error);load()};
$('#aidx').onclick=async()=>{const j=await post({op:'add-generated',what:'index-locorum'});if(!j.ok)ask(j.error);load()};
load();
"""


def contents_page(S, v: dict) -> bytes:
    cfg = {"v": "" if S.ROOT_OVERRIDE else v["name"], "token": S.TOKEN}
    body = (f"<style>{C_CSS}</style><h1>Contents</h1><p class=sub>One list for the whole book: one-language chapters and facing parts mix "
            "freely, and the PDF and Word exports follow this order. Saved in <span class=mono>contents.yaml</span>.</p>"
            "<div class=lst id=lst></div>"
            "<div class=add><button type=button class=alt id=apart>+ Facing part</button><button type=button class=alt id=achap>+ Chapter</button>"
            "<button type=button class=alt id=acomm>+ Commentary</button><button type=button class=alt id=abib>+ Bibliography</button>"
            "<button type=button class=alt id=aidx>+ Index locorum</button></div>"
            "<h2>Links to the text</h2><div class=links id=links></div>"
            f"<script>const CFG={json.dumps(cfg)};{C_JS}</script>")
    return S.page("Contents", body)


# ------------------------------------------------------------------ the generated parts, as they stand now
def _book_files(root: Path, st: dict) -> list[Path]:
    out = []
    for e in FM.read_contents(root):
        if e.kind == "facing":
            out += list(FM.part_files(root, e.target, st))
        elif e.kind == "chapter":
            out.append(root / e.target)
    return out


def _bib_html(root: Path, st: dict, keys: list[str], env: dict) -> str:
    """The works cited, as citeproc sets them with the project's style ("" when pandoc cannot)."""
    import html as H
    args = ["pandoc", "-f", "markdown", "-t", "html", "--citeproc", f"--bibliography={root / st['bibliography']}"]
    csl = root / st["csl"] if st.get("csl") else None
    if csl and csl.exists():
        args.append(f"--csl={csl}")
    stub = "---\nnocite: |\n  " + ", ".join("@" + k for k in keys) + "\n---\n"
    try:
        r = subprocess.run(args, input=stub, cwd=root, capture_output=True, text=True, env=env, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def generated_page(S, v: dict, q: dict) -> bytes:
    """Bibliography or Index locorum (contents.yaml `generate:`): what the export will make from the book as it is now."""
    import html as H
    import facing_pdf as FP
    root = Path(v["path"])
    st = FM.settings(root)
    what = (q.get("what") or ["bibliography"])[0]
    vq = "" if S.ROOT_OVERRIDE else "&v=" + v["name"]
    css = ("<style>.sub{color:#5E656C;max-width:780px}.gen{max-width:780px;font:16px/1.55 Georgia,serif;color:#23272B}"
           ".gen .csl-entry{margin:0 0 .55em;padding-left:1.6em;text-indent:-1.6em}.gen .csl-entry a{color:#1F5C73}"
           ".loc{max-width:780px;border-collapse:collapse;font:14px/1.45 system-ui}.loc td{border-top:1px solid #E3DED3;padding:6px 10px 6px 0;vertical-align:top}"
           ".loc td.id{font-weight:600;white-space:nowrap}.loc a{color:#1F5C73;text-decoration:none}.loc a:hover{text-decoration:underline}"
           ".loc .w{color:#5E656C}.bad{color:#9B2C2C}.act a{color:#1F5C73;margin-right:16px}</style>")
    if what == "index-locorum":
        ids = FM.all_ids(root)
        links = FM.check_links(root)
        by: dict = {}
        for x in links:
            by.setdefault(x["id"], []).append(x)
        order = list(ids)
        rows, names = [], {}
        for sid in sorted(by, key=lambda k: (order.index(k) if k in order else len(order), k)):
            xs = by[sid]
            part = ids.get(sid, "")
            head = (f"<a href='/facing/{H.escape(Path(part).name)}?at={H.escape(sid)}{vq}'>{H.escape(sid)}</a>" if part
                    else f"<span class=bad title='Not a section of the text'>{H.escape(sid)}</span>")
            refs = []
            for x in xs:
                cid = Path(x["chapter"]).stem
                if cid not in names:
                    try:
                        m = FM.FM_RE.match((root / x["chapter"]).read_text(encoding="utf-8"))
                        names[cid] = dashes(FM._flat_yaml(m.group(1)).get("title")) if m else ""
                    except OSError:
                        names[cid] = ""
                w = f" <span class=w>“{H.escape(x['text'])}”</span>" if x["text"] and x["text"] != sid else ""
                refs.append(f"<a href='/read/{H.escape(cid)}?{vq.lstrip('&')}'>{H.escape(names[cid] or cid)}</a>, line {x['line']}{w}")
            rows.append(f"<tr><td class=id>{head}</td><td>{'<br>'.join(refs)}</td></tr>")
        body = (f"{css}<h1>Index locorum</h1><p class=sub>Made when the book is exported: every place in the chapters (commentary, "
                f"introduction, appendices) that links to a section of the text, under that section. In the PDF each entry shows "
                f"the page and line. {len(links)} link{'s' if len(links) != 1 else ''} to {len(by)} section{'s' if len(by) != 1 else ''} so far.</p>"
                + (f"<table class=loc>{''.join(rows)}</table>" if rows else
                   "<p class=sub>No links yet. In a chapter, a link such as <span class=mono>[1.3a](#1.3a)</span>, or a commentary note "
                   "(⌥⌘L on the text), puts that section here.</p>")
                + "<p class=act><a href='/facing-contents'>Contents</a><a href='/facing-layout'>Layout and export</a></p>")
        return S.page("Index locorum", body)
    keys = FP.cited_keys(root, st, _book_files(root, st))
    got = _bib_html(root, st, keys, S.tool_env(root)) if keys else ""
    if keys and not got:
        import richapi as RA
        labels = RA.labels_for(root, keys)
        got = "".join(f"<div class=csl-entry>{H.escape(labels.get(k) or k)}</div>" for k in keys)
    body = (f"{css}<h1>Bibliography</h1><p class=sub>Made when the book is exported: the works cited anywhere in the book "
            f"({len(keys)} so far), from <span class=mono>{H.escape(Path(st['bibliography']).name)}</span>, set in the project's "
            f"citation style.</p>"
            + (f"<div class=gen>{got}</div>" if keys else "<p class=sub>Nothing is cited yet.</p>")
            + "<p class=act><a href='/bib'>References (the library)</a><a href='/facing-contents'>Contents</a><a href='/facing-layout'>Layout and export</a></p>")
    return S.page("Bibliography", body)


# ------------------------------------------------------------------ Layout and exports
LAYOUT_KEYS = {
    "facing-pages": ("Pages", [("facing", "Facing: original left, translation right"), ("columns", "Two columns on one page")]),
    "facing-sectionspace": ("Space between sections", [("small", "Half a line"), ("line", "A full line"), ("none", "None")]),   # or an amount: FM.sectionspace_ok
    "facing-titles": ("Section titles", [("bold", "Bold"), ("italic", "Italic"), ("bolditalic", "Bold italic"), ("plain", "Plain")]),
    "facing-edges": ("Right edge of the text", [("justified", "Straight (justified)"), ("ragged", "Uneven (ragged)")]),
    "facing-headers": ("Titles and page numbers", [("top", "At the top, with titles"), ("split", "At the foot, titles at the top"), ("foot", "At the foot, no titles"), ("none", "None")]),
    "facing-linenumbers": ("Line numbers", [("left", "Original only"), ("both", "Both sides"), ("none", "None")]),
    "facing-lineevery": ("A number every", [("5", "5 lines"), ("10", "10 lines"), ("4", "4 lines"), ("3", "3 lines"), ("2", "2 lines"), ("1", "line")]),
    "facing-linecount": ("Line numbers start again", [("page", "On each page"), ("section", "In each section"), ("through", "Never: one count for the part")]),
    "facing-ids": ("Paragraph numbers", [("margin", "In the outer margin"), ("inline", "Inline, in bold"), ("hidden", "Hidden")]),
    "facing-edition": ("Another edition’s numbers", [("margin", "In the margin"), ("inline", "In the text, in small brackets"), ("hidden", "Hidden")]),
    "facing-lock-left": ("Word table", [("true", "Lock the original’s column (only the translation can be edited)"), ("false", "Both columns can be edited")]),
}


def set_yaml_key(root: Path, key: str, value: str) -> None:
    p = root / "project.yaml"
    t = p.read_text(encoding="utf-8")
    pat = re.compile(rf"^({re.escape(key)}:[ \t]*)([^#\n]*?)([ \t]*(?:#.*)?)$", re.M)
    if pat.search(t):
        t = pat.sub(lambda m: m.group(1) + value + (" " * max(1, len(m.group(2)) - len(value) + 1) + m.group(3).lstrip() if m.group(3).strip() else ""), t, count=1)
    else:
        t = t.rstrip("\n") + f"\n{key}: {value}\n"
    _put(root, p, t, "edited project.yaml", 60)


def layout_save(S, v: dict, form: dict) -> dict:
    root = Path(v["path"])
    for k, (_, opts) in LAYOUT_KEYS.items():
        val = (form.get(k) or [""])[0]
        if val and k == "facing-sectionspace" and val not in [o[0] for o in opts]:
            val = val.strip().lower().replace(",", ".")
            if not FM.sectionspace_ok(val):
                return {"ok": False, "error": "Give a number of lines, such as 0.75, or a measure, such as 4mm or 6pt (30 mm at most)."}
            set_yaml_key(root, k, val)
        elif val and val in [o[0] for o in opts]:
            set_yaml_key(root, k, val)
    return {"ok": True}


def layout_page(S, v: dict) -> bytes:
    """The Layout screen for the book: the same as a paper's or a volume's (layout.py), with the translation's own settings."""
    import facinglayout as FL
    return FL.page(S, v)


def export(S, v: dict, form: dict) -> dict:
    import exports as X
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    q = "" if S.ROOT_OVERRIDE else f"?v={v['name']}"
    if g("kind") == "pdf":
        st = FM.settings(root)
        short = re.sub(r"[^\w.-]+", "-", st["short-name"] or st["name"] or root.name).strip("-")[:40] or "book"
        jid = X.start_job("PDF of the book (facing pages)", ["make", "facing-pdf"], root, S.tool_env(root),
                          output=f"build/pdf/{short}.pdf", back=("/facing-layout" + q, "Layout"))
    elif g("kind") == "docx":
        e = entry_for(root, g("part"))
        if not e:
            return {"ok": False, "error": "No such part"}
        jid = X.start_job(f"Word table — {dashes(FM.part_title(root, e))}", ["make", "facing-docx", f"PART={e.target}"], root,
                          S.tool_env(root), output=f"build/docx/{e.stem}-facing.docx",
                          back=(f"/facing/{e.stem}{q}", dashes(FM.part_title(root, e))))
    else:
        return {"ok": False, "error": "Unknown export"}
    return {"ok": True, "job": f"/job/{jid}{q}"}


# ------------------------------------------------------------------ Word back in
def incoming(root: Path) -> Path:
    return root / "build" / "facing" / "incoming"


def upload(S, v: dict, q: dict, stream, length: int) -> dict:
    root = Path(v["path"])
    stem = (q.get("part") or [""])[0]
    if not entry_for(root, stem):
        return {"ok": False, "error": "No such part"}
    name = re.sub(r"[^\w.-]+", "-", Path((q.get("name") or ["returned.docx"])[0]).name)
    text_ok = (q.get("kind") or [""])[0] == "text"
    exts = (".docx", ".md", ".markdown", ".txt", ".odt", ".rtf") if text_ok else (".docx",)
    if not name.lower().endswith(exts):
        return {"ok": False, "error": "Choose a Word file (.docx)" if not text_ok else "Choose a Markdown, text, Word, LibreOffice or RTF file"}
    d = incoming(root)
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(stream.read(length))
    return {"ok": True, "name": name}


def _import(root: Path, stem: str, name: str, apply: bool) -> dict:
    import facing_import as FI
    e = entry_for(root, stem)
    f = incoming(root) / Path(name).name
    if not e or not f.exists():
        return {"ok": False, "error": "That Word file is no longer there; bring it in again."}
    files = FM.part_files(root, e.target) if apply else ()
    was = [p.read_bytes() if p.exists() else b"" for p in files]
    res = FI.run(root, e.target, f, apply)
    for p, old in zip(files, was):                        # the engine's script writes the files itself
        UN.note(root, p, old, f"took in the Word file {name}", p.name[:-3])
    return res


def import_page(S, v: dict, stem: str, q: dict) -> tuple[int, bytes]:
    root = Path(v["path"])
    e = entry_for(root, stem)
    name = (q.get("f") or [""])[0]
    if not e:
        return 404, S.page("Not found", "<h1>No such part</h1>")
    res = _import(root, stem, name, False)
    qv = "" if S.ROOT_OVERRIDE else "?v=" + S.e(v["name"])
    if not res.get("ok"):
        return 200, S.page("Word file", f"<h1>Bring back a Word file</h1><p class=warn>{S.e(res.get('error'))}</p><p><a href='/facing/{S.e(stem)}{qv}'>← {S.e(dashes(FM.part_title(root, e)))}</a></p>")
    lines = []
    for which, rep in res["sides"].items():
        bits = []
        if rep["changed"]:
            bits.append(f"changed: {', '.join(rep['changed'])}")
        if rep["added"]:
            bits.append(f"new: {', '.join(rep['added'])}")
        if rep["comments"]:
            bits.append(f"{rep['comments']} new comment{'s' if rep['comments'] != 1 else ''}")
        lines.append(f"<li><b>{S.e(rep['name'])}</b>: {S.e('; '.join(bits) or 'no changes')}</li>")
    files = "".join(f"<li class=mono>{S.e(x)}</li>" for x in res["files"])
    cfg = {"v": "" if S.ROOT_OVERRIDE else v["name"], "token": S.TOKEN, "part": stem, "f": name}
    act = ("<p>The new text is in these files, beside the ones it would replace (nothing is overwritten yet):</p>"
           f"<ul>{files}</ul><div class=row><button type=button id=use>Use these</button>"
           f"<a href='/facing/{S.e(stem)}{qv}'>Not now</a></div><p class=by>“Use these” rewrites the two files of the part; the text as it "
           "was stays in the version history.</p>") if res["files"] else "<p class=ok>Nothing to bring in: the Word file matches the text.</p>"
    body = (f"<h1>Bring back a Word file</h1><p class=sub>{S.e(name)} → {S.e(dashes(FM.part_title(root, e)))}, {res['rows']} rows read by their numbers.</p>"
            f"<ul>{''.join(lines)}</ul>{act}"
            f"<script>const CFG={json.dumps(cfg)};const u=document.getElementById('use');if(u)u.onclick=async()=>{{"
            "const j=await fetch('/facing/import?v='+encodeURIComponent(CFG.v),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({token:CFG.token,part:CFG.part,f:CFG.f,apply:'1'})}).then(r=>r.json());"
            "if(j.ok)location.href='/facing/'+encodeURIComponent(CFG.part)+(CFG.v?'?v='+encodeURIComponent(CFG.v):'');else ask(j.error)}</script>")
    return 200, S.page("Word file", body)


def import_apply(S, v: dict, form: dict) -> dict:
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    res = _import(root, g("part"), g("f"), True)
    if res.get("ok"):
        for f in res.get("files", []):                    # the dry run's *_reviewed.md copies are no longer needed
            pass
        st = FM.settings(root)
        e = entry_for(root, g("part"))
        for p in FM.part_files(root, e.target, st):
            r = p.with_name(p.name[:-3] + "_reviewed.md")
            if r.exists():
                r.unlink()
        _forget(root)
    return {"ok": bool(res.get("ok")), "error": res.get("error", "")}


# ------------------------------------------------------------------ the Overview of a facing translation
def overview_html(S, v: dict) -> str:
    """The Overview's book section for a facing translation: each part with how far each side has come, the
    one-language chapters, and what is generated. Replaces the chapter table, which a facing project does not use."""
    root = Path(v["path"])
    st = FM.settings(root)
    q = "" if S.ROOT_OVERRIDE else f"?v={S.e(v['name'])}"
    ln, rn = st["left-name"], st["right-name"]

    def bar(n, of, cls):
        pc = round(100 * n / of) if of else 0
        return (f"<div class=fbar title='{n} of {of} sections'><span class={cls} style='width:{pc}%'></span></div>"
                f"<span class=fn>{n} / {of}</span>")
    rows, tl, tr, tp = [], 0, 0, 0
    for e in FM.read_contents(root):
        if e.kind == "facing":
            s = FM.status(root, e.target)
            tl, tr, tp = tl + s["filled_left"], tr + s["filled_right"], tp + s["paras"]
            miss = s["missing_left"] + s["missing_right"]
            rows.append(f"<tr><td><a href='/facing/{S.e(e.stem)}{q}'>{S.e(dashes(FM.part_title(root, e)))}</a>"
                        + (f" <span class=fm>{miss} missing</span>" if miss else "")
                        + f"</td><td class=fp>{bar(s['filled_left'], s['paras'], 'l')}</td><td class=fp>{bar(s['filled_right'], s['paras'], 'r')}</td></tr>")
        elif e.kind == "chapter":
            rows.append(f"<tr><td><a href='/read/{S.e(e.chapter_id)}{q}'>{S.e(e.chapter_id)}</a> <span class=fk>chapter</span></td><td></td><td></td></tr>")
        else:
            rows.append(f"<tr><td class=fg>{S.e(FM.GENERATED.get(e.target, e.target))} <span class=fk>made when the book is built</span></td><td></td><td></td></tr>")
    css = ("<style>.fov td{vertical-align:middle}.fov .fp{width:30%;white-space:nowrap}.fbar{display:inline-block;width:calc(100% - 80px);height:7px;border-radius:9px;background:#EFEBE2;overflow:hidden;vertical-align:middle;margin-right:8px}"
           ".fbar span{display:block;height:100%}.fbar .l{background:#1F5C73}.fbar .r{background:#C2793F}.fn{font-size:12.5px;color:#5E656C}"
           ".fm{font-size:12px;background:#FFF4D6;color:#6B4A12;border-radius:99px;padding:1px 8px;margin-left:6px}.fk{font-size:12px;color:#8A9096;margin-left:6px}.fg{color:#5E656C}</style>")
    return (css + "<div class=chips2><h2 style='margin:0 8px 0 0;font:600 13px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C'>The book</h2>"
            f"<span style='margin-left:auto;color:#5E656C'>{S.e(ln)} {tl} / {tp} · {S.e(rn)} {tr} / {tp} sections</span>"
            f"<a href='/facing-contents{q}' style='margin-left:14px;font-size:13px;text-decoration:none'>Edit contents</a></div>"
            f"<div style='overflow-x:auto'><table class='ov fov'><thead><tr><th>Part</th><th>{S.e(ln)}</th><th>{S.e(rn)}</th></tr></thead>"
            f"<tbody>{''.join(rows) or '<tr><td colspan=3>No parts yet</td></tr>'}</tbody></table></div>")


# ------------------------------------------------------------------ comments, in the side files
def _comment_ids(side: FM.Side) -> dict:
    """{block id: index of its first REVIEW block among all of the side file's}: how a thread is found again."""
    import reader as RD
    out, n = {}, 0
    for b in side.blocks:
        out[b.id] = n
        n += len(RD.REVIEW_RE.findall(b.text))
    return out


def place_comment(text: str, block: str) -> str:
    """A section's text with a comment thread put after the paragraph holding the words it is anchored to (and the
    threads already there), or else after the text, before notes written inside the section."""
    import reader as RD
    m = re.search(r'anchored to:\s*"([^"]*)"', block)
    phrase = " ".join((m.group(1) if m else "").split())
    ch = chunks(text)
    k = None
    if phrase:
        for i, c in enumerate(ch):
            if c["kind"] == "text" and phrase in " ".join(RD.REVIEW_RE.sub("", c["md"]).split()):
                k = i + 1
                while k < len(ch) and ch[k]["kind"] == "comment":
                    k += 1
                break
    if k is None:
        k = len(ch)
        while k > 0 and ch[k - 1]["kind"] == "text" and re.match(r"\[\^[^\]\s]+\]:", ch[k - 1]["md"]):
            k -= 1
    return "\n\n".join([c["md"] for c in ch[:k]] + [block] + [c["md"] for c in ch[k:]])


def purge_resolved(root: Path, form: dict) -> dict:
    """Take the resolved comment threads out of one side's file or of both (side = left | right | both). With dry=1 only
    count them: {left: {n, sig}, right: {n, sig}}. Otherwise sig-left / sig-right are the fingerprints of that count, and
    `undo` holds one change per file written, joined by commas."""
    import reader as RD
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    e = entry_for(root, g("part"))
    if not e:
        return {"ok": False, "error": "No such part"}
    want = ("left", "right") if g("dry") or g("side") == "both" else (g("side"),)
    if not set(want) <= {"left", "right"}:
        return {"ok": False, "error": "No such side"}
    files = dict(zip(("left", "right"), FM.part_files(root, e.target)))
    got = {s: RD.drop_resolved(files[s].read_bytes().decode("utf-8")) if files[s].exists() else ("", 0, "") for s in want}
    if g("dry"):
        return {"ok": True, **{s: {"n": n, "sig": sg} for s, (_, n, sg) in got.items()}}
    if any(g("sig-" + s) != got[s][2] for s in want):      # checked for both before either is written
        return {"ok": False, "error": "The comments changed in the meantime; try again"}
    ids = [UN.write(root, files[s], new.encode("utf-8"), f"removed {n} resolved comment{'' if n == 1 else 's'} in {files[s].name}", files[s].stem)
           for s, (new, n, _) in got.items() if n]
    _forget(root)
    return {"ok": True, "n": sum(n for _, n, _ in got.values()), "undo": ",".join(i for i in ids if i)}


def comment(S, v: dict, form: dict) -> dict:
    """A comment thread on one side. action = new (id, phrase, occ, text) | reply (idx, sig, text) | edit (idx, sig,
    entry, text) | resolve | unresolve | delete (idx, sig) | move (idx, sig, to: a section id). idx counts the REVIEW blocks of the file; sig is its md5."""
    import datetime as _dt
    import reader as RD
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    if g("action") == "purge":
        return purge_resolved(root, form)
    path, err = _side_path(root, form)
    if not path or not path.exists():
        return {"ok": False, "error": err or "No such file"}
    raw = path.read_text(encoding="utf-8")
    act = g("action")
    text = g("text").replace("\r\n", "\n").strip().replace("-->", "—>")
    who = RD._git_name(root)
    when = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def entry(t: str, indent: str = "") -> str:
        lines = t.split("\n")
        return f"{indent}- **{who}** ({when}): {lines[0]}" + "".join("\n" + (indent + "  " + ln if ln.strip() else "") for ln in lines[1:])
    if act == "new":
        if not text:
            return {"ok": False, "error": "Write something first"}
        side = FM.parse_text(raw, path)
        b = side.get(g("id"))
        if not b:
            return {"ok": False, "error": "That section is no longer there; reload the page"}
        phrase = " ".join(g("phrase").split()).replace("-->", "").replace('"', "”").strip()[:200]
        try:
            occ = max(1, int(g("occ") or 1))
        except ValueError:
            occ = 1
        head = f'REVIEW anchored to: "{phrase}"' + (f" ({occ})" if occ > 1 else "") if phrase else "REVIEW at top"
        block = f"<!-- {head}\n{entry(text)}\n-->"
        # after the text and the threads already there, before notes written inside the section
        ch = chunks(b.text)
        k = len(ch)
        while k > 0 and ch[k - 1]["kind"] == "text" and re.match(r"\[\^[^\]\s]+\]:", ch[k - 1]["md"]):
            k -= 1
        new = "\n\n".join([c["md"] for c in ch[:k]] + [block] + [c["md"] for c in ch[k:]])
        _put(root, path, FM.set_block(side, b.id, new), f"new comment in {path.name}")
        _forget(root)
        return {"ok": True, "who": who}
    blocks = list(RD.REVIEW_RE.finditer(raw))
    try:
        m = blocks[int(g("idx"))]
    except (ValueError, IndexError):
        return {"ok": False, "error": "That comment is no longer there; reload the page"}
    block = m.group(0)
    if RD.md5(block) != g("sig"):
        return {"ok": False, "error": "The comment changed since the page was drawn; reload it", "stale": True}
    if act in ("delete", "move"):
        before, after = raw[:m.start()], raw[m.end():]
        if before == "" or before.endswith("\n\n"):
            after = after.lstrip("\n")
            if after.startswith(":::"):
                before = before[:-1]
        rest = before + after
        if act == "move":
            side = FM.parse_text(rest, path)
            b = side.get(g("to"))
            if not b or b.kind != "p":
                return {"ok": False, "error": "That section is no longer there; reload the page"}
            rest = FM.set_block(side, b.id, place_comment(b.text, block))
        uid = _put(root, path, rest, f"{act}d a comment in {path.name}")
        _forget(root)
        return {"ok": True, "undo": uid}
    if act == "reply":
        if not text:
            return {"ok": False, "error": "Write something first"}
        new = block[:-3].rstrip("\n") + "\n" + entry(text, "    ") + "\n-->"
    elif act == "edit":
        if not text:
            return {"ok": False, "error": "Write something first, or delete the comment"}
        lines, k, n, out = block.split("\n"), int(g("entry") or 0), -1, []
        i = 0
        while i < len(lines):
            e = RD.ENTRY_RE.match(lines[i])
            if e:
                n += 1
                if n == k:
                    ind = e["ind"]
                    first, *rest = text.split("\n")
                    out.append(lines[i][:lines[i].index(e["text"], lines[i].index("):"))] + first if e["text"] else lines[i].rstrip() + " " + first)
                    out += [(ind + "  " + ln if ln.strip() else "") for ln in rest]
                    i += 1
                    while i < len(lines) and not RD.ENTRY_RE.match(lines[i]) and lines[i].strip() != "-->":
                        i += 1
                    continue
            out.append(lines[i])
            i += 1
        new = "\n".join(out)
    elif act in ("resolve", "unresolve"):
        first = [True]

        def fix(line: str) -> str:
            e = RD.ENTRY_RE.match(line)
            if not e:
                return line
            top, first[0] = first[0], False
            if act == "resolve" and top and not e["res"]:
                return re.sub(r"(\*\*\s*\([^)]*\))(\s*:)", r"\1 [RESOLVED]\2", line, count=1)
            if act == "unresolve" and e["res"]:
                return re.sub(r"\s*\[RESOLVED\]", "", line, count=1, flags=re.I)
            return line
        new = "\n".join(fix(ln) for ln in block.split("\n"))
    else:
        return {"ok": False, "error": "Unknown action"}
    _put(root, path, raw[:m.start()] + new + raw[m.end():], f"{act}: a comment in {path.name}")
    _forget(root)
    return {"ok": True}


# ------------------------------------------------------------------ the part's details: its title, each file's own
WHO_KEYS = {"left": ("editor", "editors", "by"), "right": ("translator", "translators", "by")}


def _me(root: Path) -> str:
    import reader as RD
    try:
        return RD._git_name(root)
    except Exception:                                      # noqa: BLE001
        return ""


def side_who(meta: dict, which: str) -> str:
    """Who works on one side, from that file's front matter (editor: on the original, translator: on the
    translation; either one, or by:, is read on both). Empty when the file does not say."""
    for k in WHO_KEYS[which] + WHO_KEYS["right" if which == "left" else "left"]:
        if (meta.get(k) or "").strip():
            return meta[k].strip()
    return ""


def set_front(root: Path, path: Path, key: str, value: str) -> None:
    """One key of a file's front matter set (or removed, when value is empty)."""
    s = path.read_text(encoding="utf-8") if path.exists() else ""
    m = FM.FM_RE.match(s)
    head, body = (m.group(1), s[m.end():]) if m else ("", "\n" + s)
    line = f"{key}: {json.dumps(value, ensure_ascii=False)}" if value else ""
    if re.search(rf"(?m)^{re.escape(key)}:", head):
        head = re.sub(rf"(?m)^{re.escape(key)}:.*\n?", (line + "\n") if line else "", head + "\n").rstrip("\n")
    elif line:
        head = (head + "\n" + line).strip("\n")
    _put(root, path, "---\n" + head + "\n---\n" + body, f"details of {path.name}", 60)


def details(S, v: dict, q: dict) -> dict:
    root = Path(v["path"])
    got = _part(root, q)
    if not got:
        return {"ok": False, "error": "No such part"}
    e, st, lf, rf = got
    import overview as OV
    stages = OV.stages_of(root)
    now = OV._front_status(rf.read_text(encoding="utf-8"))[1] if rf.exists() else ""
    if now and not any(s["id"] == now for s in stages):
        stages = stages + [OV.stage_of(now, root)]
    out = {"ok": True, "stage": now, "stages": stages, "title": dashes(FM.part_title(root, e)), "own_title": e.extra.get("title") or "", "refs": e.extra.get("refs") or "", "sides": {}}
    for which, p in (("left", lf), ("right", rf)):
        s = p.read_text(encoding="utf-8") if p.exists() else ""
        m = FM.FM_RE.match(s)
        meta = FM.read_side(p).meta if p.exists() else {}
        out["sides"][which] = {"name": st[f"{which}-name"], "lang": st[which], "file": p.relative_to(root).as_posix(),
                               "title": meta.get("title") or "", "who": side_who(meta, which), "source": meta.get("source") or "",
                               "key": WHO_KEYS[which][0], "yaml": m.group(1) if m else "", "sig": sig(p)}
    return out


def part_stages(root: Path) -> list[dict]:
    """The stage of every translated part (`status:` in the translation's front matter; none: not started)."""
    import overview as OV
    st, out = FM.settings(root), []
    for e in FM.read_contents(root):
        if e.kind == "facing":
            p = FM.part_files(root, e.target, st)[1]
            now = OV._front_status(p.read_text(encoding="utf-8"))[1] if p.exists() else ""
            out.append({"id": e.stem, "title": dashes(FM.part_title(root, e)), "stage": OV.stage_of(now, root)})
    return out


def details_save(S, v: dict, form: dict) -> dict:
    """title (the part's), stage (kept in the translation), and for each side: <side>-title, <side>-who, or <side>-yaml (the whole front matter)."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]               # noqa: E731
    got = _part(root, form)
    if not got:
        return {"ok": False, "error": "No such part"}
    e, st, lf, rf = got
    for which, p in (("left", lf), ("right", rf)):
        if g(f"{which}-sig") and g(f"{which}-sig") != sig(p):
            return {"ok": False, "error": "A file changed since the window was opened; close it and try again"}
    for which, p in (("left", lf), ("right", rf)):
        if f"{which}-yaml" in form:
            y = g(f"{which}-yaml").replace("\r\n", "\n").strip("\n")
            s = p.read_text(encoding="utf-8") if p.exists() else ""
            m = FM.FM_RE.match(s)
            _put(root, p, "---\n" + y + "\n---\n" + (s[m.end():] if m else "\n" + s), f"details of {p.name}")
            continue
        if f"{which}-title" in form:
            set_front(root, p, "title", " ".join(g(f"{which}-title").split()))
        if f"{which}-source" in form:
            set_front(root, p, "source", " ".join(g(f"{which}-source").split()))
        if f"{which}-who" in form:
            meta = FM.read_side(p).meta
            keys = [k for k in WHO_KEYS[which] + WHO_KEYS["right" if which == "left" else "left"] if k in meta]
            for k in keys[1:]:
                set_front(root, p, k, "")
            set_front(root, p, keys[0] if keys else WHO_KEYS[which][0], " ".join(g(f"{which}-who").split()))
    if re.fullmatch(r"[A-Za-z][\w-]*", g("stage")) and "right-yaml" not in form:
        set_front(root, rf, "status", g("stage"))
    t, refs = " ".join(g("title").split()), " ".join(g("refs").split())
    if ("title" in form and t != (e.extra.get("title") or "")) or ("refs" in form and refs != (e.extra.get("refs") or "")):
        ents = FM.read_contents(root)
        for x in ents:
            if x.kind == "facing" and x.target == e.target:
                for k, val in (("title", t), ("refs", refs)):
                    if k in form:
                        if val:
                            x.extra[k] = val
                        else:
                            x.extra.pop(k, None)
        _put_contents(root, ents)
    _forget(root)
    return {"ok": True}


# ------------------------------------------------------------------ Changes (the part since a saved version)
_NOCM = re.compile(r"<!--.*?-->", re.S)
def _norm(h: str) -> str:
    """One section's HTML made comparable: no comments, single spaces, its notes numbered from 1 (the cache renders
    sections in batches, so the same note can come out with another number)."""
    h = re.sub(r"\s+", " ", _NOCM.sub("", h)).strip()
    num = {}

    def sup(m):
        num[m.group(1)] = str(len(num) + 1)
        return f"<sup class=fn data-n='{num[m.group(1)]}'>{num[m.group(1)]}</sup>"
    h = re.sub(r"<sup class=fn data-n='(\d+)'>\d+</sup>", sup, h)
    return re.sub(r"<li value='(\d+)'>", lambda m: f"<li value='{num.get(m.group(1), m.group(1))}'>", h)


_TOK = re.compile(r"<[^>]+>|\s+|[^\s<]+")


def html_diff(old: str, new: str) -> tuple[str, int]:
    """The new HTML with what was added in <ins> and what was taken out in <del> (its words only, so the new
    HTML's tags stay balanced), and how many places changed."""
    import difflib
    a, b = _TOK.findall(old), _TOK.findall(new)
    out, n = [], 0
    word = lambda t: not t.startswith("<")             # noqa: E731

    def wrap(toks, tag):
        run = []
        for t in toks:
            if word(t):
                run.append(t)
            else:
                if run:
                    out.append(f"<{tag}>" + "".join(run) + f"</{tag}>")
                    run = []
                if tag == "ins":
                    out.append(t)
        if run:
            out.append(f"<{tag}>" + "".join(run) + f"</{tag}>")

    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out.extend(b[j1:j2])
            continue
        old_w, new_w = [t for t in a[i1:i2] if word(t)], [t for t in b[j1:j2] if word(t)]
        if any(t.strip() for t in old_w + new_w):
            n += 1
        if op in ("delete", "replace"):
            wrap(a[i1:i2], "del")
        if op in ("insert", "replace"):
            wrap(b[j1:j2], "ins")
    return "".join(out), n


def _git(root: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True)


def saved_versions(root: Path, files: list[Path]) -> list[dict]:
    """The commits that touched these files, newest first: {ref, date, msg}."""
    rels = [f.relative_to(root).as_posix() for f in files]
    r = _git(root, "log", "-n", "60", "--format=%H%x09%ad%x09%s", "--date=format:%Y-%m-%d %H:%M", "--", *rels)
    if r.returncode:
        return []
    out = []
    for ln in r.stdout.decode("utf-8", "replace").splitlines():
        h, d, m = (ln.split("\t") + ["", ""])[:3]
        out.append({"ref": h, "date": d, "msg": m})
    return out


def _at(root: Path, ref: str, f: Path) -> str:
    r = _git(root, "show", f"{ref}:{f.relative_to(root).as_posix()}")
    return r.stdout.decode("utf-8") if not r.returncode else ""


def compared(root: Path, env: dict, old: dict, new: dict, files: tuple) -> tuple[list[dict], int]:
    """The sections of a part from two texts of each side ({"left": ..., "right": ...}), with what changed marked."""
    tmp = root / "build" / "facing" / "before"
    tmp.mkdir(parents=True, exist_ok=True)
    sides, now = {}, {}
    with tempfile.TemporaryDirectory(dir=tmp) as d:         # its own folder: two windows may compare at the same time
        for k, f in zip(("left", "right"), files):
            bf, nf = Path(d) / f"old-{f.name}", Path(d) / f"new-{f.name}"
            bf.write_text(old[k], encoding="utf-8")
            nf.write_text(new[k], encoding="utf-8")
            sides[k] = {"old": render_side(root, bf, env) if old[k].strip() else {}, "new": render_side(root, nf, env),
                        "oldside": FM.read_side(bf) if old[k].strip() else None}
            now[k] = FM.read_side(nf)
    al = FM.align(now["left"], now["right"])
    order, kinds = [r.id for r in al], {r.id: r.kind for r in al}
    gone = []                                               # sections that are no longer there, after the one before them
    for k in ("left", "right"):
        prev = None
        for b in (sides[k]["oldside"].blocks if sides[k]["oldside"] else []):
            if b.id not in kinds and b.id not in [g for g, _, _ in gone]:
                gone.append((b.id, prev, b.kind))
            prev = b.id
    for gid, prev, kind in gone:
        order.insert(order.index(prev) + 1 if prev in order else 0, gid)
        kinds[gid] = kind
    rows, total = [], 0
    for bid in order:
        row = {"id": bid, "kind": kinds[bid], "n": 0}
        for k in ("left", "right"):
            o, n = sides[k]["old"].get(bid, ""), sides[k]["new"].get(bid, "")
            o, n = _norm(o), _norm(n)
            if o == n:
                row[k] = {"html": n, "n": 0, "state": "same" if n else ""}
                continue
            h, c = html_diff(o, n)
            state = "new" if not o else "gone" if not n else "changed"
            row[k] = {"html": h, "n": max(c, 1), "state": state}
            row["n"] += max(c, 1)
        total += row["n"]
        rows.append(row)
    return rows, total


def changes(S, v: dict, stem: str, since: str = "") -> dict:
    """Each section of a part, both sides, with what changed since a saved version (git) marked."""
    root = Path(v["path"])
    got = _part(root, {"part": [stem]})
    if not got:
        return {"ok": False, "error": "No such part"}
    e, st, lf, rf = got
    vers = saved_versions(root, [lf, rf])
    if not vers:
        return {"ok": True, "versions": [], "rows": [], "title": dashes(FM.part_title(root, e)),
                "names": {"left": st["left-name"], "right": st["right-name"]},
                "error": "No saved versions of this part yet. Each sync (or commit) saves one; the changes since then show here."}
    now = {"left": lf.read_text(encoding="utf-8") if lf.exists() else "", "right": rf.read_text(encoding="utf-8") if rf.exists() else ""}
    if not since or not any(x["ref"] == since or x["ref"].startswith(since) for x in vers):
        since = vers[0]["ref"]
        for x in vers:                                       # the newest saved version that differs from the text now
            if _at(root, x["ref"], lf) != now["left"] or _at(root, x["ref"], rf) != now["right"]:
                since = x["ref"]
                break
    ref = next(x for x in vers if x["ref"] == since or x["ref"].startswith(since))
    rows, total = compared(root, S.tool_env(root), {"left": _at(root, ref["ref"], lf), "right": _at(root, ref["ref"], rf)}, now, (lf, rf))
    return {"ok": True, "since": ref["ref"], "label": f"{ref['date']} · {ref['msg']}", "versions": vers, "rows": rows, "total": total,
            "title": dashes(FM.part_title(root, e)), "names": {"left": st["left-name"], "right": st["right-name"]},
            "langs": {"left": st["left"], "right": st["right"]}}


CH_CSS = """
body{margin:0;background:#FAF8F3;color:#1F2328;font:15px/1.5 system-ui,-apple-system,sans-serif}
#cbar{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:10px 20px;background:rgba(250,248,243,.96);border-bottom:1px solid #E3DED3;backdrop-filter:blur(6px)}
#cbar h1{font:600 17px/1.2 system-ui;margin:0 6px 0 0}#cbar select{font:13px system-ui;padding:3px 6px;border:1px solid #CFC8B8;border-radius:7px;background:#fff;max-width:420px}
#cbar .n{font-size:13px;color:#5E656C}#cbar label{font-size:13px;color:#3B434B;display:flex;gap:5px;align-items:center;cursor:pointer}#cbar .sp{flex:1}
#cbar .lg{font-size:12.5px;color:#5E656C;display:flex;gap:10px}#cbar .lg ins,#cbar .lg del{padding:0 4px}
#hd,.row{display:grid;grid-template-columns:52px minmax(0,1fr) minmax(0,1fr);gap:0 28px;max-width:1320px;margin:0 auto;padding:0 24px}
#hd{font:600 13px system-ui;color:#3B434B;padding-top:14px;padding-bottom:8px}
.row{border-top:1px solid #EAE5DA;padding-top:14px;padding-bottom:14px}.row.hid{display:none}.row.ch{background:#fff}
.id{font:12px ui-monospace,Menlo,monospace;color:#8A9096;padding-top:4px}.row.ch .id{color:#1F5C73;font-weight:600}
.c{font:17px/1.6 'Source Serif 4',Charter,Georgia,serif;min-width:0}.c p{margin:0 0 .6em}.c blockquote{margin:.4em 0 .6em 1.2em}
.c.L{font-family:'GFS Didot','Gentium Plus','Source Serif 4',Georgia,serif}.c .st{font:600 11.5px system-ui;border-radius:99px;padding:1px 8px;display:inline-block;margin-bottom:4px}
.c .st.new{background:#DDF2E1;color:#1B5E2E}.c .st.gone{background:#FBE3E0;color:#8A2A1B}
.row.h .c{font-weight:600;font-size:19px}
ins{background:#DDF2E1;color:#1B5E2E;text-decoration:none;border-bottom:1px solid #8CC79A}del{background:#FBE3E0;color:#8A2A1B;text-decoration:line-through;text-decoration-color:#C96B5C}
sup.fn{font:600 .62em system-ui;color:#1F5C73;padding:0 1px}ol.fnl{font:13px/1.5 system-ui;color:#3B434B;margin:.4em 0 0;padding-left:1.6em}
.none{max-width:720px;margin:60px auto;text-align:center;color:#5E656C}
.row{align-items:start}.seg{display:flex;border:1px solid #CFC8B8;border-radius:8px;overflow:hidden}.seg button{border:0;background:#fff;color:#5B636B;font:13px system-ui;padding:3px 11px;cursor:pointer}.seg button[aria-pressed=true]{background:#1F5C73;color:#fff}
body.one #hd,body.one .row{grid-template-columns:52px minmax(0,760px);justify-content:center}body.only-left .R,body.only-left #hr,body.only-right .L,body.only-right #hl{display:none}
"""

CH_JS = r"""
const $=s=>document.querySelector(s),el=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
const A=u=>u+(CFG.v?(u.includes('?')?'&':'?')+'v='+encodeURIComponent(CFG.v):'');
let ONLY=true;try{ONLY=localStorage.getItem('fc-only')!=='0'}catch(e){}
async function load(since){$('#rows').innerHTML='<p class=none>Comparing…</p>';
 const j=await (await fetch(A(CFG.src||'/facing/changes?part='+encodeURIComponent(CFG.part)+(since?'&since='+encodeURIComponent(since):'')))).json();
 $('#ttl').textContent=j.title||'';if(!j.ok||(j.error&&!(j.rows||[]).length)){$('#rows').innerHTML='';const p=el('p','none',j.error);p.dataset.err=1;$('#rows').append(p);return}
 const s=$('#since');s.innerHTML='';(j.versions||[]).forEach(x=>{const o=el('option','',x.date+' · '+x.msg);o.value=x.ref;o.selected=x.ref===j.since;s.append(o)});
 $('#hl').textContent=j.names?j.names.left:'';$('#hr').textContent=j.names?j.names.right:'';if(j.names){$('#show [data-s=left]').textContent=j.names.left;$('#show [data-s=right]').textContent=j.names.right}
 const R=$('#rows');R.innerHTML='';if(j.error){R.append(el('p','none',j.error));return}
 const nch=j.rows.filter(r=>r.n).length;$('#cnt').textContent=nch?nch+' section'+(nch>1?'s':'')+' changed':CFG.src?'':'No changes since then';
 const fn={left:0,right:0};
 j.rows.forEach(r=>{const d=el('div','row'+(r.n?' ch':'')+(r.kind==='h'?' h':''));d.id='r-'+r.id;d.dataset.n=r.n;d.dataset.left=(r.left||{}).n||0;d.dataset.right=(r.right||{}).n||0;d.append(el('div','id',r.kind==='h'?'':r.id));
  ['left','right'].forEach(k=>{const c=el('div','c '+(k==='left'?'L':'R'));const x=r[k]||{};
   if(x.state==='new'&&r.n)c.append(el('span','st new','new'));if(x.state==='gone')c.append(el('span','st gone','taken out'));
   const b=el('div');b.innerHTML=x.html||'';
   // notes numbered through the part, as in the Text view
   const m={};b.querySelectorAll('sup.fn').forEach(s=>{const n=++fn[k];m[s.dataset.n]=n;s.textContent=n});b.querySelectorAll('ol.fnl li').forEach(li=>{const n=m[li.value];if(n)li.value=n});
   c.append(b);d.append(c)});
  R.append(d)});
 if(j.only)$('#show').style.display='none';showSide(j.only||SHOW)}
function show(){document.querySelectorAll('.row').forEach(r=>r.classList.toggle('hid',ONLY&&!CFG.whole&&!r.classList.contains('ch')));$('#only').checked=ONLY;
 if(ONLY&&!CFG.whole&&!document.querySelector('.row.ch')&&!$('#rows .none'))$('#rows').append(el('p','none',CFG.src?'The words of the sections did not change (the change was in the details at the top of the file, or in a comment).':'Nothing changed in this part since that version.'))}
$('#since').onchange=()=>load($('#since').value);
let SHOW='both';try{SHOW=localStorage.getItem('fc-show')||'both'}catch(e){}
function showSide(v){SHOW=v;document.body.classList.toggle('one',v!=='both');document.body.classList.toggle('only-left',v==='left');document.body.classList.toggle('only-right',v==='right');
 document.querySelectorAll('#show button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.s===v));
 // a section counts as changed on the side shown
 document.querySelectorAll('.row').forEach(r=>r.classList.toggle('ch',v==='both'?r.dataset.n>0:r.dataset[v]>0));const n=$('#rows .none');if(n&&!n.dataset.err)n.remove();show()}
document.querySelectorAll('#show button').forEach(b=>b.onclick=()=>{showSide(b.dataset.s);try{localStorage.setItem('fc-show',SHOW)}catch(e){}});
$('#only').onchange=()=>{ONLY=$('#only').checked;try{localStorage.setItem('fc-only',ONLY?'1':'0')}catch(e){}const n=$('#rows .none');if(n)n.remove();show()};
load(CFG.since||'');
"""


def changes_body(cfg: dict) -> str:
    """The page's HTML; `src` in cfg: where the rows come from (Saved versions), `whole`: the text as it was, all of it."""
    hide = " style='display:none'"
    return (f"<style>{CH_CSS}</style><div id=cbar><h1 id=ttl></h1><span class=n{hide if cfg.get('src') else ''}>Changes since</span><select id=since aria-label='Changes since'{hide if cfg.get('src') else ''}></select>"
            f"<span class=n id=cnt></span><span class=sp></span><span class=lg{hide if cfg.get('whole') else ''}><ins>added</ins><del>taken out</del></span>"
            "<span class=seg id=show><button type=button data-s=both>Both sides</button><button type=button data-s=left></button><button type=button data-s=right></button></span>"
            f"<label{hide if cfg.get('whole') else ''}><input type=checkbox id=only> Only sections that changed</label></div>"
            "<div id=hd><span></span><span id=hl></span><span id=hr></span></div><div id=rows></div>"
            f"<script>const CFG={json.dumps(cfg)};{CH_JS}</script>")


def changes_page(S, v: dict, stem: str, q: dict) -> tuple[int, bytes]:
    root = Path(v["path"])
    e = entry_for(root, stem)
    if not e:
        return 404, S.page("Not found", "<h1>No such part of the text</h1>")
    cfg = {"part": stem, "v": "" if S.ROOT_OVERRIDE else v["name"], "since": (q.get("since") or [""])[0]}
    body = changes_body(cfg)
    return 200, S.page(dashes(FM.part_title(root, e)) + " — Changes", body)
