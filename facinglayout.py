"""facinglayout.py --- the Layout screen of a facing translation: the paper and volume screen (layout.py: its page, style and
script), for the book, one part, or some of a part's sections.

What differs from a chapter's Layout:
  - what to export: the whole book, or a part (and in it, from one section to another);
  - a Translation group: facing pages or columns, line numbers, section numbers, another edition's numbers
    (project.yaml facing-*, saved by facing.layout_save);
  - the original's own font, and inner and outer margins, in Page and type (project.yaml `page:`);
  - the PDF is always LaTeX (reledmac, reledpar) and is previewed two pages at a time (spread);
  - Word and .odt: the original and then the translation, the other way round, section by section, or side by side; or the
    working table a co-translator edits and sends back (facing_docx.py). The other formats: facing_text.py.

Its requests go to the same addresses as a chapter's, with chapter=@book (layout.state, layout.run).
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

import exports as X
import facing as FC
import paths as P

FM = FC.FM


def _fs(st: dict) -> dict:
    """The options of each format, as layout.py's script wants them: {format: [[key, label, [[value, text], ...]], ...]}."""
    a, b = st["left-name"], st["right-name"]
    order = [["left", f"{a} first, then {b}"], ["right", f"{b} first, then {a}"]]
    each = ["sections", f"Section by section: {a}, then {b}"]
    side = ["table", "Side by side"]
    com = ["comments", "Comments", [["remove", "Leave out"], ["keep", "Keep, as Word comments"]]]
    return {
        "docx": [["arrange", "Arrangement", order + [each, ["table", "Side by side, as a table"], ["work", "Working table, to edit and bring back"]]], com],
        "odt": [["arrange", "Arrangement", order + [each, ["table", "Side by side, as a table"]]]],
        "epub": [["arrange", "Arrangement", [each] + order], ["split", "New file at", [["1", "Each part or chapter"], ["2", "Each section"]]]],
        "html": [["arrange", "Arrangement", [side, each] + order]],
        "md": [["arrange", "Arrangement", [each] + order], ["flavour", "Flavour", [["pandoc", "Pandoc"], ["commonmark", "CommonMark"], ["gfm", "GitHub"]]]],
    }


def _opts(st: dict, fmt: str, raw: str) -> dict:
    import exportfmt as EF
    try:
        o = json.loads(raw or "{}")
    except ValueError:
        o = {}
    o = o if isinstance(o, dict) else {}
    out = {}
    for k, _lab, vals in _fs(st).get(fmt, []):
        allowed = [x[0] for x in vals]
        out[k] = o.get(k) if o.get(k) in allowed else allowed[0]
    if fmt in ("epub", "html"):
        out.update({k: (o.get(k) if o.get(k) in vals else vals[0]) for k, vals in EF.READING.items()})
    return out


class Bad(ValueError):
    pass


def _scope(root: Path, st: dict, part: str, first: str, last: str) -> tuple[FM.Entry | None, str, str, str]:
    """(part or None for the book, first, last, the name of the exported file). Raises Bad with words for the page."""
    base = re.sub(r"[^\w.-]+", "-", st["short-name"] or st["name"] or root.name).strip("-")[:40] or "book"
    if not part:
        return None, "", "", base
    parts = [e for e in FM.read_contents(root) if e.kind == "facing"]
    e = next((x for x in parts if x.stem == part), None)
    if not e:
        raise Bad("There is no such part in the contents.")
    if first or last:
        try:
            FM.row_range(FM.pair(root, e.target)[2], first, last)
        except ValueError as ex:
            raise Bad(str(ex)[:1].upper() + str(ex)[1:] + ".")
    name = base + (f"-{e.stem}" if len(parts) > 1 or not (first or last) else "")
    if first or last:
        name += "-" + re.sub(r"[^\w.-]+", "-", f"{first or 'start'}-{last or 'end'}" if first != last else first)
    return e, first, last, name


def _output(root: Path, st: dict, fmt: str, o: dict, e, name: str) -> str:
    if fmt == "pdf":
        return f"build/pdf/{name}.pdf"
    if fmt == "docx":
        if o["arrange"] == "work":
            e = e or _only_part(root)
            return f"build/docx/{e.stem}-facing.docx" if e else ""
        tail = {"left": "manuscript", "right": "manuscript-translation-first", "sections": "by-section", "table": "side-by-side"}[o["arrange"]]
        return f"build/docx/{name}-{tail}{'-comments' if o['comments'] == 'keep' else ''}.docx"
    if fmt == "latex":
        return f"build/latex/{name}.tex"
    d, ext = {"odt": ("odt", "odt"), "epub": ("epub", "epub"), "html": ("html", "html"), "md": ("md", "md")}[fmt]
    return f"build/{d}/{name}.{ext}"


def _only_part(root: Path):
    parts = [e for e in FM.read_contents(root) if e.kind == "facing"]
    return parts[0] if len(parts) == 1 else None


def _sources(root: Path, st: dict) -> float:
    files = [root / "project.yaml", FM.contents_file(root), root / st["bibliography"]]
    for x in FM.read_contents(root):
        files += FM.part_files(root, x.target, st) if x.kind == "facing" else [root / x.target] if x.kind == "chapter" else []
    return max((f.stat().st_mtime for f in files if f.exists()), default=0)


def _args(q: dict) -> tuple:
    g = lambda k: (q.get(k) or [""])[0].strip()  # noqa: E731
    return g("fmt") or "pdf", g("part"), g("from"), g("to"), g("opts")


def state(S, v: dict, q: dict) -> dict:
    import layout as LY
    root = Path(v["path"])
    st = FM.settings(root)
    fmt, part, first, last, raw = _args(q)
    if fmt not in FORMATS:
        return {"ok": False, "error": "unknown format"}
    try:
        e, first, last, name = _scope(root, st, part, first, last)
    except Bad as ex:
        return {"ok": False, "error": str(ex), "files": {}, "jobs": []}
    src = _sources(root, st)
    files = {}
    for k in {"pdf", fmt}:
        rel = _output(root, st, k, _opts(st, k, raw if k == fmt else ""), e, name)
        p = root / rel
        if rel and p.is_file():
            m = p.stat().st_mtime
            files[k] = {"path": rel, "when": time.strftime("%-d %b, %H:%M", time.localtime(m)), "stale": m < src, "t": int(m * 1000)}
            ex = root / "exports" / p.name
            if ex.exists() and ex.stat().st_mtime >= m - 2:
                files[k]["export"] = f"exports/{p.name}"
            if ex.exists():                                    # as it was last saved: a preview since does not change it
                t = ex.stat().st_mtime
                files[k]["saved"] = {"path": f"exports/{p.name}", "when": time.strftime("%-d %b, %H:%M", time.localtime(t)), "stale": t < src}
    jobs = [{"id": j["id"], "title": j["title"], "status": j["status"], "output": j["output"]}
            for j in X.jobs_of(root) if j["status"] == "running" and j["title"].endswith("— the book")]
    return {"ok": True, "files": files, "jobs": jobs, "src": int(src), "soffice": bool(LY._soffice()), "recent": X.recent(root)}


FORMATS = {"pdf": "PDF", "docx": "Word file", "odt": ".odt file", "epub": "EPUB", "html": "Web page", "latex": "LaTeX source", "md": "Markdown"}


def command(root: Path, fmt: str, part: str, first: str, last: str, raw: str, csl: str) -> tuple[list[str], str]:
    """(command, output path) for one export. Raises Bad."""
    import exportfmt as EF
    st = FM.settings(root)
    if fmt not in FORMATS:
        raise Bad("Unknown format.")
    e, first, last, name = _scope(root, st, part, first, last)
    o = _opts(st, fmt, raw)
    out = _output(root, st, fmt, o, e, name)
    if fmt == "pdf":
        cmd = ["make", "facing-pdf", f"OUT={out}"]
        cmd += [f"PART={e.target}"] if e else []
        return cmd + [f"{k}={x}" for k, x in (("FROM", first), ("TO", last), ("CSLFILE", csl)) if x], out
    scope = (["--part", e.target] if e else []) + (["--from", first] if first else [])
    if fmt == "latex":
        return ["python3", "scripts/facing/facing_pdf.py", "--tex-only", "--out", out, *scope, *(["--to", last] if last else []),
                *(["--csl", csl] if csl else [])], out
    if fmt == "docx" and o["arrange"] == "work":
        e = e or _only_part(root)
        if not e:
            raise Bad("The working table is made for one part: choose it under “What to export”.")
        return ["make", "facing-docx", f"PART={e.target}"], out
    to = {"docx": "docx", "odt": "odt", "epub": "epub3", "html": "html5",
          "md": {"pandoc": "markdown-citations", "commonmark": "commonmark_x", "gfm": "gfm"}.get(o.get("flavour"), "")}[fmt]
    cmd = ["python3", "scripts/facing/facing_text.py", "--to", to, "--arrange", o["arrange"], *scope, *(["--to-section", last] if last else [])]
    if csl:
        cmd += ["--csl", csl]
    if fmt == "docx":
        cmd += ["--comments", o["comments"]]
    if fmt in ("epub", "html"):
        (root / "build" / "layout").mkdir(parents=True, exist_ok=True)
        css = root / EF._css(root, f"book-{fmt}", o)
        if o["arrange"] == "table":                          # two columns need about twice the line length
            css.write_text(css.read_text(encoding="utf-8") + "body{max-width:" + {"n": "60em", "m": "72em", "w": "88em"}[o["width"]] + "}\n", encoding="utf-8")
        cmd += ["--css", str(css), "--notes", o["notes"]] + (["--toc"] if o["toc"] == "yes" else [])
    if fmt == "epub":
        cmd += ["--split", o["split"]]
    if fmt == "md":
        cmd += ["--template", EF._md_template(root, "book")]
    return cmd + ["--out", out], out


def run(S, v: dict, form: dict) -> dict:
    root = Path(v["path"])
    fmt, part, first, last, raw = _args(form)
    csl = (form.get("csl") or [""])[0]
    if csl and csl not in {c["file"] for c in X._styles(S, root)["styles"] if c["class"] == "in-text"}:
        return {"ok": False, "error": "unknown citation style"}
    try:
        cmd, out = command(root, fmt, part, first, last, raw, csl)
    except Bad as ex:
        return {"ok": False, "error": str(ex)}
    jid = X.start_job(f"{FORMATS[fmt]} — the book", cmd, root, S.tool_env(root), output=out, back=("/facing-layout", "Layout"),
                      keep=(form.get("preview") or [""])[0] != "1")
    return {"ok": True, "job": jid, "output": out}


SPREAD = r"""\documentclass{article}
\usepackage{graphicx}\usepackage{pdfpages}
\newsavebox\pg\sbox\pg{\includegraphics{%(f)s}}
\usepackage[margin=0pt]{geometry}
\geometry{paperwidth=2\wd\pg,paperheight=\ht\pg}
\begin{document}\includepdf[pages={{},-},nup=2x1,noautoscale]{%(f)s}\end{document}
"""


def spread(S, root: Path, pdf: Path) -> dict:
    """A facing PDF as it lies open, two pages side by side (page 1 on the right), for the preview."""
    import shutil
    d = root / "build" / "_preview"
    out = d / f"{pdf.stem}-open.pdf"
    if not out.exists() or out.stat().st_mtime < pdf.stat().st_mtime:
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf, d / "_open-in.pdf")                 # a name LaTeX reads without trouble
        (d / "_open.tex").write_text(SPREAD % {"f": "_open-in.pdf"}, encoding="utf-8")
        try:
            r = subprocess.run(["pdflatex", "-interaction=batchmode", "-halt-on-error", "_open.tex"], cwd=d, env=S.tool_env(root),
                               capture_output=True, timeout=90)
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "error": "could not make the two-page view"}
        if r.returncode or not (d / "_open.pdf").exists():
            return {"ok": False, "error": "could not make the two-page view"}
        (d / "_open.pdf").replace(out)
    return {"ok": True, "pdf": str(out.relative_to(root)), "when": int(out.stat().st_mtime)}


CSS = """
#bkset{display:flex;flex-direction:column;gap:8px}#bkset .fld select{flex:1}#bkrange{display:grid;grid-template-columns:1fr 1fr;gap:10px}#set #bkrange .fld>span{flex:0 0 auto}
.four{display:grid;grid-template-columns:repeat(4,1fr);gap:6px}.four label{display:flex;flex-direction:column;gap:2px;font-size:12px;color:#6A7178}
.four input{width:100%;box-sizing:border-box;border:1px solid #D6CFC0;border-radius:7px;padding:5px 7px;background:#fff;font:inherit;font-size:13px;min-height:0}
"""

JS = r"""
// a manuscript in Word has defaults of its own (facing_text.word_reference)
function bookFirst(k){if(FMT!=='docx')return '';const a=fo('arrange'),ms=a!=='work'&&a!=='table';
 return k==='line-spacing'&&ms?'double, a manuscript':k==='size'&&a!=='work'?(ms?'12 pt, a manuscript':'11 pt'):''}
function bookMargins(){const e=$('#pg-margins'),box=$('#bkmar'),four=FMT==='pdf';box.style.display=four?'':'none';e.closest('.fld').style.display=four?'none':'';if(!four)return;
 const v=mm4(e.value),sh=PGW==='page'?['','','','']:mm4(PG.page.margins),us=usual().mm||[];   // empty: what the margin is then, in gray
 [...box.querySelectorAll('input')].forEach((i,n)=>{i.placeholder=sh[n]||us[n]||'';i.title=(sh[n]?'The shared setting: ':'The default: ')+(i.placeholder||'?')+' mm';if(document.activeElement!==i)i.value=v[n]})}
function bookDraw(){$('#bkrange').style.display=BK.part&&!(FMT==='docx'&&fo('arrange')==='work')?'':'none';const tex=FMT==='pdf'||FMT==='latex',work=FMT==='docx'&&fo('arrange')==='work';
 $$('#groups [data-f]').forEach(e=>{const k=e.dataset.f,on=k==='facing-lock-left'?work:['facing-linecount','facing-lineevery'].includes(k)?tex&&$('#groups [data-f="facing-linenumbers"]').value!=='none':['facing-pages','facing-linenumbers','facing-sectionspace','facing-titles','facing-edges','facing-headers'].includes(k)?tex:!work;e.closest('.fld').style.display=on?'':'none'});
 [['facing-ids','In the outer margin','Shown'],['facing-edition','In the margin','Shown, in small brackets']].forEach(([k,p,o])=>{const s=$('#groups [data-f="'+k+'"]');s.options[0].textContent=tex?p:o;s.options[1].hidden=!tex&&s.value!=='inline'});   // a margin only on the PDF's pages
 const c=$('#fopts [data-o=comments]');if(c)c.style.display=work?'none':'';pgsShow(PAGES(FMT)&&!work);$('#worknote').style.display=work?'':'none';$('#idxnote').style.display=tex||work||BK.part||!CFG.index?'none':'';pgDraw()}
function bookSpread(B,f,u){if($('#groups [data-f="facing-pages"]').value!=='facing')return false;B.innerHTML='<p class=by style="padding:40px;text-align:center;flex:1">Opening the pages…</p>';
 fetch(A('/layout/pages?p='+encodeURIComponent(f.path))).then(r=>r.json()).then(j=>{if(shownPdf!==u)return;B.innerHTML='';const fr=document.createElement('iframe');fr.title='PDF preview';fr.src=j.ok?A('/file?p='+encodeURIComponent(j.pdf)+'&t='+j.when):u;B.append(fr)}).catch(()=>{shownPdf=''});return true}
function bookInit(){const P=$('#bkpart'),F=$('#bkfrom'),T=$('#bkto'),ids=()=>{$('#bkids').innerHTML='';(CFG.ids[BK.part]||[]).forEach(i=>{const o=document.createElement('option');o.value=i;$('#bkids').append(o)})};
 const q=new URLSearchParams(location.search).get('part');if(q&&[...P.options].some(o=>o.value===q)){P.value=q;BK.part=q}ids();
 const ch=()=>{$('#jobline').textContent='';if(P.value!==BK.part){F.value='';T.value=''}BK.part=P.value;BK.from=F.value.trim();BK.to=T.value.trim();ids();draw()};
 [P,F,T].forEach(e=>e.onchange=ch);[F,T].forEach(e=>e.onkeydown=x=>{if(x.key==='Enter'){x.preventDefault();e.blur()}});
 $$('#groups [data-f]').forEach(e=>{let was=e.value;e.onchange=async()=>{let v=e.value;
  if(v==='?'){e.value=was;v=await askText('Space before each section: a number of lines, such as 0.75, or a measure, such as 4mm or 6pt.',/^[0-9]/.test(was)?was:'','Use it');if(v===null||!v.trim())return;v=v.trim().toLowerCase().replace(',','.')}
  const j=await post('/facing-layout/save',{[e.dataset.f]:v});$('#trmsg').textContent=j.ok?'':j.error;if(!j.ok){e.value=was;return}
  if(![...e.options].some(o=>o.value===v)){const o=document.createElement('option');o.value=v;o.textContent=v+(/[a-z]/.test(v)?'':' lines');e.insertBefore(o,e.lastElementChild)}
  e.value=was=v;shownPdf='';draw();if(AUTO&&ST&&ST.files.pdf)go({fmt:'pdf'},'Updating the preview',true)}});
 $$('#rdset [data-r]').forEach(e=>e.addEventListener('change',()=>refresh()));
 $$('#bkmar input').forEach(i=>{i.onchange=()=>{const v=[...$$('#bkmar input')].map(x=>x.value.trim());const m=$('#pg-margins');$('#pgmsg').textContent='';
  if(v.some(x=>x&&!mm(x))){$('#pgmsg').innerHTML='<span class=err>A margin is a number of millimeters, such as 25 (or 2.5cm). Leave it empty for the default.</span>';return}
  m.value=v.some(x=>x)?v.map(x=>x?mm(x)+'mm':'auto').join(' '):'';m.onchange()};i.onkeydown=x=>{if(x.key==='Enter'){x.preventDefault();i.blur()}}})}
"""


# the translation's settings in their groups, with the short names they have there
SHORT = {"facing-pages": "Arrangement", "facing-headers": "Page numbers", "facing-edges": "Right edge", "facing-sectionspace": "Space before",
         "facing-titles": "Titles", "facing-ids": "Paragraphs", "facing-linenumbers": "Lines", "facing-lineevery": "Lines every", "facing-linecount": "Lines restart",
         "facing-edition": "Other edition", "facing-lock-left": "Word table"}


def _groups(LY, S, st: dict, tr: dict, csl: str) -> str:
    """Page, Type, Sections, Numbers, Text, More: the translation's settings and `page:` together, by what they change."""
    G, PG = LY.grp, LY.PG
    a = S.e(st["left-name"])
    four = ("<div id=bkmar><div class=by style='margin-bottom:3px'>Margins (mm)</div><div class=four>"
            + "".join(f"<label>{x}<input inputmode=decimal spellcheck=false></label>" for x in ("Top", "Bottom", "Inner", "Outer")) + "</div></div>")
    ofont = (f"<label class=fld><span>{a} font</span><input id=pg-ofont data-k=original-font list=pg-ofonts spellcheck=false autocomplete=off></label><datalist id=pg-ofonts></datalist>")
    osize = LY._sel("original-size", f"{a} size", LY._pts("9", "9.5", "10", "10.5", "11", "11.5", "12", "12.5", "13", "14"),
                    tip="The lines stay as far apart as the translation’s, so that the two sides are level.")
    return ("<div id=groups>"
            + G("page", "Page", f"{tr['facing-pages']}<div class=pgs>{PG['paper']}</div>{tr['facing-headers']}<div class=pgs>{PG['margins']}{four}</div>")
            + G("type", "Type", f"<div class=pgs>{PG['font']}{PG['size']}{ofont}{osize}{PG['footnotes']}{PG['line']}</div>{tr['facing-edges']}<div class=pgs>{LY.FONT_NOTE}</div>")
            + LY.READ_HTML
            + G("sections", "Sections", tr["facing-sectionspace"] + tr["facing-titles"])
            + G("numbers", "Numbers", tr["facing-ids"] + tr["facing-linenumbers"] + tr["facing-lineevery"] + tr["facing-linecount"] + tr["facing-edition"])
            + G("text", "Text", csl + tr["facing-lock-left"])
            + G("more", "More", LY.PG_SCOPE + "<div class='by any'>Page and Type are applied on top of the defaults: <span class=mono>style/facing-preamble.tex</span> (the PDF, "
                "made with LaTeX) and <span class=mono>style/reference.docx</span> (Word), which are not changed.</div>")
            + "</div>")


def page(S, v: dict) -> bytes:
    import layout as LY
    root = Path(v["path"])
    st = FM.settings(root)
    entries = FM.read_contents(root)
    parts = [e for e in entries if e.kind == "facing"]
    styles = X._styles(S, root)
    cur = styles["current"]
    copts = "".join(f"<option value='{S.e(c['file'])}'>{S.e(c['title'])}</option>"
                    for c in styles["styles"] if c["class"] == "in-text" and not c["dependent"] and c["file"] != cur)
    cfg = {"chapter": "@book", "book": True, "v": "" if S.ROOT_OVERRIDE else v["name"], "token": S.TOKEN, "paper": False, "kind": "facing", "greek": st["left"] in ("grc", "el"),
           "fs": _fs(st), "ids": {e.stem: [r.id for r in FM.pair(root, e.target)[2]] for e in parts},
           "index": any(e.kind == "generate" and e.target == "index-locorum" for e in entries)}
    now = {"facing-pages": st["pages"], "facing-linenumbers": st["linenumbers"], "facing-linecount": st["linecount"], "facing-ids": st["ids"],
           "facing-sectionspace": st["sectionspace"], "facing-lineevery": st["lineevery"], "facing-titles": st["titles"],
           "facing-edges": st["edges"], "facing-headers": st["headers"],
           "facing-edition": st["edition"], "facing-lock-left": "true" if st["lock-left"] else "false"}
    tip = {"facing-edition": "Where a page or line of a printed edition begins, the text has a mark such as [W 24]{.ed} (page 24) or [W 24.5]{.ed} (its line 5)."}
    tr = {}
    for k, (lab, opts) in FC.LAYOUT_KEYS.items():
        if k == "facing-sectionspace":                       # an amount of one's own as well
            own = [] if now[k] in [a for a, _ in opts] or not FM.sectionspace_ok(now[k]) else [(now[k], now[k] + ("" if re.search("[a-z]", now[k]) else " lines"))]
            opts = [*opts, *own, ("?", "Another amount…")]
        o = "".join(f"<option value='{S.e(a)}'{' selected' if now[k] == a else ''}>{S.e(b)}</option>" for a, b in opts)
        tr[k] = f"<label class=fld title='{S.e(tip.get(k, lab))}'><span>{S.e(SHORT[k])}</span><select data-f='{k}'>{o}</select></label>"
    popts = "".join(f"<option value='{S.e(e.stem)}'>{S.e(FM.part_title(root, e))}</option>" for e in parts)
    csl = f"<label class=fld><span>Citations</span><select id=csl><option value=''>The book’s style ({S.e(Path(cur).stem)})</option>{copts}</select></label>"
    body = (f"<style>{LY.CSS}{CSS}</style><div id=lay><aside id=set><div id=opts>" + LY.FMT_HTML(LY.fmt_button, False) +
            f"<div id=bkset><div class=lab style='margin:0'>What to export</div><label class=fld><select id=bkpart aria-label='What to export'><option value=''>The whole book</option>{popts}</select></label>"
            "<div id=bkrange><label class=fld title='From section'><span>From §</span><input id=bkfrom list=bkids placeholder='first' autocomplete=off></label>"
            "<label class=fld title='To section'><span>to §</span><input id=bkto list=bkids placeholder='last' autocomplete=off></label></div><datalist id=bkids></datalist></div>"
            "<div id=fopts></div>"
            "<div id=worknote class=by style='display:none'>One part as a table, with its comments, for a co-translator to edit in Word. Bring the file back from the part’s own page.</div>"
            + _groups(LY, S, st, tr, csl) +
            "<div id=idxnote class=by style='display:none'>The index locorum is only in the PDF: it gives pages and lines.</div>"
            "<div hidden><input type=checkbox id=noabs><select id=bibm><option value=''></option></select></div></div>"
            + LY.GO_HTML.replace("{more}", "").replace("<div id=pgmsg", "<div id=trmsg class=by style='color:#A33B0E'></div><div id=pgmsg") + "</aside>" + LY.PV_HTML +
            f"</div><script>const CFG={json.dumps(cfg)};{JS}const SEND={{on:false}},schanged=()=>{{}};{LY.JS}</script>")
    return S.page("Layout", body)
