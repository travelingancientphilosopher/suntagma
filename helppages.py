"""helppages.py --- Help: one page with the first steps and the list of guides, and the guides themselves.

    /help              the first steps, the guides in the order one works, the words the app uses
    /help/<key>        one guide (GUIDES below); /help/markdown is welcome.markdown_page

Every page is written for the kind of project it is opened from: `_kind` gives volume, paper or facing, `_for` keeps the
<!--if volume,facing-->...<!--/if--> passages that apply and fills in {the}, {The} and {bib}. A guide that does not
concern a kind of project is not listed there. Dashes in this file are typed as the character, since nothing converts them.
Styles come from welcome.CSS.
"""
from __future__ import annotations

import re
from pathlib import Path

import paths as P

ALL = ("volume", "paper", "facing")
# key, title, what it is about, the kinds of project it is for; in the order one works
GUIDES = [
    ("editing", "Writing and editing", "Reading, editing, suggestions, notes, and going back to earlier versions.", ALL),
    ("translation", "Working on a translation", "Sections side by side, the commentary, and the page numbers of an edition.", ("facing",)),
    ("comments", "Comments and to-dos", "Comments in the side panel, To do, priorities, and asking someone for answers.", ALL),
    ("word", "Word files: out and back in", "Sending a Word file, and what comes back reliably.", ALL),
    ("references", "References and the bibliography", "Citations, the list at the end, and getting entries in.", ALL),
    ("layout", "Layout and export", "How the pages look, and the files you can make.", ALL),
    ("together", "Saving, syncing and stages", "Saved versions, sharing with others, and what each stage means.", ALL),
    ("spelling", "Spelling and style", "The check, the shared word list, and the common terms.", ALL),
    ("structure", "How the text file is built", "For working in the file itself: details, text, notes, bibliography.", ALL),
    ("markdown", "Markdown guide", "All the syntax: what you type, what you get.", ALL),
]
WORDS = {
    "volume": {"the": "the chapter", "The": "The chapter"},
    "paper": {"the": "the paper", "The": "The paper"},
    "facing": {"the": "the text", "The": "The text"},
}


def _root(v: dict | None) -> Path | None:
    return Path(v["path"]) if v else None


def _kind(v: dict | None) -> str:
    r = _root(v)
    return "paper" if r and P.is_paper(r) else "facing" if r and P.is_facing(r) else "volume"


def _for(html: str, v: dict | None, q: str) -> str:
    """The passages for this kind of project, with its own words and links filled in."""
    k = _kind(v)
    html = re.sub(r"<!--if ([a-z,]+)-->(.*?)<!--/if-->", lambda m: m.group(2) if k in m.group(1).split(",") else "", html, flags=re.S)
    for name, w in dict(WORDS[k], Q=q, bib=P.bib_rel(_root(v)) if v else "bib/volume.bib").items():
        html = html.replace("{" + name + "}", w)
    return html


def _only(kinds: str, s: str) -> str:
    return f"<!--if {kinds}-->{s}<!--/if-->"


def _lead(title: str, s: str) -> str:
    return f"<h1>{title}</h1><p class=lead>{s}</p>"


def _pre(s: str) -> str:
    return "<pre>" + s.replace("&", "&amp;").replace("<", "&lt;") + "</pre>"


def _tbl(head: tuple[str, str], rows: list[tuple[str, str]], raw_first: bool = False) -> str:
    out = f"<table><tr><th>{head[0]}</th><th>{head[1]}</th></tr>"
    for a, b in rows:
        out += f"<tr><td>{a if raw_first else '<code>' + a + '</code>'}</td><td>{b}</td></tr>"
    return out + "</table>"


def _note(s: str) -> str:
    return f"<div class=note>{s}</div>"


def _good(s: str) -> str:
    return f"<div class='note ok'>{s}</div>"


# ----------------------------------------------------------------------------------------------------- structure ---

def structure() -> str:
    fm = ("---\ntitle: Ancient Readers and the Shape of Philosophy // in the Imperial Age\n"
          "short-title: The Shape of Philosophy in the Imperial Age\nauthor:\n  - name: Mara Ellison\n    affiliation: Eastbrook College\n"
          "    email: m.ellison@example.org\n  - name: Tomas Ferreira-Lund\n    affiliation: Northfield University\nbibliography: {bib}\n"
          "status: in-progress\nabstract: \"One paragraph, in quotes.\"\nlink-citations: true\nnocite: |\n  @Plato-Opera-Burnet, @Proclus-InTim-Diehl\n---")
    body = ("<!-- TODO: ask the authors about the second section. -->\n\n# Introduction\n\nA paragraph of text.[^1] Another sentence with a citation [@marlow2023, 12].\n\n"
            "[^1]: The note's text, directly under its paragraph. See [@park2001].\n\n"
            "<!-- REVIEW anchored to: \"a paragraph\"\n- **Anna** (2026-11-23T13:09:00Z): Can you say more here?\n-->\n\n"
            "## A subsection\n\nMore text …")
    end = ("# Bibliography {.unnumbered}\n\n## Primary Sources {.unnumbered}\n\n::: {#refs_primary}\n:::\n\n"
           "## Secondary Sources {.unnumbered}\n\n::: {#refs_secondary .rest}\n:::")
    return (
        "<h1>How the text file is built</h1><p class=lead>Everything you write is kept in plain text files"
        + _only('volume', ", one for each chapter, in <code>chapters/</code>") + _only('paper', ": the paper is <code>paper.md</code>")
        + _only('facing', ": each facing part is a pair in <code>text/</code>, one file for each language, and the introduction, commentary and other chapters are in <code>chapters/</code>") +
        ". You do not need to open them to use the app; this page is for when you want to. A file has three parts, always in this order: the front matter, the text with its notes, and the end matter (the bibliography). "
        "The app edits exactly this file; nothing else holds the text.</p>"
        + _only('facing', _note("In a facing part, each section stands between <code>::: {#12}</code> and <code>:::</code>, and the two files are matched by those numbers. Do not change the number on one side only. <a href='/help/translation{Q}'>Working on a translation</a>")) +
        ""
        "<h2>1. Front matter: details about {the}</h2>" + _pre(fm) +
        "<p>The lines between the two <code>---</code> are the details, in the form <code>name: value</code>. You can change them under <b>··· ▸ Details</b> instead of typing. Indentation matters: the authors are a list, each author starting with <code>- name:</code>.</p>"
        + _tbl(("Line", "What it does"), [
            ("title", "The title. Write <code> // </code> where the title should break onto a second line; the break is used in Word and PDF and ignored elsewhere."),
            ("subtitle, short-title", "Optional. The short title is the running head and the name in lists."),
            ("author", "One entry per author: <code>name</code>, and optionally <code>affiliation</code>, <code>email</code>, <code>orcid</code>. The first name in the list is used when the app writes to “the author”."),
            ("bibliography", "Which .bib file the citation keys come from. Normally <code>{bib}</code>; leave it as it is."),
            ("status", "The stage. Choose it in the app rather than typing it (see <a href='/help/together{Q}'>Saving, syncing and stages</a>)." + _only('volume', " A chapter at <code>stub</code> is left out of the whole volume's PDF.") + ""),
            ("abstract", "Optional. Put it in quotes, or as a block after <code>abstract: |</code> with every line indented."),
            ("link-citations", "<code>true</code> makes each citation in the Word and PDF a link to its entry in the bibliography."),
            ("nocite", "Works to list in the bibliography without being cited in the text; <b>··· ▸ Listed works…</b> changes this list. <code>@*</code> means “the whole .bib file”."),
            ("csl, lang", "Optional. A citation style for this file only, and the language for hyphenation and quotation marks. The style is usually set once, for the whole project."),
        ]) +
        _note("A line the app does not know is left alone, and you can add your own (Details, under More). Do not delete the <code>---</code> lines; without them the whole file reads as text.") +
        "<h2>2. The text</h2>" + _pre(body) +
        "<ul><li><b>Headings</b> start with <code>#</code>. Do not type numbers; the export numbers the sections itself.</li>"
        "<li><b>A footnote</b> is a mark in the text (<code>[^1]</code>) and a text of its own, <code>[^1]:</code>, <b>directly under the paragraph</b> that has the mark. The label can be a number or a word (<code>[^patterns-a]</code>); the export numbers them in order of appearance, whatever the labels are. A mark without a text, or a text without a mark, is listed in <b>To do and comments</b>, under Mistakes.</li>"
        "<li><b>Citations</b> are <code>[@key]</code> or <code>[@key, 12--14]</code>, in the text and in notes. The key is a name in <code>{bib}</code>; the export turns it into “(Marlow 2023, 12)” or whatever the citation style asks for.</li>"
        "<li><b>Comments and to-dos</b> are written as <code>&lt;!-- … --&gt;</code> blocks and lines, which never appear in the exported text unless a Word file for editors is built. See <a href='/help/comments{Q}'>Comments and to-dos</a>.</li></ul>"
        "<h2>3. The end: leave the Bibliography heading open</h2>" +
        _pre("# Bibliography") +
        "<p>At the end of the file, put a <b>Bibliography</b> heading and write <b>nothing under it</b>. The export fills in the list itself: every work cited in {the}, in the project's citation style, taken from <code>{bib}</code>. You never type or sort the list by hand, and a work cited twice appears once.</p>"
        "<p>The heading may be left open on purpose, so the file stays readable and the list always matches what is cited. What can go with it, all optional:</p>"
        + _tbl(("Option", "What it does"), [
            ("nocite: in the front matter", "Adds works that are not cited in the text to the list: editions, translations, standard reference works. Write keys with a leading <code>@</code>, separated by commas."),
            ("{.unnumbered} after the heading", "<code># Bibliography {.unnumbered}</code> keeps the heading from receiving a section number."),
            ("Primary and secondary sources", "Split the list in two. Put this under the heading (see the example below), and tag each entry in the .bib with <code>keywords = {primary}</code>. Entries with that keyword go in the first section; everything else cited goes in the section marked <code>.rest</code>."),
            ("An empty section", "If no work of a kind is cited, that section and its heading are simply left out."),
            ("link-citations: true", "Makes each citation a clickable link to its place in the list (Word and PDF)."),
            ("A typed list instead", "If an author's own list of references is under the heading as ordinary paragraphs (typically right after an import), the export sets it in the same hanging-indent look. Headings it recognizes: Bibliography, References, Works Cited, Sources, Primary Sources, Secondary Sources, Select Bibliography, Literature. Replace it with the open heading once its entries are in <code>{bib}</code> (<b>References</b> helps with that)."),
        ]) +
        "<p style='margin-top:14px'>The full form with both sections:</p>" + _pre(end) +
        "<p>The <code>{#refs_primary}</code> and <code>{#refs_secondary .rest}</code> lines are the places the lists appear. The words after <code>refs_</code> are the keyword to look for; they may be anything (<code>refs_ancient</code>, then <code>keywords = {ancient}</code>), or set explicitly with <code>keyword=\"primary\"</code>. </p>"
        + _only('volume', "<p>When the whole volume is exported, each chapter has its own lists.</p>")
        + _good("<b>Rule of thumb.</b> A plain text needs only: front matter, text and notes, <code># Bibliography</code>. The rest is for when you want it.") +
        "<h2>What is kept elsewhere</h2>" + _tbl(("Thing", "Where it is"), [
            ("The entries of the bibliography", "<code>{bib}</code> (BibLaTeX format; edit it on the References page)."),
            ("The citation style", "A <code>.csl</code> file in <code>style/</code>, chosen in Layout or in Project settings."),
            ("Page, fonts and spacing", "<code>project.yaml</code>, written by <a href='/help/layout{Q}'>Layout</a>; the Word styles are in <code>style/reference.docx</code>."),
            ("The order of the book", _only("volume", "<code>chapters/_toc.yaml</code>") + _only("facing", "<code>contents.yaml</code>") + _only("paper", "A paper needs none.")),
        ], True)
    )


# ------------------------------------------------------------------------------------------------ references ---

def references() -> str:
    bib = ("@book{marlow2023,\n  author  = {Marlow, Theresa},\n  title   = {A {{History}} of {{Philosophy}}},\n  publisher = {Beck},\n  year    = {2023},\n  keywords = {secondary},\n}")
    return (
        "<h1>References and the bibliography</h1><p class=lead>The works you cite are not typed into the text. "
        "The text holds only short keys like <code>@marlow2023</code>; the full entries are kept once, in <code>{bib}</code>.</p>"
        "<h2>The pieces</h2>" + _tbl(("Piece", "What it is"), [
            ("A <b>bibliography entry</b>", "One work, with author, title, year and so on, in <code>{bib}</code>. The <b>References</b> page (left sidebar) edits these as a plain form, so you never touch the format."),
            ("A <b>key</b>", "The entry's short name, such as <code>marlow2023</code>. Letters, digits, <code>-</code> and <code>_</code>. If you change a key, tick “Change … in the text too” when you save, so that its citations follow."),
            ("A <b>citation</b>", "<code>[@marlow2023, 12]</code> in the text. Add one with <b>⌥⌘C</b> while editing; it is printed in the project's citation style."),
            ("The <b>list</b> at the end", "Built by the export from the cited entries. Never typed."),
            ("A <b>citation style</b>", "A <code>.csl</code> file (Chicago, APA, Harvard, …) that decides how both the citations and the list look. Switching it reformats everything, with no change to the text."),
        ], True) +
        "<h2>An entry</h2><p>The form shows the fields a work of that kind needs, one person per line, with accents and italics as they print. <b>Advanced</b> shows every field, and <b>BibLaTeX</b> the entry as it stands in the file:</p>" + _pre(bib) +
        "<ul><li>The <b>type</b> after <code>@</code> (book, article, incollection, inbook, thesis, online, …) decides which fields count.</li>"
        "<li><b>Capitals.</b> Titles are re-cased by some styles; put <code>{{ }}</code> round words that must keep their capitals (<code>{{History}}</code>). In the form this is the “Keep capitals as typed” switch.</li>"
        "<li><b>Names</b> are <code>Surname, Forenames</code>, joined by <code>and</code>, never with commas between persons. A group author goes in extra braces: <code>{{Unesco}}</code>.</li>"
        "<li><b>Page ranges</b> use <code>--</code> (<code>12--34</code>).</li>"
        ""
        "<li><b>keywords</b> tag an entry (<code>primary</code>, <code>secondary</code>, anything you like); the bibliography can list a keyword in a section of its own (see <a href='/help/structure{Q}'>How the text file is built</a>).</li>"
        "<li><b>shorthand</b> shows as “(cited as …)” after the entry, for works cited by an abbreviation.</li></ul>"
        "<h2>Getting entries in</h2><ul>"
        "<li><b>Look it up.</b> “New entry” on the References page fills the fields from a DOI, an ISBN or a title search (Crossref, Open Library). Check what comes back; the library data is sometimes thin or wrong.</li>"
        "<li><b>While editing</b> a citation, “＋ New bibliography entry…” in the citation picker does the same without leaving the text.</li>"
        "<li><b>From a Word manuscript.</b> Bringing in a new Word manuscript drafts entries from its typed list. They are drafts to check: the References page says how many there are, under its title.</li>"
        "<li><b>From your own library.</b> Name your Zotero export or another .bib file under Reference libraries, in <b>Settings…</b> for every project or in Project settings for this one. When a cited key is missing here but is in one of them, the app offers to copy the entry over.</li></ul>"
        "<h2>What the References page tells you</h2><p>A line under the title says what needs doing, and is not there when nothing does; click a part of it to see those works. "
        "The menu beside the search box has every group, with its number. A group with nothing in it is left out.</p>" + _tbl(("Group", "Meaning"), [
            ("Cited, no entry", "A citation whose key has no entry; in the text it is red. Choose an existing entry, create one, or correct the key."),
            ("Typed citations, no match", "“Marlow 2023” typed as ordinary words, for which no entry was found. Add the entry."),
            ("Drafts to check", "Entries drafted from a typed list, still to be checked."),
            ("Never cited", "Entries that are neither cited nor listed under <b>··· ▸ Listed works…</b>. Harmless; delete the ones you do not need."),
            ("Look damaged", "Something in the entry looks wrong: missing parts, strange years or pages, bad DOIs or ISBNs, odd characters, HTML codes, authors run together, all capitals, duplicates. “Worth a look” notes are suggestions, not errors."),
            ("Odd or incomplete", "An unusual type, or no author, title or year."),
        ], True) +
        _note("Edit entries in the app, not by hand, unless you know BibLaTeX: one stray brace can stop the whole bibliography from building. The app checks every save and keeps the earlier file in <code>build/bib-backups</code>.")
    )


def spelling() -> str:
    return (
        "<h1>Spelling and style</h1><p class=lead>One page checks the text for unknown words, repeated words, house-style slips and, optionally, grammar. It never changes the text.</p>"
        "<h2>Running a check</h2><ol><li>Open <b>Spelling and style</b> (⋯ More in the left sidebar, or ⌘;).</li><li>" + _only('volume,facing', "Pick a chapter or all chapters. ") + "Tick <b>also check grammar</b> if LanguageTool is installed; press <b>Check</b>. The last result is kept, so the page opens with it next time.</li>"
        "<li>Each unknown word is listed once with how often and where it occurs and a snippet. Correct the typos in the text (<b>Edit</b> goes there). If the word is right, press <b>Add to word list</b>; <b>Hide</b> only hides it until the next check.</li></ol>"
        "<h2>Going to the place, and hiding what is not an error</h2><ul>"
        "<li><b>Show in text</b> opens the text at that paragraph with the word marked; <b>Edit</b> opens the same paragraph ready to edit.</li>"
        "<li><b>Ignore this one</b> hides that single finding for good (it is remembered in <code>style/languagetool/ignored-findings.jsonl</code>, so everyone sees the same). <b>Never flag this kind</b> switches a LanguageTool rule off for the whole project (it goes into <code>disabled-rules.txt</code>). Tick <b>show ignored</b> to see and undo them.</li>"
        "<li>The drop-down next to <b>Check</b> chooses American or British spelling for one check; normally the language set in Details decides.</li></ul>"
        "<h2>What is checked, and what is not</h2><ul><li>Only the prose. Citations, footnote marks, comments, the bibliography, and <i>italic</i> runs (titles and transliterated terms) are skipped, so that most names in italics do not get flagged.</li>"
        "<li>The spelling follows the language in Details (en-US, en-GB, or en-GB-oxendict); the house-style rules (e.g. mixed US/UK spellings, consistent forms) live in <code>style/vale/styles/House/</code>.</li>"
        "<li>Grammar and writing-style hints come from LanguageTool and are suggestions only; noisy rules can be switched off in <code>style/languagetool/disabled-rules.txt</code>.</li></ul>"
        "<h2>The shared word list</h2><p>Words that are right as written (names, technical terms, foreign words) are kept in <code>style/vale/styles/config/vocabularies/House/accept.txt</code>, so everyone gets the same list after a sync. The <b>Word list</b> tab shows it, lets you remove words, and can add the author and editor names from the bibliography.</p>"
        + _only("volume,facing", "<h2>Common terms</h2><p>The <b>Common terms</b> tab scans for every unknown word and ranks it by the number of chapters that use it. Names and terms used in several chapters rise to the top; tick the correct ones and add them in one go. Words in only one chapter are more often typos: look at those before accepting.</p>") +
        "<h2>What you need installed</h2><ul><li><b>Vale</b> (spelling and style): <code>brew install vale</code>.</li><li><b>LanguageTool</b> (grammar, optional): <code>brew install languagetool</code>, which needs Java.</li></ul><p>The <b>Setup and updates</b> tab of the app's settings says whether the app has found them.</p>"
        "<p>From the terminal the same thing is <code>make spellcheck</code> (add <code>LT=1</code> for grammar), <code>make spell-vocab</code> and <code>make spell-accept WORDS=\"…\"</code>.</p>")


# ------------------------------------------------------------------------------------------------- editing ---

def editing() -> str:
    return (
        _lead("Writing and editing", "Text, Changes and Layout, at the top of the window, are three views of the same text: read and write it, see what changed, and see its pages.")
        + "<h2>Reading and editing</h2><ul>"
        + _only("volume,paper", "<li>{The} opens for reading. Press <b>Edit text</b> (⌥⌘E) to type in it, and <b>Done</b> to lock it again.</li>")
        + _only("facing", "<li>In a facing part, click any section to type in it. An introduction, a commentary or another one-language chapter opens for reading: press <b>Edit text</b> (⌥⌘E) to type in it, and <b>Done</b> to lock it again.</li>")
        + "<li>What you type is saved by itself, a moment after you stop.</li>"
        "<li><b>Aa</b> shows the formatting tools: headings, lists, bold, italic, highlight, links, footnotes, citations and tables. A right-click offers the usual ones where you are.</li>"
        "<li>A new <b>table</b> goes where the cursor is. Click in it for its own small bar. ⌘A twice in a cell selects the whole table, and Delete removes it.</li>"
        "<li><b>Text</b> shows the words as they read; <b>Markdown</b> shows the file itself, for those who prefer it. Dashes typed as <code>--</code> and <code>---</code> show as – and —.</li>"
        "<li>In Markdown, <b>⌘-click</b> (Ctrl-click on Windows and Linux) goes from a comment's yellow words to the comment, from the words quoted in a comment back to the text, and between a footnote's mark and its text. The small arrow at the end of a comment or note goes back too.</li>"
        "<li><b>Focus</b> (⇧⌘F) leaves only the text on the screen; Esc brings the rest back.</li></ul>"
        "<h2>Notes, citations and cross-references</h2>" + _tbl(("To add", "While editing"), [
            ("A footnote", "⌥⌘F at the cursor. Its text goes with the notes at the end; deleting the mark deletes the note."),
            ("A citation", "⌥⌘C, then type a name or a title. A work that is not there yet can be added from the same window."),
            ("A cross-reference", "⌥⌘R: to a section, a heading, a note or a marked place. The numbers follow when the text changes."),
            ("A comment", "Select words, then ⌥⌘M (or right-click ▸ Comment)."),
            ("Another language", "Select words, then right-click ▸ Mark language, for the right font and hyphenation."),
        ], True)
        + "<h2>Suggesting instead of changing</h2><p>" + _only("volume,paper", "While editing,") + _only("facing", "While editing a one-language chapter,") + (" switch from <b>Edit</b> to <b>Suggest</b>. What you type and delete is then marked as a suggestion, which you or someone else accepts or rejects in the side panel. "
                "In Word files, suggestions are tracked changes. <b>Suggestions shown</b>, above the text, hides them while you read.</p>")
        + "<h2>What changed</h2><p><b>Changes</b> (⌘2) compares the text now with an earlier version: the last saved one, or another you choose at the top."
        + _only("volume,paper", " It opens by itself on what others changed when there is something new.") + "</p>"
        "<h2>Taking something back</h2><ul><li><b>⌘Z</b> while editing, or <b>Undo</b> in the message that appears after an action.</li>"
        "<li><b>Saved versions</b>, in the left sidebar (⌥⌘Z), lists the versions you saved, with the smaller edits that went into each folded under it. The last 300 edits are kept.</li>"
        "<li>Click a row to see <b>What changed</b>, or the text <b>Before</b> and <b>After</b>. <b>Undo</b> takes back the latest change to a text; <b>Restore</b> goes back to an older one. What you have now is kept in the list, so you can come back to it.</li>"
        + _only("paper", "<li><b>Saved versions</b>, in the left sidebar, has the older states of the text.</li>")
        + _only("volume,facing", "<li><b>Changes</b> shows an older version of the text beside the present one.</li>") + "</ul>"
        "<h2>Finding your way</h2><p>⌘K goes to any page or action by name, and ⌘F finds words in the text. A window that opens over the page, such as Sync or the settings, can be made larger: drag its edge or corner. A double-click there gives it its usual size again. "
        + _only("volume", "The left sidebar lists the chapters; <b>Edit</b> beside Contents changes their order, parts and titles.")
        + _only("facing", "The left sidebar lists the book in order; <b>Edit</b> beside Contents changes it. Under the part you have open are its sections, with those not yet translated in gray.")
        + _only("paper", "The left sidebar shows the outline.") + "</p>"
    )


# --------------------------------------------------------------------------------------------- translation ---

def translation() -> str:
    return (
        _lead("Working on a translation", "A facing part has two files, one for each language, matched section by section. On the page they stand side by side, as they will in the book.")
        + "<h2>Sections</h2><ul>"
        "<li>Click a section on either side to type in it; a click in another one saves it and moves on.</li>"
        "<li>The count at the top right says how many sections each side has; click it for the next one still to do. In the sidebar, sections not yet translated are gray.</li>"
        "<li>Click a <b>section's number</b> to change it, to add a section after it, or to join or delete sections. Right-click in an open section to split it, or to move its first or last paragraph to the section before or after.</li>"
        "<li>The numbers hold the two sides together, so each may occur only once in a part.</li></ul>"
        "<h2>Bringing in a text you already have</h2><p><b>···</b> at the top right has “Bring in … from a file…” for each language. The file is matched to the sections by its numbers, and you see the result before anything is written. "
        "If the numbers are in the headings of a text already here, use “Number … from its section headings…”.</p>"
        "<h2>Commentary</h2><p>Select words in the text, then right-click ▸ <b>Add commentary note</b> (⌥⌘L). The note goes into the commentary chapter in the order of the text, headed by those words. "
        "In the text, a <b>C</b> beside a section and dotted words show where there are notes. If the words are later changed, the note is listed in To do and comments so that you can correct its heading. "
        "In the commentary, point at a section’s number to see its text; <b>Side by side</b> there keeps the text open beside the commentary. Drag the line between the two to resize them, and double-click it for the usual width.</p>"
        "<h2>Page and line numbers of an edition</h2><p>In an open section of the original, right-click ▸ <b>Edition’s page or line…</b> and type for example <code>W 24</code> (page 24 begins here) or <code>W 24.5</code> (its line 5). "
        "Layout decides whether they print in the margin, in the text, or not at all.</p>"
        "<h2>The order of the book</h2><p><b>Edit</b>, beside Contents in the sidebar, puts facing parts, one-language chapters, the bibliography and the index locorum in order. The last two are made when you export. "
        "The index locorum lists the places your chapters link to, and is in the PDF only.</p>"
    )


# ------------------------------------------------------------------------------------------------ comments ---

def comments() -> str:
    return (
        _lead("Comments and to-dos", "Whatever still needs an answer is kept with the text, so it is saved and synced like everything else.")
        + "<h2>Comments</h2><ul>"
        "<li>Select words and press <b>⌥⌘M</b>, or right-click ▸ Comment.</li>"
        "<li>The side panel on the right shows comments, notes" + _only("volume,paper", " and suggestions") + _only("facing", " and commentary") + "; the row at its top chooses which. ⌥⌘\\ hides or shows it. Click a card to go to its words, and to reply or resolve.</li>"
        "<li>Resolved comments are kept, out of sight. The panel's <b>View ▾</b> shows them again, or removes them for good.</li>"
        "<li>When you change the words a comment is on, the comment goes along. If those words disappear, it moves to the end of the paragraph.</li>"
        "<li>A 💬 in the text is a <b>Markdown comment</b>: one typed into the file by hand. <b>Make it a comment</b> turns it into an ordinary one.</li></ul>"
        "<h2>To do and comments</h2><p>One page, in the left sidebar (⌘T), with these tabs. The number in the sidebar counts the to-dos.</p><ul>"
        "<li><b>To do</b> lists what waits for you and what you wait for from others. Most of it appears, and goes away, by itself; you can add your own there. Type <code>#</code> in it to give it to someone on the project; it is then listed under <b>Waiting on others</b>. A line of the text that starts with <code>TODO</code> is listed too: <b>Take it out</b> removes it from the text.</li>"
        "<li><b>Comments</b> lists every open comment, to answer or resolve there.</li>"
        "<li><b>Mistakes</b> and <b>Highlights</b> are there when the text has any. A mistake is, for example, a citation with no entry or a note mark with no note.</li>"
        "<li><b>N open comments</b>, at the top of the sidebar, is a link: " + _only("paper", "it goes to the first open comment in the text, with the comments in the panel.") + _only("volume,facing", "it opens the Comments tab.") + "</li>"
        "<li>A highlight marks words to come back to. Resolving it there takes the color away and keeps the words.</li></ul>"
        "<h2>Marking something as a priority</h2><p>Put <code>!!</code> anywhere in a comment or a TODO, or start it with IMPORTANT, URGENT, PROBLEM, BLOCKER or CRITICAL. It then has a red mark and comes first.</p>"
        + _only("volume", "<h2>For the editors, or for the author too</h2><p>A comment is for the editors unless you mark it <b>for the author</b>. Only those marked go into the Word file made for the author.</p>"
                "<h2>Asking an author</h2><p><b>··· ▸ Asks for the author</b> collects the chapter's open comments as text for an email. Comments where the author had the last word are left unticked.</p>")
        + "<h2>In the file</h2>" + _tbl(("Written as", "Meaning"), [
            ("&lt;!-- REVIEW anchored to: \"words\" … --&gt;", "A comment on those words, placed after their paragraph. If the words occur more than once, <code>\"words\" (2)</code> means the second time."),
            ("==words==", "A highlight."),
            ("TODO: …", "A reminder. It is never printed when it stands inside <code>&lt;!-- --&gt;</code>."),
            ("{++added++} {--deleted--} {~~old~>new~~}", "Suggestions."),
        ])
        + _only("volume", "<p>A comment for the author too begins with <code>REVIEW-AUTHOR</code>.</p>")
    )


# ---------------------------------------------------------------------------------------------------- word ---

def word() -> str:
    return (
        _lead("Word files: out and back in", "Others can work in Word while the text stays here. The way back is reliable when the file that returns is one this app made.")
        + _only("facing", "<h2>A facing part</h2><p><b>··· ▸ Word file to send…</b> makes a table with the numbers, the original and the translation side by side. <b>··· ▸ Bring back a Word file…</b> reads it again by its section numbers and lists what changed before anything is replaced. "
                "Ask whoever works in it to leave the numbers as they are.</p><p>What follows is for the one-language chapters: introduction, commentary and so on.</p>")
        + "<h2>Sending</h2><p>In <b>Layout</b> (⌘3), press <b>Send to…</b>, or choose <b>··· ▸ Send to…</b> from anywhere. Say who it is for, and it makes the files and drafts the email. You send it yourself.</p>"
        + _only("volume,facing", _tbl(("For", "What is in it"), [
            ("The author", "The comments marked for the author. The editors' own stay out."),
            ("Co-editors", "All comments, the editors' included."),
            ("The press", "Clean text, no comments."),
        ], True) + "<p>Only people the project names are offered: the chapter's author, and co-editors when there are any besides you.</p>")
        + _only("paper", _tbl(("For", "What is in it"), [
            ("Co-authors", "Everything, with all comments."),
            ("A colleague", "The text, with your comments if you like."),
            ("A journal or press", "Clean text, no comments."),
        ], True) + "<p><b>Co-authors</b> is there once the paper has a second author: add them in <b>··· ▸ People…</b> or in Details.</p>")
        + "<ul><li><b>Word with tracked changes</b> marks what changed since an earlier version, which you choose. The other person accepts or rejects each change in Word.</li>"
        "<li>Afterwards press <b>Mark as sent</b>, so that the app knows what they had when their file comes back.</li></ul>"
        "<h2>Bringing a file back</h2><ol>"
        "<li>Drop the Word file on the window, or use <b>··· ▸ Bring in a Word file…</b>.</li>"
        "<li>Go through the changes one by one. Nothing in the text changes until you press <b>Apply</b>.</li>"
        "<li>Afterwards everything can still be undone.</li></ol>"
        + _tbl(("In the returned file", "What happens"), [
            ("Comments and replies", "They arrive as comments on the same words. One marked as resolved in Word arrives resolved."),
            ("Tracked changes, notes included", "You accept each one or leave it out."),
            ("Edits made without Track Changes", "They are found by comparing with the version that was sent, and marked “no Track Changes”."),
            ("What you changed here in the meantime", "It is kept. If you both changed the same words, you see both and choose."),
        ], True)
        + "<h2>What is not reliable</h2><ul>"
        "<li><b>A file that was not made here</b>, such as one made again from a PDF. With nothing to compare it to, every difference looks like an edit.</li>"
        "<li><b>Formatting</b>: new styles, moved headings, redrawn tables, pictures. Only wording, comments and notes are read.</li>"
        "<li><b>Paragraphs joined into one.</b> They are reported; join them here yourself.</li>"
        "<li><b>Comments on text that was rewritten.</b> If the place cannot be found, the comment is put at the end under “Unplaced review comments”.</li>"
        "<li><b>Google Docs and other programs.</b> Comments and suggestions usually come through, but check them.</li></ul>"
        + _good("<b>What to ask for:</b> work in <i>this</i> file, with Track Changes on, and answer comments with Reply.")
        + _only("volume,facing", "<h2>A first manuscript</h2><p>For a text that is not here yet, use <b>File ▸ Import Word or PDF…</b> and its first box. It makes a chapter from the file, once. A PDF has no real structure, so check the result by eye.</p>")
        + _only("paper", "<h2>Starting from Word</h2><p>If the paper is still a Word file, use the first box of <b>File ▸ Import Word or PDF…</b>. It replaces the text here, and can be undone. A PDF has no real structure, so check the result by eye.</p>")
    )


# -------------------------------------------------------------------------------------------------- layout ---

def layout() -> str:
    return (
        _lead("Layout and export", "Layout (⌘3) shows the pages, changes how they look, and makes the files.")
        + "<h2>The files you can make</h2>" + _tbl(("Group", "Formats"), [
            ("Pages", "PDF, Word and .odt. The .odt is clean text, without comments."),
            ("Screen", "EPUB and a web page, with their own reading options."),
            ("Source", "LaTeX" + _only("volume,paper", ", JATS (for journals)") + " and Markdown."),
        ], True)
        + "<p>Choose a format, look at the preview, and press <b>Save</b>. Under <b>Comments and changes</b> a Word file can carry comments, and what changed since an earlier version as tracked changes. <b>Send to…</b> makes the files for someone and drafts the email. Finished files are in the project's <code>exports/</code> folder, and under <b>Recent files</b> below the Save button, with anything that failed. Saving again replaces the file; previews never do. What you marked as sent is kept separately.</p>"
        + _only("volume", "<p>For the whole book as PDF or Word, choose the format and press <b>Export the whole volume…</b> in Layout, or use <b>File ▸ Export Whole Volume…</b> (⇧⌘E).</p>")
        + _only("facing", "<p>Under <b>What to export</b>, take the whole book, one part, or some of its sections. The PDF has the two languages on facing pages. The Word manuscript can have the original first, the translation first, one after the other section by section, or both in a table.</p>")
        + "<h2>How the pages look</h2><ul>"
        "<li><b>Page</b> and <b>Type</b>: paper, margins, fonts, sizes, line spacing, numbered headings. They hold for the PDF and Word together, or for one of them only. <b>Default (…)</b> shows what you get when you choose nothing; <b>Shared setting (…)</b> is what you chose for both. "
        "A margin left empty stays as the gray number in it.</li>"
        + _only("facing", "<li><b>Sections</b> and <b>Numbers</b>: the space between sections, how titles look, line numbers, and an edition's page numbers.</li>")
        + _only("volume,paper", "<li><b>Look and templates</b>: ready-made looks, or a press's or journal's own template.</li>")
        + "<li>The <b>citation style</b> is the same for the whole project. Changing it changes every citation and the bibliography.</li>"
        "<li>A closed group says what in it differs from the standard.</li></ul>"
        "<p>These settings never touch the text.</p>"
        "<h2>If an export fails</h2><p><b>See what happened</b> shows what went wrong; it stays under <b>Recent files</b> until that file is made or the app is closed. Usually it is a comment that is not closed, or a program that is not installed: <b>Setup and updates</b>, in the app settings, shows what is there."
        + _only("facing", " The facing-page PDF needs LaTeX, which Layout offers to install.") + "</p>"
    )


# ------------------------------------------------------------------------------------------------ together ---

def together() -> str:
    return (
        _lead("Saving, syncing and stages", "What you type is saved at once, on this computer. Versions and Sync are for going back, and for working with others.")
        + _tbl(("What", "What it does"), [
            ("<b>Save a version</b> (⌘S)", "Keeps the text as it stands now, under a name such as “Before round 2”. The files are kept in a Git folder; you do not need to know Git."),
            ("<b>Sync</b>", "Saves a version, brings in what others did, and shares yours. Its window lists what will be shared. New Word and PDF files are left out unless you tick them."),
            ("<b>Changes to settle</b>", "When two people changed the very same words, you see both and choose."),
            ("<b>Changes</b>", "At the top of the window: compares the text with any saved version."),
        ], True)
        + "<p>Working alone and on one computer, you do not need Sync. To share, or to have a copy elsewhere, set up a shared copy in <b>Project settings</b>.</p>"
        "<h2>Good habits</h2><ul>"
        "<li>Sync when you start and when you stop.</li>"
        "<li>Agree who works on " + _only("volume", "which chapter") + _only("paper", "which section") + _only("facing", "which part or side") + ". Two people in one paragraph is the only thing that gets in the way.</li>"
        "<li>Do not rename or move the project's files while the app is open.</li></ul>"
        "<h2>People</h2><p>The initials beside Sync show who works on the text. Click them to email someone, or to add, change or remove people.</p>"
        "<h2>Stages</h2><p>" + _only("facing", "The label beside a chapter's title, or Details in a facing part, says") + _only("paper", "The stage, in <b>··· ▸ Details</b>, says") + _only("volume", "The label beside a chapter's title says")
        + " where the text stands. <b>Edit stages…</b> renames, recolors, orders, adds or removes them, and sets who each one waits for, which decides where it appears in To do and comments. This project has:</p>{stages}"
    )


PAGES = {"editing": editing, "translation": translation, "comments": comments, "word": word, "references": references, "layout": layout,
         "together": together, "spelling": spelling, "structure": structure}
TITLES = {k: t for k, t, _, _ in GUIDES}

# ---------------------------------------------------------------------------------------------- the Help page ---
START = [
    ("volume,facing", "Open something to work on", "Click it in the list on the left. " + _only("facing", "A part marked ⇆ has the original and the translation side by side.") + _only("volume", "<b>Overview</b> shows where every chapter stands.")),
    ("volume,paper", "Edit it", "It opens for reading. Press <b>Edit text</b>, type as you would in Word, and press <b>Done</b> when you are finished. Everything is saved as you go."),
    ("facing", "Edit it", "Click a section and type. Everything is saved as you go. Other chapters open for reading: press <b>Edit text</b> first."),
    (ALL, "See what waits", "<b>To do and comments</b>, in the left sidebar, lists what needs you and every open comment. Comments are also in the panel to the right of the text."),
    (ALL, "Exchange Word files", _only("volume,paper", "<b>Layout ▸ Send to…</b> makes a file for someone else and drafts the email. When it comes back, drop it on the window and go through the changes.")
     + _only("facing", "<b>··· ▸ Word file to send…</b> makes a table of the part you are in. When it comes back, <b>··· ▸ Bring back a Word file…</b> shows what changed.")),
    (ALL, "Look at the pages", "<b>Layout</b> shows them, and makes the PDF, the Word file and other formats."),
    (ALL, "Share it", "<b>Sync</b> brings in what others did and shares what you did."),
    (ALL, "Find anything", "<b>⌘K</b> (Ctrl+K on Windows) goes to any page or action by name. Almost everything can be taken back with <b>⌘Z</b> or <b>Saved versions</b>."),
]
TERMS = [
    (ALL, "Highlight", "Words marked to come back to. Resolving one keeps the words and takes the mark away."),
    (ALL, "Line break in a title", "Write <code>//</code> where the title should break onto a new line in Word and the PDF. It is not printed."),
    (ALL, "Listed works", "Works in the bibliography that the text does not cite."),
    ("facing", "Lemma", "The words of the text that a commentary note is about."),
    (ALL, "Open item", "Something that still needs an answer: a comment, a highlight, a TODO, or a mistake the app found."),
    ("volume,paper", "Recorded version", "The text as it stood when the last returned Word file was taken in."),
    (ALL, "Saved version", "The text as it stood at a certain moment, kept so that you can go back to it. Git calls it a commit."),
    ("volume,paper", "Sent out", "The copy kept when a file was made for someone, so that you can see what changed since."),
    (ALL, "Shared copy", "The project's copy on GitHub or another server, through which Sync exchanges changes."),
    (ALL, "Stage", "Where a text stands, such as “Editing” or “Done”."),
]
CSS = """
.hp{max-width:760px}.hp h1{margin-bottom:6px}.hp .lead{max-width:none;font-size:16px;margin:0 0 18px}.hp h2{margin:30px 0 8px}
.hp li{margin:4px 0}.hp .ok{background:#E4F1E6;color:#1F4D2B}.hp td:first-child{width:36%!important}
.hp .steps li{margin:7px 0}.gl{list-style:none;margin:0;padding:0;border-top:1px solid var(--line)}.gl li{margin:0;border-bottom:1px solid var(--line)}
.gl a{display:block;padding:9px 6px;text-decoration:none;color:var(--fg)}.gl a:hover{background:#F3F0E8}.gl b{color:var(--ac);font-weight:600}.gl span{display:block;color:var(--mut);font-size:14px}
.hp dt{font-weight:600;margin-top:12px}.hp dd{margin:2px 0 0;color:#3B434B}.hp details{margin-top:28px}.hp summary{cursor:pointer;font:600 19px Georgia,serif}
.hp .nx{display:flex;justify-content:space-between;gap:20px;margin-top:34px;padding-top:14px;border-top:1px solid var(--line)}.hp .nx a{text-decoration:none}
"""


def _guides(v: dict | None) -> list[tuple[str, str, str]]:
    k = _kind(v)
    return [(key, t, d) for key, t, d, kinds in GUIDES if k in kinds]


def _page(S, v: dict | None, title: str, html: str) -> bytes:
    import welcome as WL
    q = ("?v=" + S.e(v["name"])) if v else ""
    return S.page(title, (S.nav(v, "help") if v else "") + f"<style>{WL.CSS}{CSS}</style><div class='md hp'>{_for(html, v, q)}</div>")


def _stages(S, v: dict | None) -> str:
    import overview as OV
    waits = {"me": "you", "other": "someone else", "nobody": "nobody"}
    return _tbl(("Stage", "Waits for"), [(S.e(s["label"]), waits.get(s["waits"], "nobody")) for s in OV.stages_of(_root(v))], True)


def around(v: dict | None, name: str) -> str:
    """Under a guide: the one before and the one after."""
    g = _guides(v)
    i = next((n for n, x in enumerate(g) if x[0] == name), None)
    if i is None:
        return ""
    a = f"<a href='/help/{g[i - 1][0]}{{Q}}'>← {g[i - 1][1]}</a>" if i else "<span></span>"
    b = f"<a href='/help/{g[i + 1][0]}{{Q}}'>{g[i + 1][1]} →</a>" if i + 1 < len(g) else "<span></span>"
    return f"<div class=nx>{a}{b}</div>"


def guide_page(S, v: dict | None, name: str) -> bytes | None:
    import welcome as WL
    if name == "markdown":
        return WL.markdown_page(S, v)
    fn = PAGES.get(name)
    if not fn:
        return None
    html = fn()
    if "{stages}" in html:
        html = html.replace("{stages}", _stages(S, v))
    return _page(S, v, TITLES[name], "<p><a href='/help{Q}'>← Help</a></p>" + html + around(v, name))


def help_page(S, v: dict | None) -> bytes:
    k = _kind(v)
    steps = "".join(f"<li><b>{t}.</b> {d}</li>" for kinds, t, d in START if k in kinds)
    guides = "".join(f"<li><a href='/help/{key}{{Q}}'><b>{t}</b><span>{d}</span></a></li>" for key, t, d in _guides(v))
    terms = "".join(f"<dt>{t}</dt><dd>{d}</dd>" for kinds, t, d in TERMS if k in kinds)
    return _page(S, v, "Help", "<h1>Getting started</h1><p class=lead>One app for academic projects in Markdown, from a single paper to an edited volume or a facing translation."
                 + (" The files also <a href='/welcome{Q}#outside'>work without it</a>, with Pandoc or <code>make</code>." if v else "") + "</p>"
                 + f"<ol class=steps>{steps}</ol>"
                 + ("<p><a href='/welcome{Q}#how'>How does this all work?</a></p>" if v else "")
                 + f"<h2>Guides</h2><ul class=gl>{guides}</ul><details><summary>Words used in this app</summary><dl>{terms}</dl></details>"
                 + __import__("wording").license_html())
