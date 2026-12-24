"""welcome.py --- the first-launch welcome screen, its "How does this all work?" background, and the Markdown guide.

    /welcome          shown once on the first launch (then under Help)
    /help/markdown    every piece of syntax the chapters use, for editing the files directly
The "seen" mark is kept on this computer only (build/app-state.json), not shared.
"""
from __future__ import annotations

import json
from pathlib import Path

CSS = """
:root{--bg:#FCFBF8;--fg:#1B1F23;--mut:#5B636B;--line:#E4DFD5;--card:#fff;--ac:#1F5C73}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,'Inter',system-ui,sans-serif}
main{max-width:900px;margin:0 auto;padding:36px 24px 64px}
nav{font-size:14px;display:flex;gap:16px;margin-bottom:26px}nav a{color:var(--ac);text-decoration:none}
.lead{color:var(--mut);font-size:17px;max-width:680px;margin:0 0 28px}
.loop{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:0 0 30px;counter-reset:s}
.step{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 14px 12px;position:relative}
.step:before{counter-increment:s;content:counter(s);position:absolute;top:-11px;left:12px;background:var(--ac);color:#fff;width:22px;height:22px;border-radius:50%;font-size:13px;text-align:center;line-height:22px}
.step b{display:block;margin:4px 0 4px;font-size:15px;color:#1B1F23}.step span{color:var(--mut);font-size:13.5px}
.loopnote{text-align:center;color:var(--mut);font-size:13px;margin:-18px 0 28px}
h2{font:600 19px Georgia,serif;margin:30px 0 10px}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.c{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}.c b{display:block;margin-bottom:2px}.c p{margin:0;color:var(--mut);font-size:14px}
.c a{display:inline-block;margin-top:8px;color:var(--ac);font-size:14px}
.safe{background:#EAF2F5;border-radius:12px;padding:14px 18px;margin-top:26px}.safe b,.safe a{color:var(--ac)}.safe+.safe{margin-top:12px}
.go{display:flex;gap:12px;align-items:center;margin-top:26px;flex-wrap:wrap}
.btn{background:var(--ac);color:#fff;border-radius:8px;padding:9px 18px;text-decoration:none;font-weight:600}
.alt{color:var(--ac);text-decoration:none}label{color:var(--mut);font-size:13px;margin-left:auto}
@media(max-width:820px){.loop,.cards{grid-template-columns:1fr}}

.under{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 22px;margin:34px 0 0}
.under{font-weight:400}.under h2{margin:0 0 6px;color:var(--fg)}.under p{margin:0 0 14px;color:var(--mut)}
.flow{display:grid;grid-template-columns:1fr 36px 1fr 36px 1fr;align-items:stretch;gap:0;margin:6px 0 14px}
.fb{border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:#FBFAF6}.fb>b{display:block;font-size:14.5px;margin-bottom:3px;color:#1B1F23}.fb span b,.learn b,.side b{display:inline;color:#1B1F23}.fb code{background:#F1EEE5;border-radius:4px;padding:0 4px;font-size:12.5px}.fb span{font-size:13.5px;color:var(--mut)}
.fb.out{background:#EAF2F5;border-color:#C9DDE5}
.ar{display:flex;align-items:center;justify-content:center;color:var(--ac);font-size:22px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:6px}
.side{border-left:3px solid var(--ac);padding:2px 0 2px 12px;font-size:14px;color:var(--mut)}.side b{color:var(--fg)}
.learn{margin-top:14px;font-size:14px}.learn a{color:var(--ac);margin-right:16px;white-space:nowrap}
.eg{font:12.5px/1.5 ui-monospace,Menlo,monospace;background:#F6F3EA;border-radius:8px;padding:8px 10px;color:#3a3f44;margin-top:8px;white-space:pre-wrap}
@media(max-width:820px){.flow{grid-template-columns:1fr}.ar{transform:rotate(90deg);height:28px}.two{grid-template-columns:1fr}}

.lead{color:var(--mut);font-size:17px;max-width:680px;margin:0 0 28px}
details.how{margin:26px 0 0}details.how>summary{cursor:pointer;font:600 17px Georgia,serif;color:var(--ac);list-style:none;padding:10px 16px;background:#fff;border:1px solid var(--line);border-radius:12px;display:inline-block}
details.how[open]>summary{border-radius:12px 12px 0 0}details.how .under{margin-top:0;border-radius:0 12px 12px 12px}
.md table{border-collapse:collapse;width:100%;margin:8px 0 18px}.md td,.md th{border:1px solid var(--line);padding:7px 10px;vertical-align:top;text-align:left;background:#fff}
.md th{background:#F6F3EA;font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut)}.md td:first-child{width:46%}
.md pre{margin:0;font:13px/1.5 ui-monospace,Menlo,monospace;white-space:pre-wrap;background:#F6F3EA;border-radius:6px;padding:6px 9px}.md h2{margin-top:30px}.md code{background:#F1EEE5;border-radius:4px;padding:0 4px;font-size:13px}
.md .note{background:#FBF0D3;color:#6B4E08;border-radius:8px;padding:8px 12px;margin:10px 0;font-size:14px}.md mark{background:#FFF1A8}
"""

LOOP = """<div class=loop>
 <div class=step><b>See where things stand</b><span>To do lists what needs you, and Changes shows what is new.</span></div>
 <div class=step><b>Read and edit</b><span><!--if volume,paper-->Press Edit text and type; it reads as on the page.<!--/if--><!--if facing-->Click a section and type, with both languages in view.<!--/if--></span></div>
 <div class=step><b>Answer comments</b><span>They are in the panel beside the text. Reply, resolve, or go to the words.</span></div>
 <div class=step><b>Keep references clean</b><span>References finds citations with no entry, and adds works by DOI, ISBN or title.</span></div>
 <div class=step><b>Share it</b><span>Sync with others, send Word files, and make the PDF in Layout.</span></div>
</div>
<p class=loopnote>↻ and round again when replies come back</p>"""

UNDER = """
<p><!--if volume-->Each chapter is a plain text file<!--/if--><!--if paper-->The paper is a plain text file<!--/if--><!--if facing-->Each language of a part, and each chapter, is a plain text file<!--/if--> written in <b>Markdown</b>. Word and PDF files are not edited directly: they are <i>produced</i> from the text whenever you export, so the formatting is always the same.</p>
<div class=flow>
 <div class=fb><b>1 · The text</b><span>Markdown: headings, <code>*italics*</code>, footnotes <code>[^1]</code>, and citations <code>[@marlow2023, 12]</code> that point to a bibliography entry.</span></div>
 <div class=ar>+</div>
 <div class=fb><b>2 · Formatting rules</b><span>The page settings in Layout and a <b>CSL citation style</b> (e.g. Harvard) decide how the pages, citations and reference list look. Set once, applied everywhere.</span></div>
 <div class=ar>→</div>
 <div class=fb out><b>3 · Word, PDF, …</b><span>Export builds the files with <b>Pandoc</b>. Change a rule once and everything follows.</span></div>
</div>
<div class=two>
 <div class=side><b>One shared bibliography.</b> All works are in a single separate file, <code>{bib}</code>, in <b>BibLaTeX</b> format, one entry per work. A citation in the text is just its key, so correcting an entry once corrects it everywhere.
 <div class=eg>@book{marlow2023,
  author = {Marlow, Theresa},
  title  = {A {{History}} of {{Philosophy}}},
  year   = {2023},
}</div></div>
 <div class=side><b>Why work this way?</b> Text files can be compared and merged, so several people can work on the same text without overwriting each other, and every earlier version can be recovered. You never need to touch the formatting by hand.<br><br>
 <b>You do not need to learn the syntax.</b> The editor shows paragraphs as they read and has forms for bibliography entries; the Markdown is there if you want to look at it.</div>
</div>
<div class=learn><b>New to this? Short background:</b>
 <a href="/help/markdown{Q}">Markdown guide (in this app)</a>
 <a href="https://commonmark.org/help/" target=_blank>Markdown in 10 minutes ↗</a>
 <a href="https://pandoc.org/MANUAL.html" target=_blank>Pandoc, the converter ↗</a>
 <a href="https://citationstyles.org/" target=_blank>What CSL citation styles are ↗</a>
 <a href="https://www.overleaf.com/learn/latex/Bibliography_management_with_biblatex" target=_blank>BibLaTeX entries explained ↗</a></div>
"""

# What works outside the app. Plain Pandoc: one paper or one chapter, in the house style (style/). Whole books, facing
# pages and the choices made in Layout need the engine, so `make`, which finds it only where the desktop app has run
# (engine.STUB_MAKEFILE) or in a project with frozen tools. The projects' READMEs say the same (volumes.README).
OUTSIDE = """<div class=safe><b>Your files also work without the app.</b> The text is Markdown, the bibliography is BibLaTeX, and the templates are in the project’s <code>style/</code> folder. <!--if paper-->You can turn the paper into Word or PDF with Pandoc alone, or with <code>make</code>.<!--/if--><!--if volume-->You can turn any chapter into Word or PDF with Pandoc alone, or the whole volume with <code>make</code>.<!--/if--><!--if facing-->You can turn the introduction and other chapters into Word or PDF with Pandoc alone, and make the facing pages with <code>make</code>.<!--/if--> <a href="#outside">See how</a></div>"""

COMMANDS = """
<h2 id=outside style="margin-top:22px">Working without the app</h2>
<p>With <a href="https://pandoc.org/installing.html" target=_blank>Pandoc ↗</a> installed, run these in the project’s folder. A PDF also needs LaTeX. The project’s <code>README.md</code> has the same commands.</p>
<div class=eg><!--if paper-->pandoc paper.md --defaults style/defaults/docx.yaml -M commentmode=author -o paper.docx
pandoc paper.md --defaults style/defaults/pdf.yaml -o paper.pdf<!--/if--><!--if volume,facing-->pandoc chapters/NAME.md --defaults style/defaults/docx.yaml -M commentmode=author -o NAME.docx
pandoc chapters/NAME.md --defaults style/defaults/pdf.yaml -o NAME.pdf<!--/if--></div>
<p style="margin-top:14px"><code>make</code> uses the app’s own build tools, so it also applies what you chose in Layout<!--if volume--> and can build the whole volume<!--/if--><!--if facing--> and can build the facing pages<!--/if-->. It needs the desktop app, or a copy of the tools in the project: press <b>Include build tools</b> in your list of projects. On a computer without the app it also needs Python 3 with the packages <code>lxml</code> and <code>pyyaml</code>. <code>make</code> on its own lists everything it can do.</p>
<div class=eg><!--if paper-->make docx-author
make pdf<!--/if--><!--if volume-->make chapter-pdf CHAPTER=NAME
make volume-docx-author
make volume-pdf<!--/if--><!--if facing-->make chapter-pdf CHAPTER=NAME
make facing-pdf<!--/if--></div>
"""

SAFE = """<div class=safe><b>You can’t break anything by trying.</b> Every edit can be undone (<i>Saved versions</i>), and older versions are kept. Your changes stay on this computer until you press Sync.</div>"""


def _file(root: Path) -> Path:
    return Path(root) / "build" / "app-state.json"


def shown(root: Path) -> bool:
    try:
        return bool(json.loads(_file(root).read_text(encoding="utf-8")).get("welcome_shown"))
    except (OSError, ValueError):
        return False


def mark_shown(root: Path) -> None:
    f = _file(root)
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if d.get("welcome_shown"):
        return
    d["welcome_shown"] = True
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d), encoding="utf-8")


def welcome_page(S, v: dict) -> bytes:
    import helppages as HP
    import wording as W
    q = "?v=" + S.e(v["name"])
    mark_shown(Path(v["path"]))
    home, go = {"paper": ("/read/paper", "Go to the paper"), "facing": ("/overview", "Go to the translation")}.get(HP._kind(v), ("/overview", "Go to the chapters"))
    body = (f"<style>{CSS}</style><h1 style='margin-bottom:6px'>Welcome to {W.APP}</h1>"
            "<p class=lead>One app for academic projects written in Markdown: a paper, an edited volume, or a facing translation. "
            "Write, answer comments, keep the references in order, and exchange Word files. Word and PDF are made from your text.</p>"
            + LOOP +
            "<details class=how id=how><summary>How does this all work?</summary><section class=under id=background>" + UNDER + COMMANDS + "</section></details>" + OUTSIDE + SAFE +
            f"<div class=go><a class=btn href='{home}{q}'>{go}</a><a class=alt href='/help{q}'>Help</a></div>"
            "<script>(function(){const go=()=>{if(['#how','#outside'].includes(location.hash)){document.getElementById('how').open=true;"
            "document.getElementById(location.hash.slice(1)).scrollIntoView()}};"
            "addEventListener('hashchange',go);document.querySelector('.safe a').onclick=()=>{if(location.hash==='#outside')go()};go()})()</script>")
    return S.page("Welcome", S.nav(v, "help") + HP._for(body, v, q))


MD_ROWS = [
    ("Paragraphs and headings", [
        ("A paragraph is lines of text; leave a blank line between paragraphs.\n\nThis is a second paragraph.", "Two paragraphs. A single line break inside a paragraph is just a space."),
        ("# Chapter section\n## Subsection\n### Smaller", "Headings: one <code>#</code> per level, then a space."),
        ("# Bibliography {.unnumbered}", "A heading that is not numbered (the <code>{.unnumbered}</code> tag)."),
    ]),
    ("Emphasis, highlights and dashes", [
        ("*italic*   **bold**   ***both***", "<i>italic</i> &nbsp; <b>bold</b> &nbsp; <b><i>both</i></b>"),
        ("==highlighted text==", "<mark>highlighted text</mark>, used to mark passages for discussion."),
        ("pages 10--20 and a dash---like this", "pages 10–20 and a dash—like this. Two hyphens make an en dash, three an em dash."),
        ("\"straight quotes\" and 'single'", "Typed straight quotes become curly quotes on export."),
        ("H~2~O and x^2^", "Subscript and superscript."),
        ("---", "On a line of its own, with blank lines around it: a thin rule."),
    ]),
    ("Footnotes and citations", [
        ("Some claim.[^1] Another claim.[^proclus]", "A note mark after the claim. Place it after the punctuation."),
        ("[^1]: The text of the note.\n\n[^proclus]: Another note, with a citation [@marlow2023, 12].", "The note's text goes in its own paragraph, <b>below</b> the paragraph that has the mark. The label can be a number or a word."),
        ("[@marlow2023]\n[@marlow2023, 12--14]\n[@marlow2023; @park2001]", "A citation: (Marlow 2023), with pages, or several works. The key is the one in <code>{bib}</code>."),
        ("@marlow2023 argues that …\n@marlow2023 [12] argues", "In-text: Marlow (2023) argues …"),
        ("[-@marlow2023]", "Year only: (2023)."),
    ]),
    ("Quotations, lists, links", [
        ("> A long quotation sits\n> in a block quote.", "An indented block quote; each line starts with <code>&gt;</code>."),
        ("- first item\n- second item\n\n1. numbered\n2. numbered", "Bullet and numbered lists; blank line before and after."),
        ("[link text](https://example.org)", "A link."),
        ("a backslash\\* stops the star", "Put <code>\\</code> before a character you want to show literally: <code>\\*</code>, <code>\\[</code>, <code>\\@</code>."),
    ]),
    ("Comments from reviewers", [
        ("&lt;!-- REVIEW anchored to: \"the phrase\"\n- **Name** (2026-11-23T13:09:00Z): comment text\n-->", "A comment block after the paragraph it belongs to. The text in quotes is the passage it refers to; each line starting with <code>- **Name**</code> is one message in the thread. The app keeps this format for you, so reply to comments in the app unless you are comfortable editing it."),
        ("TODO: check this reference", "A line starting with <code>TODO</code> shows up in To do."),
    ]),
]


def markdown_page(S, v: dict | None) -> bytes:
    e = S.e
    rows = []
    for title, items in MD_ROWS:
        rows.append(f"<h2>{e(title)}</h2><table><tr><th>You type</th><th>You get</th></tr>")
        for typed, got in items:
            rows.append(f"<tr><td><pre>{typed}</pre></td><td>{got}</td></tr>")
        rows.append("</table>")
    anatomy = ("<h2>What the file looks like</h2><table><tr><th>Part</th><th>What it is</th></tr>"
               "<tr><td><pre>---\ntitle: Plato's Readers\nauthor:\n  - name: Mara Ellison\n    affiliation: Eastbrook College\nstatus: in-progress\n---</pre></td>"
               "<td>The <b>front matter</b>: details about the text between two <code>---</code> lines. In the app, use <b>··· ▸ Details</b> instead of typing it. Indentation matters here.</td></tr>"
               "<tr><td><pre>The text …\n\n# Bibliography {.unnumbered}</pre></td><td>Then the text, section by section.</td></tr>"
               "<tr><td><pre>@book{marlow2023,\n  author = {Marlow, Theresa},\n  title  = {A {{History}} of {{Philosophy}}},\n  year   = {2023},\n}</pre></td>"
               "<td>A bibliography entry, in <b>{bib}</b> (not in the text). <code>{{ }}</code> around capitalized words keeps them capitalized. Edit entries on the References page, which checks them before saving.</td></tr></table>")
    pointer = "<p>The whole structure, including how to leave the Bibliography heading open at the end: <a href='/help/structure{Q}'>How the text file is built</a>.</p>"
    tips = ("<h2>If you edit the files directly</h2><div class=note><b>Keep in mind:</b> blank lines separate paragraphs; a note mark <code>[^x]</code> needs its <code>[^x]:</code> text; "
            "a citation key must exist in {bib}; never delete the <code>---</code> lines of the front matter or the <code>&lt;!--</code> and <code>--&gt;</code> of a comment. "
            "If a file is changed elsewhere while it is open here, the app puts the two together.</div>")
    import helppages as HP
    q = ("?v=" + e(v["name"])) if v else ""
    head = ("<p><a href='/help{Q}'>← Help</a></p><h1>Markdown guide</h1><p class=lead>The syntax of the text files. You do not need it to use the app, which does it for you; "
            "it is for the Markdown view, or for working in the files with another program.</p>")
    return S.page("Markdown guide", (S.nav(v, "help") if v else "") + f"<style>{CSS}{HP.CSS}.hp{{max-width:820px}}.hp td:first-child{{width:46%!important}}</style><div class='md hp'>"
                  + HP._for(head + "".join(rows) + anatomy + pointer + tips + HP.around(v, "markdown"), v, q) + "</div>")
