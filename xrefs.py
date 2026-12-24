"""Cross-references across the whole book: what can be pointed at, and a peek at what a link points to.

    GET /xref/targets             every heading and marked place in every chapter, and every section of a facing text
    GET /xref/peek?id=<link id>[&words=]   what `[..](#id)` points to: a facing section (both sides), a heading or a marked place

A link is plain Markdown: `[1.3](#1.3)` for a section of the text (the PDF prints it as page.line), `[words](#heading-id)`
for a heading's words, `p. [xxx](#pg-key)` for the page of a heading or a marked place (pageref.lua fills it in).
"""
from __future__ import annotations

import re
from pathlib import Path

import paths as P
import plainmd as PM

HEAD_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*(\{([^}~+=>-][^}]*)\})?\s*$")   # {~~..~~} is a suggestion, not attributes
MARK_RE = re.compile(r"\[\]\{#pg-([\w:.-]+)\}")


def auto_id(t: str) -> str:
    """pandoc's automatic identifier for a heading."""
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    s = re.sub(r"\[\^[^\]]+\]", "", s)
    s = re.sub(r"[*_`]", "", s).lower()
    s = re.sub(r"[^\w\s.-]", "", s, flags=re.U).strip()
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"^[^a-zA-ZÀ-\U0010FFFF]+", "", s)
    return s or "section"


def plain(md: str) -> str:
    return PM.plain(md)


def _chapters(root: Path) -> list[tuple[str, Path]]:
    out = []
    for f in P.chapter_files(root):
        if f.name.startswith("_") or f.stem.endswith("_reviewed") or f.stem.endswith("_merged"):
            continue
        cid = P.cid_of(root, f.relative_to(root).as_posix())
        if cid:
            out.append((cid, f))
    return out


def _title(text: str, cid: str) -> str:
    m = re.search(r"^title:\s*[\"']?(.*?)[\"']?\s*$", text.split("\n---", 1)[0] if text.startswith("---") else "", re.M)
    return plain(m.group(1)) if m else cid


def _scan(text: str):
    """(kind, id, words, line, level) for each heading and marked place, outside front matter and comments."""
    lines = text.split("\n")
    i = 0
    if lines and lines[0].strip() == "---":
        i = 1
        while i < len(lines) and lines[i].strip() not in ("---", "..."):
            i += 1
        i += 1
    in_c = False
    seen: set = set()

    for n in range(i, len(lines)):
        ln = lines[n]
        if in_c:
            if "-->" in ln:
                in_c = False
            continue
        if ln.lstrip().startswith("<!--") and "-->" not in ln:
            in_c = True
            continue
        h = HEAD_RE.match(ln)
        if h:
            attrs = h.group(4) or ""
            m = re.search(r"#([\w:.-]+)", attrs)
            hid = m.group(1) if m else auto_id(h.group(2))
            k, x = hid, 1
            while k in seen:
                k = f"{hid}-{x}"
                x += 1
            seen.add(k)
            yield "heading", k, plain(h.group(2)), n, len(h.group(1))
        for m in MARK_RE.finditer(ln):
            if not m.group(1).endswith("-end"):
                yield "mark", m.group(1), plain(MARK_RE.sub("", ln))[:120], n, 0


def _after(root: Path, text: str, kind: str, n: int) -> list[dict]:
    """What the popup shows of a place: the first paragraph under a heading, or the paragraph a marked place is in."""
    import commentary as CM
    lines = text.split("\n")
    if kind == "heading":
        j = n + 1
        while j < len(lines) and not HEAD_RE.match(lines[j]):
            j += 1
        return CM.shown(root, "\n".join(lines[n + 1:j]))[:1]
    a = b = n
    while a > 0 and lines[a - 1].strip():
        a -= 1
    while b + 1 < len(lines) and lines[b + 1].strip():
        b += 1
    return CM.shown(root, "\n".join(lines[a:b + 1]))[:1]


def targets(root: Path) -> list[dict]:
    root = Path(root)
    out = []
    try:
        import commentary as CM
        secs = CM.sections(root)
    except Exception:
        secs = {}
    if secs:
        import facing_model as FM
        titles = {}
        for e in FM.read_contents(root):
            if e.kind == "facing":
                try:
                    titles[e.target] = FM.part_title(root, e)
                except Exception:
                    titles[e.target] = e.target
        for sid, s in sorted(secs.items(), key=lambda kv: kv[1]["n"]):
            if s.get("kind") == "h":
                continue
            out.append({"kind": "sec", "id": sid, "where": titles.get(s["part"], s["part"]), "part": s["part"],
                        "text": plain(s["left"])[:80], "text2": plain(s["right"])[:80]})
    for cid, f in _chapters(root):
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            continue
        t = _title(text, cid)
        for kind, k, words, line, lv in _scan(text):
            if kind == "heading" and re.search(r"\.lemma\b", text.split("\n")[line]):
                continue                                   # a lemma's heading: point at the text's section instead
            out.append({"kind": kind, "id": k, "chapter": cid, "where": t, "text": words, "level": lv})
    return out


def peek(root: Path, lid: str, words: str = "") -> dict:
    root = Path(root)
    lid = (lid or "").lstrip("#")
    try:
        import commentary as CM
        if lid in CM.sections(root):
            j = CM.peek(root, lid, words)
            j["kind"] = "sec"
            return j
    except Exception:
        pass
    key = re.sub(r"^(pgs|pg|pp)-", "", lid)
    for cid, f in _chapters(root):
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            continue
        for kind, k, title, line, _ in _scan(text):
            if k in (lid, key):
                snip = _after(root, text, kind, line)
                return {"ok": True, "kind": kind, "id": k, "chapter": cid, "where": _title(text, cid), "text": title,
                        "snippet": snip[0]["t"][:300] if snip else ""}
    return {"ok": False, "error": f"Nothing in the book has the id {lid}"}


def route_get(S, v: dict, path: str, q: dict):
    root = Path(v["path"])
    if path == "/xref/targets":
        return {"ok": True, "targets": targets(root)}
    if path == "/xref/peek":
        return peek(root, (q.get("id") or [""])[0], (q.get("words") or [""])[0])
    return None
