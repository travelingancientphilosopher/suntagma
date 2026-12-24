#!/usr/bin/env python3
"""
facing_import.py --- bring back a facing part's Word table (made by facing_docx.py, edited in Word): each row goes
into its own file by the number in its first column, the original's column into <part>.<left>.md and the
translation's into <part>.<right>.md.

    python3 facing_import.py --part text/01-prologue --docx returned.docx [--apply] [--json]

A row whose text is the same as before (pandoc's reading of both, footnote names and formatting spans aside) keeps
its Markdown exactly as it was; a changed row takes the Word text, keeping the row's earlier comments. New Word
comments become <!-- REVIEW ... --> blocks after their paragraph, in the side they were made in. Tracked changes are
taken as accepted (insertions kept, deletions dropped). A filled-in empty cell adds that paragraph to its side.

Without --apply nothing is overwritten: the new text goes to text/<part>.<lang>_reviewed.md beside each changed file.
With --apply the side files themselves are rewritten (the app's "Use these"; the old text stays in Git).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import facing_model as FM  # noqa: E402
from facing_pdf import FROM  # noqa: E402

MD_OUT = "markdown-bracketed_spans-native_spans-raw_html-raw_attribute-smart"
REVIEW_RE = re.compile(r"<!--\s*REVIEW\b.*?-->", re.S)


def pandoc(args: list[str], text: str | None = None) -> str:
    r = subprocess.run(["pandoc", *args], input=text, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise SystemExit("pandoc failed:\n" + r.stderr)
    return r.stdout


# ------------------------------------------------------------------ the AST
def stringify(x) -> str:
    if isinstance(x, dict):
        t = x.get("t")
        if t == "Str":
            return x["c"]
        if t in ("Space", "SoftBreak", "LineBreak"):
            return " "
        if t == "Note":
            return ""
        return stringify(x.get("c"))
    if isinstance(x, list):
        return "".join(stringify(i) for i in x)
    return ""


def _span_classes(el) -> list:
    return el["c"][0][1] if el.get("t") == "Span" else []


def clean_inlines(inls: list, comments: list, open_: dict) -> list:
    """Accept tracked changes and lift Word comments out of a list of inlines. `open_` maps a comment id to its record
    while its range is open, so the anchor text can be collected."""
    out = []
    for el in inls:
        t = el.get("t")
        if t == "Span":
            attr, content = el["c"]
            cls, kv = attr[1], dict(attr[2])
            if "comment-start" in cls:
                rec = {"id": attr[0], "author": kv.get("author", ""), "date": kv.get("date", ""),
                       "text": stringify(content).strip(), "anchor": ""}
                comments.append(rec)
                open_[attr[0]] = rec
                continue
            if "comment-end" in cls:
                open_.pop(attr[0], None)
                continue
            if "deletion" in cls or "paragraph-deletion" in cls:
                continue
            if "insertion" in cls or "paragraph-insertion" in cls:
                out += clean_inlines(content, comments, open_)
                continue
            el = {"t": "Span", "c": [attr, clean_inlines(content, comments, open_)]}
        elif t == "Note":
            el = {"t": "Note", "c": clean_blocks(el["c"], [], {})}
        elif isinstance(el.get("c"), list) and t in ("Emph", "Strong", "Strikeout", "Superscript", "Subscript",
                                                       "SmallCaps", "Underline"):
            el = {"t": t, "c": clean_inlines(el["c"], comments, open_)}
        for rec in open_.values():
            rec["anchor"] += stringify(el)
        out.append(el)
    return out


def clean_blocks(blocks: list, comments_out: list, open_: dict) -> list:
    """Blocks of one cell without tracked-change and comment marks; after each paragraph that had comments, a
    RawBlock with them in the REVIEW format."""
    out = []
    for b in blocks:
        t = b.get("t")
        if t in ("Para", "Plain"):
            got: list = []
            inl = clean_inlines(b["c"], got, open_)
            if inl or not got:
                out.append({"t": t, "c": inl})
            for c in got:
                comments_out.append(c)
                out.append({"t": "RawBlock", "c": ["html", review_block(c)]})
        elif t == "BlockQuote":
            out.append({"t": t, "c": clean_blocks(b["c"], comments_out, open_)})
        elif t == "Div":
            out.append({"t": t, "c": [b["c"][0], clean_blocks(b["c"][1], comments_out, open_)]})
        elif t in ("BulletList", "OrderedList"):
            items = b["c"] if t == "BulletList" else b["c"][1]
            items = [clean_blocks(i, comments_out, open_) for i in items]
            out.append({"t": t, "c": items if t == "BulletList" else [b["c"][0], items]})
        else:
            out.append(b)
    return out


def review_block(c: dict) -> str:
    anchor = re.sub(r"\s+", " ", c["anchor"]).strip().replace('"', "'")
    if len(anchor) > 80:
        anchor = anchor[:77].rsplit(" ", 1)[0] + "..."
    head = f'<!-- REVIEW anchored to: "{anchor}"' if anchor else "<!-- REVIEW"
    text = c["text"].replace("-->", "—>")
    return f"{head}\n- **{c['author'] or 'Word'}** ({c['date']}): {text}\n-->"


def read_table(docx: Path) -> tuple[dict, list]:
    """-> ({id: (left blocks, right blocks, left comments, right comments)}, ids in table order)."""
    ast = json.loads(pandoc([str(docx), "-f", "docx", "--track-changes=all", "-t", "json"]))
    rows, order = {}, []
    for b in ast["blocks"]:
        if b.get("t") != "Table":
            continue
        _attr, _cap, _specs, head, bodies, _foot = b["c"]
        hrows = head[1]
        if not hrows or stringify(hrows[0][1][0][4]).strip() != "§":
            continue
        for body in bodies:
            for r in body[3]:
                cells = r[1]
                if len(cells) < 3:
                    continue
                rid = stringify(cells[0][4]).strip()
                if not FM.ID_RE.match(rid):
                    continue
                lc, rc = [], []
                lb = clean_blocks(cells[1][4], lc, {})
                rb = clean_blocks(cells[2][4], rc, {})
                rows[rid] = (lb, rb, lc, rc)
                order.append(rid)
    return {"api": ast["pandoc-api-version"], "rows": rows}, order


# ------------------------------------------------------------------ Markdown both ways
def blocks_to_md(api, per_id: dict) -> dict:
    """{id: blocks} -> {id: Markdown}, in one pandoc run. Footnotes are named <id>-1, <id>-2 ... and kept inside."""
    if not per_id:
        return {}
    doc = {"pandoc-api-version": api, "meta": {}, "blocks": []}
    for rid, blocks in per_id.items():
        doc["blocks"].append({"t": "Div", "c": [[rid, ["facing-cell"], []], blocks or [{"t": "Plain", "c": []}]]})
    md = pandoc(["-f", "json", "-t", "markdown", "--wrap=none", "--reference-location=block"], json.dumps(doc))
    return split_divs(md)


def split_divs(md: str) -> dict:
    """Pandoc's Markdown of a run of `::: {#id .facing-cell}` divs (each followed by its notes) -> {id: inner text},
    with each div's notes moved inside and renamed."""
    out = {}
    parts = re.split(r"^:{3,}\s*\{#([^\s}]+) \.facing-cell\}\s*$", md, flags=re.M)
    for i in range(1, len(parts), 2):
        rid, chunk = parts[i], parts[i + 1]
        m = list(re.finditer(r"^:{3,}\s*$", chunk, flags=re.M))
        if not m:
            out[rid] = chunk.strip()
            continue
        close = m[-1]                                       # the div's own close (any nested div closes before it)
        inner, notes = chunk[:close.start()], chunk[close.end():]
        body = inner.strip("\n")
        if notes.strip():
            body = body + "\n\n" + notes.strip("\n")
        keys = []
        for k in re.findall(r"\[\^([^\]\s]+)\]", body):
            if k not in keys:
                keys.append(k)
        for n, k in enumerate(keys, 1):
            body = body.replace(f"[^{k}]", f"[^@@{rid}-{n}]")
        out[rid] = body.replace("[^@@", "[^").strip()
    return out


def canonical_many(texts: dict) -> dict:
    """{id: Markdown} -> {id: a form for comparing}: comments out, formatting spans out, notes numbered in order,
    hard line breaks and whitespace folded. One pandoc run for them all."""
    if not texts:
        return {}
    src = "\n\n".join(f"::: {{#{k} .facing-cell}}\n{REVIEW_RE.sub('', v).strip() or ' '}\n:::" for k, v in texts.items())
    md = pandoc(["-f", FROM, "-t", MD_OUT, "--wrap=none", "--reference-location=block"], src)
    out = {}
    for k, v in split_divs(md).items():
        v = re.sub(r"\\\n", " ", v)
        out[k] = re.sub(r"\s+", " ", v).strip()
    return out


def reviews(text: str) -> list[str]:
    return [m.group(0) for m in REVIEW_RE.finditer(text)]


def review_key(block: str) -> tuple:
    m = re.search(r"-\s+\*\*(.+?)\*\*\s+\([^)]*\):\s*(.*)", block, re.S)
    return (m.group(1).strip(), re.sub(r"\s+", " ", m.group(2).replace("-->", "")).strip()) if m else ("", block)


def strip_heading(md: str) -> str:
    return re.sub(r"^\*\*(.*)\*\*$", r"\1", md.strip())


def merge_side(side: FM.Side, imported: dict, order: list, which: str) -> tuple[str, dict]:
    """New text of one side file and a report {changed, added, comments}."""
    text = side.text()
    both = [k for k in imported if side.get(k) and side.get(k).kind == "p"]
    c_old = canonical_many({k: side.get(k).text for k in both})
    c_new = canonical_many({k: imported[k]["md"] for k in both})
    rep = {"changed": [], "added": [], "comments": 0, "missing_in_word": []}
    cur = side
    prev = None
    for rid in order:
        new = imported.get(rid)
        b = cur.get(rid)
        if new is None:
            prev = rid if b else prev
            continue
        body = new["md"]
        if b is None:
            plain = REVIEW_RE.sub("", body).strip()
            if plain:
                after = prev if prev and cur.get(prev) else None
                text = FM.insert_block(cur, rid, after, body)
                cur = FM.parse_text(text, side.path)
                rep["added"].append(rid)
                rep["comments"] += len(reviews(body))
                prev = rid
            continue
        if b.kind == "h":
            nt = strip_heading(REVIEW_RE.sub("", body))
            if nt and re.sub(r"\s+", " ", nt) != re.sub(r"\s+", " ", b.text.strip()):
                text = FM.set_block(cur, rid, nt)
                cur = FM.parse_text(text, side.path)
                rep["changed"].append(rid)
            prev = rid
            continue
        old_reviews = reviews(b.text)
        known = {review_key(r) for r in old_reviews}
        new_reviews = [r for r in reviews(body) if review_key(r) not in known]
        if b.untranslated and not REVIEW_RE.sub("", body).strip():
            pass
        elif c_old.get(rid) != c_new.get(rid):
            nt = REVIEW_RE.sub("", body).strip()
            nt = re.sub(r"\n{3,}", "\n\n", nt)
            # notes: keep the earlier names when the count matches
            old_keys = list(dict.fromkeys(re.findall(r"\[\^([^\]\s]+)\]", b.text)))
            new_keys = list(dict.fromkeys(re.findall(r"\[\^([^\]\s]+)\]", nt)))
            if len(old_keys) == len(new_keys):
                for o, n_ in zip(old_keys, new_keys):
                    nt = nt.replace(f"[^{n_}]", f"[^@@{o}]")
                nt = nt.replace("[^@@", "[^")
            nt = "\n\n".join([nt] + old_reviews + new_reviews)
            text = FM.set_block(cur, rid, nt)
            cur = FM.parse_text(text, side.path)
            rep["changed"].append(rid)
        elif new_reviews:
            text = FM.set_block(cur, rid, b.text.rstrip() + "\n\n" + "\n\n".join(new_reviews))
            cur = FM.parse_text(text, side.path)
        rep["comments"] += len(new_reviews)
        prev = rid
    rep["missing_in_word"] = [i for i in side.ids if i not in imported]
    return text, rep


def run(root: Path, part: str, docx: Path, apply: bool) -> dict:
    st = FM.settings(root)
    part = part if "/" in part else f"{st['text']}/{part}"
    lf, rf = FM.part_files(root, part, st)
    left, right = FM.read_side(lf), FM.read_side(rf)
    data, order = read_table(docx)
    if not order:
        return {"ok": False, "error": "No facing table in this Word file (a table whose first column is headed §)."}
    api, rows = data["api"], data["rows"]
    marks = lambda d: {k: FM.ED_WORD_RE.sub(lambda m: f"[{m.group(1)}]{{.ed}}", x) for k, x in d.items()}  # noqa: E731
    lmd = marks(blocks_to_md(api, {k: v[0] for k, v in rows.items()}))      # an edition's numbers back as marks
    rmd = marks(blocks_to_md(api, {k: v[1] for k, v in rows.items()}))
    out = {"ok": True, "part": part, "rows": len(order), "sides": {}, "files": []}
    for which, side, md, path in (("left", left, lmd, lf), ("right", right, rmd, rf)):
        imported = {k: {"md": v} for k, v in md.items() if v.strip() or side.get(k)}
        text, rep = merge_side(side, imported, order, which)
        rep["name"] = st[f"{which}-name"]
        out["sides"][which] = rep
        if text != side.text():
            dest = path if apply else path.with_name(path.name[:-3] + "_reviewed.md")
            dest.write_text(text, encoding="utf-8")
            out["files"].append(str(dest.relative_to(root)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=None)
    ap.add_argument("--part", required=True)
    ap.add_argument("--docx", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = Path(a.root or os.environ.get("VOLUME_ROOT") or ".").resolve()
    docx = Path(a.docx).expanduser()
    if not docx.is_absolute():
        docx = (Path.cwd() / docx).resolve()
    res = run(root, a.part, docx, a.apply)
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res["ok"] else 1
    if not res["ok"]:
        print(res["error"])
        return 1
    for which, rep in res["sides"].items():
        bits = []
        if rep["changed"]:
            bits.append("changed " + ", ".join(rep["changed"]))
        if rep["added"]:
            bits.append("added " + ", ".join(rep["added"]))
        if rep["comments"]:
            bits.append(f"{rep['comments']} new comment{'s' if rep['comments'] != 1 else ''}")
        print(f"{rep['name']}: {'; '.join(bits) or 'no changes'}")
    for f in res["files"]:
        print(f"wrote {f}")
    if not res["files"]:
        print("Nothing to bring in: the Word file matches the text.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
