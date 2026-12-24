"""The commentary of a facing translation, tied to its text both ways.

A lemma is a heading in a one-language chapter (usually chapters/commentary.md):

    ### [1.1a](#1.1a) Σωτίων ἐν τῷ εἰκοστῷ τρίτῳ τῆς Διαδοχῆς {.lemma}

    The note, down to the next heading.

The facing page asks `for_part` which sections have notes (the C badge, the underlined words, the Commentary chip);
the commentary's Edit view asks `peek` for a section's two sides and `problems` for lemmata that no longer fit their
text. `add` puts a new lemma in the right place (book order), `save_body` rewrites one note.

    GET  /commentary/peek?id=1.1a[&words=]    both sides of a section, for a peek
    GET  /commentary/check                    lemmata whose section is gone or whose words are not in it
    POST /commentary/add     part, id, words, body[, side]
    POST /commentary/save    chapter, line, id, body
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import critic
import engine as E
import paths as P
import plainmd as PM

sys.path.insert(0, str(E.ENGINE / "scripts" / "facing"))
import facing_model as FM  # noqa: E402

LEMMA_RE = re.compile(r"^(#{1,6})\s+\[([^\]]*)\]\(#([^)\s]+)\)\s*(.*?)\s*\{([^}]*)\}\s*$")
HEAD_RE = re.compile(r"^#{1,6}\s")


def found(words: str, text: str) -> bool:
    """The lemma's words in the section's text; 'A … B' means A, then B later on. Comments, note marks and page marks
    inside them do not matter; words that are only in an open suggestion count too."""
    return PM.found(words, text) or ("{" in text and PM.found(words, critic.decide_all(text, True)))


def plain(md: str) -> str:
    return PM.plain(md)


def shown(root: Path, md: str, words: str = "") -> list[dict]:
    """A text's blocks for a popup (plainmd.marked): headings and paragraphs, the words marked, citations as Author year."""
    labels = {}
    if "@" in (md or ""):
        import richapi as RA
        labels = RA.labels_for(root, RA.cite_keys(md))
    return PM.marked(md, words, labels)


def chapter_entries(root: Path) -> list:
    return [e for e in FM.read_contents(root) if e.kind == "chapter"]


def sections(root: Path) -> dict:
    """id -> {part, n (book order), left, right} for every section of every facing part."""
    out, n = {}, 0
    for e in FM.read_contents(root):
        if e.kind != "facing":
            continue
        try:
            left, right, rows = FM.pair(root, e.target)
        except OSError:
            continue
        for r in rows:
            if r.id in out:
                continue
            out[r.id] = {"part": e.target, "n": n, "left": r.left.text if r.left else "", "right": r.right.text if r.right else "",
                         "kind": r.kind}
            n += 1
    return out


def lemmata(root: Path) -> list[dict]:
    out = []
    for e in chapter_entries(root):
        p = Path(root) / e.target
        try:
            lines = p.read_text(encoding="utf-8").split("\n")
        except OSError:
            continue
        for i, ln in enumerate(lines):
            m = LEMMA_RE.match(ln)
            if not m or "lemma" not in re.findall(r"\.([\w-]+)", m.group(5)):
                continue
            j = i + 1
            while j < len(lines) and not HEAD_RE.match(lines[j]):
                j += 1
            body = "\n".join(lines[i + 1:j]).strip()
            out.append({"chapter": e.chapter_id, "file": e.target, "line": i, "level": len(m.group(1)), "label": m.group(2),
                        "id": m.group(3), "words": m.group(4), "body": body, "plain": plain(body)[:600]})
    return out


def _side_of(words: str, sec: dict) -> str:
    for s in ("left", "right"):
        if sec.get(s) and found(words, sec[s]):
            return s
    return ""


def for_part(root: Path, part: str) -> dict:
    """id -> the notes on that section, for a facing part's page."""
    import richapi as RA
    secs = sections(root)
    out: dict = {}
    for k, x in enumerate(lemmata(root)):
        s = secs.get(x["id"])
        if not s or s["part"] != part:
            continue
        out.setdefault(x["id"], []).append({"chapter": x["chapter"], "line": x["line"], "words": x["words"],
                                            "plain": x["plain"], "body": x["body"], "side": _side_of(x["words"], s),
                                            "labels": RA.labels_for(root, RA.cite_keys(x["body"]))})
    return out


def _is_sample(x: dict, sec: dict | None) -> bool:
    """The example note a new project starts with, as it came, or still with its example words while its section is empty:
    its words were never in the text, so they are not lost."""
    from volumes import LEMMA_SAMPLE as SAMPLE
    if x["words"] != SAMPLE[0]:
        return False
    return x["body"] == SAMPLE[1] or bool(sec and not sec["left"].strip() and not sec["right"].strip())


def problems(root: Path) -> list[dict]:
    secs = sections(root)
    out = []
    for x in lemmata(root):
        s = secs.get(x["id"])
        if _is_sample(x, s):
            continue
        if not s:
            out.append({**x, "problem": "gone", "why": f"No section {x['id']} in the text"})
        elif x["words"] and not _side_of(x["words"], s):
            out.append({**x, "problem": "words", "why": f"The words are not in {x['id']} any more"})
    return out


def peek(root: Path, sid: str, words: str = "") -> dict:
    secs = sections(root)
    s = secs.get(sid)
    if not s:
        return {"ok": False, "error": f"No section {sid}"}
    st = FM.settings(root)
    e = next((x for x in FM.read_contents(root) if x.kind == "facing" and x.target == s["part"]), None)
    side = _side_of(words, s) if words else ""
    return {"ok": True, "id": sid, "part": s["part"], "title": FM.part_title(root, e) if e else s["part"],
            "names": {"left": st["left-name"], "right": st["right-name"]}, "langs": {"left": st["left"], "right": st["right"]},
            "left": plain(s["left"]), "right": plain(s["right"]), "side": side,
            "blocks": {k: shown(root, s[k], words if k == side else "") for k in ("left", "right")}}


# ------------------------------------------------------------------ writing
def commentary_chapter(root: Path) -> Path:
    """The chapter new lemmata go into: the one that has most of them, else one named commentary, else a new one."""
    counts: dict = {}
    for x in lemmata(root):
        counts[x["file"]] = counts.get(x["file"], 0) + 1
    if counts:
        return Path(root) / max(counts, key=counts.get)
    for e in chapter_entries(root):
        if "comment" in e.target.lower():
            return Path(root) / e.target
    p = P.chapter_file(root, "commentary")
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('---\ntitle: "Commentary"\n---\n', encoding="utf-8")
    cf = FM.contents_file(root)
    rel = p.relative_to(root).as_posix()
    try:
        text = cf.read_text(encoding="utf-8")
    except OSError:
        text = ""
    if rel not in text:
        lines = text.split("\n")
        at = next((i for i, l in enumerate(lines) if re.match(r"^-\s*generate:", l)), None)
        new = f"- {rel}"
        if at is None:
            lines = [l for l in lines] + [new] if text.strip() else [new]
        else:
            lines.insert(at, new)
        cf.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    return p


def _insert_line(lines: list[str], secs: dict, rel: str, sid: str, lems: list[dict]) -> tuple[int, int]:
    """Where a lemma on `sid` goes among the lemmata already in the file (book order), and the heading level."""
    mine = [x for x in lems if x["file"] == rel]
    lv = mine[0]["level"] if mine else 3
    n = secs.get(sid, {}).get("n", 10 ** 9)
    before = [x for x in mine if secs.get(x["id"], {}).get("n", -1) <= n]
    if before:
        j = before[-1]["line"] + 1
        while j < len(lines) and not HEAD_RE.match(lines[j]):
            j += 1
        return j, lv
    after = [x for x in mine if secs.get(x["id"], {}).get("n", -1) > n]
    if after:
        return after[0]["line"], lv
    return len(lines), lv


def add(root: Path, sid: str, words: str, body: str) -> dict:
    secs = sections(root)
    if sid not in secs:
        return {"ok": False, "error": f"No section {sid}"}
    p = commentary_chapter(root)
    rel = p.relative_to(root).as_posix()
    text = p.read_text(encoding="utf-8")
    lines = text.rstrip("\n").split("\n")
    at, lv = _insert_line(lines, secs, rel, sid, lemmata(root))
    words = re.sub(r"\s+", " ", words or "").strip().replace("{", "").replace("}", "")
    block = ["#" * lv + f" [{sid}](#{sid}) {words}".rstrip() + " {.lemma}", ""]
    body = (body or "").strip()
    if body:
        block += [body, ""]
    while at > 0 and at <= len(lines) and lines[at - 1].strip() == "" and at - 1 > 0 and lines[at - 2].strip() == "":
        at -= 1
    pre = lines[:at]
    if pre and pre[-1].strip():
        pre.append("")
    new = pre + block + lines[at:]
    while new and not new[-1].strip():
        new.pop()
    import undo as UN
    UN.write(root, p, ("\n".join(new) + "\n").encode("utf-8"), f"commentary note on {sid}", P.cid_of(root, rel) or p.stem)
    return {"ok": True, "chapter": P.cid_of(root, rel) or p.stem, "line": len(pre)}


def save_body(root: Path, chapter: str, line: int, sid: str, body: str) -> dict:
    p = P.chapter_file(root, chapter)
    try:
        lines = p.read_text(encoding="utf-8").rstrip("\n").split("\n")
    except OSError:
        return {"ok": False, "error": "No such chapter"}
    if not (0 <= line < len(lines)) or not (m := LEMMA_RE.match(lines[line])) or m.group(3) != sid:
        return {"ok": False, "error": "The commentary changed meanwhile: reload and try again"}
    j = line + 1
    while j < len(lines) and not HEAD_RE.match(lines[j]):
        j += 1
    mid = [""] + ([body.strip(), ""] if body.strip() else [])
    new = lines[:line + 1] + mid + lines[j:]
    while new and not new[-1].strip():
        new.pop()
    import undo as UN
    UN.write(root, p, ("\n".join(new) + "\n").encode("utf-8"), f"edited the commentary note on {sid}", chapter, 300)
    return {"ok": True}


def remove(root: Path, chapter: str, line: int, sid: str) -> dict:
    """Take a commentary note out of its chapter: the lemma heading and the note under it, up to the next heading.
    One undoable edit (undo.py); returns its id."""
    import undo as UN
    p = P.chapter_file(root, chapter)
    try:
        lines = p.read_text(encoding="utf-8").rstrip("\n").split("\n")
    except OSError:
        return {"ok": False, "error": "No such chapter"}
    if not (0 <= line < len(lines)) or not (m := LEMMA_RE.match(lines[line])) or m.group(3) != sid:
        return {"ok": False, "error": "The commentary changed meanwhile: reload and try again"}
    j = line + 1
    while j < len(lines) and not HEAD_RE.match(lines[j]):
        j += 1
    before = lines[:line]
    while before and not before[-1].strip():
        before.pop()
    after = lines[j:]
    new = before + ([""] if before and after else []) + after
    uid = UN.write(root, p, ("\n".join(new) + "\n").encode("utf-8"), f"commentary note on {sid} removed", chapter)
    return {"ok": True, "undo": uid}


# ------------------------------------------------------------------ routes
def _g(d: dict, k: str) -> str:
    return (d.get(k) or [""])[0]


def route_get(S, v: dict, path: str, q: dict):
    root = Path(v["path"])
    if path == "/commentary/peek":
        return peek(root, _g(q, "id"), _g(q, "words"))
    if path == "/commentary/check":
        return {"ok": True, "problems": [{k: x[k] for k in ("chapter", "line", "id", "words", "problem", "why")} for x in problems(root)]}
    return None


def route_post(S, v: dict, path: str, form: dict):
    root = Path(v["path"])
    if path == "/commentary/add":
        return add(root, _g(form, "id"), _g(form, "words"), _g(form, "body"))
    if path == "/commentary/save":
        try:
            ln = int(_g(form, "line"))
        except ValueError:
            return {"ok": False, "error": "Which note?"}
        return save_body(root, _g(form, "chapter"), ln, _g(form, "id"), _g(form, "body"))
    if path == "/commentary/remove":
        try:
            ln = int(_g(form, "line"))
        except ValueError:
            return {"ok": False, "error": "Which note?"}
        return remove(root, _g(form, "chapter"), ln, _g(form, "id"))
    return None
