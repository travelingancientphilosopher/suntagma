#!/usr/bin/env python3
"""
Turn adjacent "Reply: ..." Word comments into real Word comment THREADS, and
mark resolved ones (`{{resolved}}` marker) as resolved.

review-comments.lua emits one Word comment per message of a
`<!-- REVIEW -->` block (pandoc cannot write reply links), giving every
reply after the first message the text prefix "Reply: " and an id in the
9000+ range, assigned consecutively within a thread. This post-processor
finds those replies, gives each comment a paragraph id, writes
word/commentsExtended.xml with `paraIdParent` pointing at the thread's
first comment, drops the now-redundant "Reply: " prefix, and registers
the new part -- exactly the structure Word itself writes, so Word (and
Google Docs / LibreOffice) show one collapsible thread instead of
separate comments.

Usage: python3 thread_comments.py <path.docx>      (modifies in place)
Called automatically from fix_table_cell_styles.py, which every docx
build already runs. Does nothing when there is no reply to thread.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
W15 = "http://schemas.microsoft.com/office/word/2012/wordml"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
REL_TYPE = "http://schemas.microsoft.com/office/2011/relationships/commentsExtended"
CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.commentsExtended+xml"
FIRST_REVIEW_ID = 9000  # review-comments.lua's id range
RESOLVED_MARK = "{{resolved}}"  # review-comments.lua puts this before the text of a resolved comment

COMMENT_RE = re.compile(r"<w:comment\b([^>]*)>(.*?)</w:comment>", re.S)
LAST_P_RE = re.compile(r"<w:p(?=[\s>/])")


def _text(body: str) -> str:
    return "".join(re.findall(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>", body))


def thread_comments_xml(xml: str):
    """Returns (new_comments_xml, commentsExtended_xml, n_replies), or
    (xml, None, 0) when there is nothing to thread."""
    found = list(COMMENT_RE.finditer(xml))
    infos = []
    for i, m in enumerate(found):
        cid = int(re.search(r'w:id="(\d+)"', m.group(1)).group(1))
        t = _text(m.group(2)).lstrip()
        resolved = cid >= FIRST_REVIEW_ID and t.startswith(RESOLVED_MARK)
        if resolved:
            t = t[len(RESOLVED_MARK):].lstrip()
        is_reply = cid >= FIRST_REVIEW_ID and t.startswith("Reply:")
        infos.append({"id": cid, "reply": is_reply, "resolved": resolved,
                      "para": f"{0x1A000000 + i + 1:08X}"})
    if not any(x["reply"] or x["resolved"] for x in infos):
        return xml, None, 0

    roots = sorted(x["id"] for x in infos if not x["reply"] and x["id"] >= FIRST_REVIEW_ID)
    parent_of = {}
    for x in infos:
        if x["reply"]:
            earlier = [r for r in roots if r < x["id"]]
            parent_of[x["id"]] = max(earlier) if earlier else None
    para_of = {x["id"]: x["para"] for x in infos}

    def rewrite(m):
        cid = int(re.search(r'w:id="(\d+)"', m.group(1)).group(1))
        info = next(x for x in infos if x["id"] == cid)
        body = m.group(2)
        if info["resolved"]:
            body = re.sub(r"(<w:t(?:\s[^>]*)?>)\s*\{\{resolved\}\}\s?", r"\1", body, count=1)
        if info["reply"]:
            body = re.sub(r"(<w:t(?:\s[^>]*)?>)\s*Reply:\s?", r"\1", body, count=1)
        last = None
        for last in LAST_P_RE.finditer(body):
            pass
        if last is not None:
            body = body[: last.end()] + f' w14:paraId="{info["para"]}"' + body[last.end():]
        return f"<w:comment{m.group(1)}>{body}</w:comment>"

    new_xml = COMMENT_RE.sub(rewrite, xml)
    root = re.search(r"<w:comments\b[^>]*>", new_xml)
    tag = root.group(0)
    extra = ""
    if "xmlns:w14=" not in tag:
        extra += f' xmlns:w14="{W14}"'
    if "xmlns:mc=" not in tag:
        extra += f' xmlns:mc="{MC}"'
    if "mc:Ignorable" not in tag:
        extra += ' mc:Ignorable="w14"'
    if extra:
        new_xml = new_xml.replace(tag, tag[:-1] + extra + ">", 1)

    lines = []
    for x in infos:
        parent = parent_of.get(x["id"]) if x["reply"] else None
        attr = f' w15:paraIdParent="{para_of[parent]}"' if parent is not None else ""
        done = "1" if x["resolved"] else "0"
        lines.append(f'<w15:commentEx w15:paraId="{x["para"]}"{attr} w15:done="{done}"/>')
    ext = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w15:commentsEx xmlns:mc="{MC}" xmlns:w15="{W15}" mc:Ignorable="w15">'
        + "".join(lines)
        + "</w15:commentsEx>"
    )
    return new_xml, ext, sum(1 for x in infos if x["reply"] or x["resolved"])


# ---- lists inside comments ---------------------------------------------------------------------
# review-comments.lua writes each list item of a comment as a line starting with
# U+E000 <level> <glyph> U+E001 (pandoc comments are a single paragraph of inlines). Here each such line becomes
# its own paragraph: hanging indent by nesting level, the glyph, a tab, then the item text.

ITEM_MARK = re.compile("\ue000(\\d+)([^\ue001]*)\ue001")
BR_RUN = re.compile(r"<w:r><w:br\s*/></w:r>")
ANNOT_RUN = re.compile(r"<w:r>(?:<w:rPr>(?:(?!</w:rPr>).)*</w:rPr>)?<w:annotationRef\s*/></w:r>", re.S)
EMPTY_RUN = re.compile(r"<w:r>(?:<w:rPr>(?:(?!</w:rPr>).)*</w:rPr>)?<w:t(?:\s[^>]*)?></w:t></w:r>", re.S)
INDENT_TW, HANG_TW = 360, 260           # twips per nesting level, and the hanging part (glyph + tab)


def itemize_comment_body(body: str) -> str:
    if "\ue000" not in body:
        return body
    m = re.match(r"(?s)\s*(<w:p\b[^>]*>)(<w:pPr>.*?</w:pPr>)?(.*)</w:p>\s*$", body)
    if not m:
        return body
    p_open, ppr, runs = m.group(1), m.group(2) or '<w:pPr><w:pStyle w:val="CommentText" /></w:pPr>', m.group(3)
    segs = BR_RUN.split(runs)
    groups: list[tuple[str, list[str]]] = []       # ("text", [segments]) | ("item", [segment])
    for seg in segs:
        kind = "item" if _text(seg).startswith("\ue000") else "text"
        if kind == "text" and groups and groups[-1][0] == "text":
            groups[-1][1].append(seg)
        else:
            groups.append((kind, [seg]))
    paras, prev_kind = [], None
    for kind, group in groups:
        if kind == "item":
            seg = group[0]
            mm = ITEM_MARK.search(seg)
            if not mm:
                paras.append(f"{p_open}{ppr}{seg}</w:p>")
                prev_kind = "text"
                continue
            lvl, glyph = int(mm.group(1)), mm.group(2)
            annot = "".join(ANNOT_RUN.findall(seg))
            rest = EMPTY_RUN.sub("", ANNOT_RUN.sub("", seg.replace(mm.group(0), "", 1)))
            before = 80 if prev_kind != "item" else 0
            ip = (f'<w:pPr><w:pStyle w:val="CommentText" /><w:spacing w:before="{before}" w:after="0"/>'
                  f'<w:ind w:left="{INDENT_TW * (lvl + 1)}" w:hanging="{HANG_TW}"/></w:pPr>')
            paras.append(f'<w:p>{ip}{annot}<w:r><w:t xml:space="preserve">{glyph}</w:t></w:r><w:r><w:tab /></w:r>{rest}</w:p>')
            prev_kind = "item"
        else:
            # the empty lines around a list become paragraph spacing instead
            parts = list(group)
            while parts and not _text(parts[0]).strip() and not ANNOT_RUN.search(parts[0]):
                parts.pop(0)
            while parts and not _text(parts[-1]).strip():
                parts.pop()
            if not parts:
                continue
            if prev_kind == "item":
                p2 = '<w:pPr><w:pStyle w:val="CommentText" /><w:spacing w:before="80"/></w:pPr>'
            else:
                p2 = ppr
            paras.append(f"{p_open if not paras else '<w:p>'}{p2}{(BR_RUN_STR).join(parts)}</w:p>")
            prev_kind = "text"
    return "".join(paras)


BR_RUN_STR = "<w:r><w:br /></w:r>"


def itemize_comments_xml(xml: str) -> str:
    return COMMENT_RE.sub(lambda m: f"<w:comment{m.group(1)}>{itemize_comment_body(m.group(2))}</w:comment>", xml)


def itemize_docx(docx_path: Path) -> int:
    """Turn marked list lines in comments.xml into indented paragraphs, in place. -> number of comments changed."""
    docx_path = Path(docx_path)
    with zipfile.ZipFile(docx_path) as zf:
        if "word/comments.xml" not in zf.namelist():
            return 0
        old = zf.read("word/comments.xml").decode("utf-8")
        if "\ue000" not in old:
            return 0
        new = itemize_comments_xml(old)
        n = len(COMMENT_RE.findall(old))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.docx"
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
                for item in zf.infolist():
                    data = zf.read(item.filename)
                    if item.filename == "word/comments.xml":
                        data = new.encode("utf-8")
                    dst.writestr(item, data)
            zf.close()
            shutil.move(str(out), docx_path)
    return n


def thread_docx(docx_path: Path) -> int:
    """Thread the replies in docx_path in place. Returns the number of
    replies threaded (0 = file untouched). Lists in comments are turned into
    indented paragraphs first (itemize_docx)."""
    docx_path = Path(docx_path)
    itemize_docx(docx_path)
    with zipfile.ZipFile(docx_path) as zf:
        names = zf.namelist()
        if "word/comments.xml" not in names or "word/commentsExtended.xml" in names:
            return 0
        new_comments, ext, n = thread_comments_xml(zf.read("word/comments.xml").decode("utf-8"))
        if not n:
            return 0
        ct = zf.read("[Content_Types].xml").decode("utf-8")
        rels = zf.read("word/_rels/document.xml.rels").decode("utf-8")
        ct = ct.replace("</Types>", f'<Override PartName="/word/commentsExtended.xml" ContentType="{CT}"/></Types>')
        rels = rels.replace("</Relationships>",
                            f'<Relationship Id="rIdCommentsEx" Type="{REL_TYPE}" Target="commentsExtended.xml"/></Relationships>')
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.docx"
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
                for item in zf.infolist():
                    data = zf.read(item.filename)
                    if item.filename == "word/comments.xml":
                        data = new_comments.encode("utf-8")
                    elif item.filename == "[Content_Types].xml":
                        data = ct.encode("utf-8")
                    elif item.filename == "word/_rels/document.xml.rels":
                        data = rels.encode("utf-8")
                    dst.writestr(item, data)
                dst.writestr("word/commentsExtended.xml", ext.encode("utf-8"))
            zf.close()
            shutil.move(str(out), docx_path)
    return n


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: thread_comments.py <path.docx>")
    n = thread_docx(Path(sys.argv[1]))
    print(f"{sys.argv[1]}: threaded {n} reply comment(s)", file=sys.stderr)


if __name__ == "__main__":
    main()
