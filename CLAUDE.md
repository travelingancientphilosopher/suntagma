# Working on Suntagma and its tooling

Read this first. It is the handoff for work on the app (this repo) and on the volume's scripts, kept apart from
editing the volume's chapters.

## Two repos

- **volume-editor** (this repo): the local-first Mac app. Python standard library only (`http.server`), no pip
  dependencies. `server.py` routes, `*pages.py` render pages, `*.js` is the browser side, `imports.py` runs the
  importer, `tests/` is the suite. Packaging: `make_app.sh`, `packaging/`, `Suntagma.command`.
- **A volume repo** (the edited volume the tools were first written for, or any project made with the app): chapters (`chapters/*.md`),
  `bib/volume.bib`, `style/` (pandoc defaults, Lua filters, `preamble.tex`, CSL), `scripts/` (export, roundtrip,
  bibliography), `Makefile`, `sent/` (snapshots of what was sent out). The app finds it through `VOLUME_REPO`.
- Tooling changes go in as their own commits, never mixed with chapter text.

## The name

- The app is called **Suntagma** (Dec 24 2026; before that "Volume Editor"). Python takes the name from `wording.APP`; the
  comment there lists what is built without Python and has the name of its own. "Volume editor" as a person's role stays.
- The settings folder is `~/.config/suntagma`. `appfolder.py` renames `~/.config/volume-editor` to it once, when the app starts, and
  leaves a link under the old name: older projects' Makefiles, frozen tools and Git histories kept outside a cloud folder name
  it. Never edit the projects for this, and never remove the link. `appfolder.folder()` is the only place Python takes the path from.
- Bundle identifier: `info.jonathangreig.suntagma`. main.rs copies the window places over from the old one once.

## The engine (build tools in the app)

- Since December 2026 the build tools ship with the app: `engine/scripts/`, `engine/Makefile`, `engine/style-default/`
  (first copied from that volume's own tooling). Tool changes now go in `engine/`, not a volume's `scripts/`.
- A project without its own `scripts/` runs the engine: `engine.py` rewrites `scripts/...` commands, and the project's
  two-line `Makefile` includes `~/.config/suntagma/engine/Makefile` (a link the app keeps). A project with its own
  `scripts/` (the first volume, or one frozen with "Include build tools", on the list of projects; on the web `/webmode/projects/tools`) runs those. `style/` is always the project's own.
- New projects (Volumes page, `volumes.create`): a volume has `chapters/` + `_toc.yaml` + `bib/volume.bib`; a paper is
  `paper.md` + `paper-library.bib` at the top (`type: paper` in project.yaml, chapter id `paper`). Every path to a
  chapter or the .bib goes through `paths.py` (app) or `scripts/common/project.py` (engine), never a literal `chapters/`.
- Python packages: Homebrew's Python refuses `pip install` (PEP 668), so `launch.sh` makes one app-wide venv,
  `~/.config/suntagma/venv` (from `packaging/requirements.txt`), started through the small script
  `~/.config/suntagma/python` (not a symlink, or the venv is not found). The engine Makefile uses that venv when a
  project has no `.venv`; the packaged app bundles its own Python instead. Run the tests with that Python.
- Pictures of PDF pages are made by `pdfpic.py` (PyMuPDF, else Ghostscript, else sips), never `qlmanage`: macOS puts a helper's
  privacy questions in the app's name, and Quick Look is the suspect for the Apple Music one. For the same reason, never
  search the home folder recursively; look in named folders.

## Facing translations (type: facing)

- A third project type beside volume and paper: `text/NN-name.<left>.md` + `.<right>.md` pairs aligned by fenced-div ids
  (`::: {#1.3a}`), one-language chapters in `chapters/`, the book's order in `contents.yaml` at the top (`- chapters/x.md`,
  `- facing: text/01-name`, `- generate: bibliography|index-locorum`). `chapters/_toc.yaml` keeps only the `volume:` block.
- Model and builds: `engine/scripts/facing/` (`facing_model.py`, `facing_pdf.py` LaTeX reledmac/reledpar via
  `style/facing-preamble.tex`, `facing_docx.py` a part as a Word table, `facing_import.py` that table back). Make targets
  `facing-pdf`, `facing-docx PART=`, `facing-import PART= DOCX= [APPLY=1]`.
- App: `facing.py` (Text/Markdown view `/facing/<stem>`, `/facing-contents`, `/facing-layout`, Word in and out),
  `facing-html.lua`, the sidebar in `shell.py`, the New-project card in `newproject.py`. Tests: `tests/test_facing.py`.
- Commentary lemmata are `### [1.3a](#1.3a) words {.lemma}`; any `[..](#id)` link prints as page.line in the PDF and
  goes into the index locorum. Apparatus entries in the original are `[word]{.lem}[^n]`.
- Section titles: a section whose first paragraph is entirely bold (`**On *enypostaton***`, blank line, then the text)
  has that as its title (`FM.split_title` / `join_title`); the PDF sets it bold with the text on the next line. A title
  alone does not count as "filled" in the progress counts.
- Numbering from the text: `FM.sections_from_markdown` reads `**1\. Title** text`, `1. text`, `§ 1`, `## 1 Title`, `App. I`;
  `FM.sections_from_table` reads a `| § | Greek | English |` table. Used by `/facing/bring` (a file for one side, matched by
  number; dry run unless `apply=1`), `/facing/resection` (number a side from its own headings; backup in `build/facing/`),
  and Set up this folder / New project (`volumes.split_plain`).
- Changes mode: `/facing-changes/<part>` (`FC.changes`, `html_diff`) compares both side files with a saved version (git commit;
  by default the newest one that differs), section by section, one side or both. The shell's Text · Changes · Layout
  switch covers facing parts (`f:<part>` in shell.js's CUR). Who works on a side: `editor:` / `translator:` in its front matter.
- In the desktop app prompt()/confirm()/alert() do nothing: use ui.js `ask()` / `askText()`.
- Headings inside a section (`##`, `###`, `####`) are edited as headings (`HEADRE`, `blocks()` in facing.py; a heading
  written right above its text keeps no blank line: `data-tight`). They look the same reading and editing (the side's
  own face, semibold). A section with only headings is not "filled" (`FM.filled`). A click that closes one section opens
  the one clicked (`NEXTAT`, caret where the click was). The Markdown view uses mdedit.js per side (`MDE[s]`, scrolling
  in `.sc`; save with `MDE[s].value()`). Comment anchors are matched with whitespace and newlines as one space.
- Commentary cards (Commentary filter, peek) have Remove: `commentary.remove` / POST `/commentary/remove` takes the lemma
  heading and its note out of the chapter as one undo.py edit (the toast's Undo calls `/undo/act`).
- Contents page: ✕ on a part or chapter asks Take out / Move to Trash (ui.js `ask(msg, ok, extra)` answers 'extra');
  `trash.py` (Finder so Put Back works, else ~/.Trash, `gio trash`, or build/trash/). The sidebar's generated entries open
  `/facing-generated?what=bibliography|index-locorum` (`generated_page`: works cited via citeproc, links by section).
- Builds: facing-tex.lua sets `##`/`###` inside a section bold and `####` italic on their own line (like the bold title);
  review-comments.lua lowercases ASCII only (Greek bytes survived badly) and looks for a comment's words in earlier
  blocks of the same section (a heading above the paragraph). Projects keep their own copies in style/filters/.
- Text view: each section opens in place as a title editor plus one RichEd per paragraph (Enter splits, Backspace merges);
  `/facing/block` gives it, `/facing/save` takes `title` + `paras` + `notes` (JSON). `/facing/align` does newsec, moveprev,
  movenext, insert, join, delete, renumber. Rendered HTML is cached per section in `build/facing/html-cache.json`.
- Sections in the sidebar (`sections.py`, `sections.js`): under the open part, each section's number and heading (translation
  first, then the original, then its opening words), gray while not translated (`FM.filled`). Folded (localStorage
  `ve-secfold`, kept in ui.json): first, previous, current, next, last (`fold`). shell.js calls `Sections.keep/sync/watch`;
  `FC.sidebar` gives each part a `sig` and the list is asked for again when it changes. Tests: `test_sections.py`.
- Word counts: the sidebar's total in a translation is the translation plus the chapters, notes included; the original is listed
  apart (`FC.word_counts`, from the drawn sections, cached). The page's `words()` counts the same text by the same rule, without notes: change
  both together. An editor's `<τὸ>` is text, not a tag (`_TAG`).
- The figure shown first is always text plus notes; the bibliography stands apart, with a second total. In Text (`wcounts` in reader.py) it is
  counted on the drawn page: `#refs`, `#refs_*` and what is typed under its heading; the title block and `#contents` are left out. In the
  sidebar it is asked for when the popover opens (`refcount.py`, `/words/bibliography`: one citeproc run for all works, cached). The sidebar
  leaves bracketed citations out and counts `neo-Platonic` as two; Text counts citations as printed and the hyphenated word as one.
  `status_report.split_text` takes the notes out before cutting at the bibliography, since many chapters define them after it.
- The progress pill's popover (`#ppop` in facing.py): Go to section, what is still to do as ranges (`runs`; the dash opens the numbers in
  between), Previous / Next from `placeNow`. `#rows` `data-at` is the section last gone to; sections.js marks it until you scroll or click.

## One look for papers, volumes and facing parts (December 2026)

- Formatting row: icons in iA Writer's order (`RichEd.icon`, `ED.lead` for a page's block tools): Body · Heading ▾ (shows the level
  at the cursor, H1 to H6, or a plain H: `RichEd.headLevel`) · List ▾ ·
  Quote | Bold · Italic · Strikethrough (`~~x~~`) · Highlight · Superscript | Link · Footnote · Citation · Table. Menus
  under a button use `RichEd.popMenu`. No Greek button: right-click → "Mark language ▸" (`ED.markLang`, `RichEd.langItems`).
- Notes and comments: a side panel is the default in the Edit view (`panelDraw` in writer.py; View ▾: Side panel, In the
  margin, Pop-up, Hidden; `VW.place`). The facing page has the same panel.
- Left sidebar (shell.py `draw`): status line, Contents/Outline with Edit, then the project's pages (`proj(...)`).
- Focus (shell `focusable`/`focus`): hides sidebar, top bar and formatting row (in Text also the row with Edit text and the
  word count; the count moves to the foot, `#fwc`); pages get `{focus:true}` by postMessage. The page starts below an empty 40px
  strip, so nothing lies under the Mac's window buttons or Exit Focus; `#fdrag` over the strip moves the window.
  The desktop app narrows the window through `/desktop/focus?on=&w=` (`focus_window` in main.rs) and restores it.
- Commentary ↔ text (`commentary.py`, `/commentary/peek|check|add|save`): a lemma is `### [1.3](#1.3) words {.lemma}` in any
  chapter. The facing page gets `D.comm` (C badge, dotted lemma words with a peek, Commentary chip, ⌥⌘L Add commentary note,
  inserted in book order); the Edit view peeks at any `[..](#id)` link (`xrefs.py`, `/xref/peek`), ⌘-click opens it, Side by
  side shows the text in a column (`/facing/<part>?embed=1`, follows the lemma at the top), and lemmata whose words left
  their section are flagged and listed in To do (not a new project's untouched example note, `volumes.LEMMA_SAMPLE`; likewise an
  empty paragraph with no counterpart is not counted as missing, `FM.status`). `?at=` opens /write at a heading and /facing at a section.
- Markdown as plain words is `plainmd.py`, for every popup and list (`commentary.plain`, `xrefs.plain`, the peeks): comments, notes, edition marks
  and markup go, an open suggestion shows its old wording. `marked()` sends blocks with the lemma's words marked (`j.blocks`), drawn by
  `XPeek.fill` in Read and Edit; `found()` matches through marks and comments. `plain()` keeps typed `---` (its words can go back into a file).
- Passages on the cards of "To do and comments" and in the to-do lines come from `excerpts.py` (`Text(root, raw).around` HTML, `.words` plain, `line` for a comment's
  own words): formatting kept, a note mark as its number (`note_numbers`, counted as pandoc does, `^[..]` too), citations as Author year, curly quotes; cut
  between words, never inside a citation, within one paragraph, list item or note, whose name ("Note 4") heads the card. A mistake's card shows its
  passage with the mistake as typed (`issues.check_passage`). `collect` gives places (`at`), not HTML. Tests: `test_excerpts.py`.
- Cross-references: `XRef.crossRef(..., {book: '/xref/targets'})` searches the whole book (sections, headings, marked
  places, this chapter's notes) with cf./see and "Shows as"; also in facing sections (⌥⌘R).
- "To do and comments": one sidebar row (`/todo`, ⌘T) and one page to the reader, in two modules: `todo.py` is the To do tab, `issues.py` (`/issues?kind=comment|check|highlight`)
  the others; `issues.tabs` draws the row on both. Each thing is on one tab only: TODO marks in To do; comments, highlights and citations not
  (`todo.ELSEWHERE`; the Overview's Needs you still shows them). The sidebar's number is the to-dos. `/issues` without a kind opens the first tab that has any; `?kind=todo` goes to `/todo`.
  In a translation each comment names its section (`part_comments`: sec, sec_title). A change there posts `{refresh:true}` so the counts follow.
- Comment counts are links, one rule for all projects. One text (a paper's sidebar line, a chapter whose Overview count is only comments, Details): the text at
  its open comments (`?cm=1`, `?c=<idx>`; facing `?cm=left3`; the shell's `showComments(id)` calls the page's `__cmGo` when that text is open, in Read, Edit or
  facing). A whole volume or translation: `/issues?kind=comment`, which lists a translation's parts too (`part_comments`). Counts leave out resolved
  threads (`issues.open_threads`; the status script counts them). `__cmGo` sets the panel's filter without saving it.
- Read view (reader.py): notes, comments and suggestions in a side panel by default (`rsideDraw`, body class `rsp`; the same
  `place` setting as Edit in localStorage `ve-review`; View ▾ and the margin chips switch). Links inside the book use
  `xpeek.js` (`XPeek.init`): lemma chips, peeks, click opens, Side by side, flags. Changes mode keeps the margin.
- Tables in the Edit view are edited as tables (`tabled.js`, `TabEd`): pipe tables only, written back padded; its bar's
  Markdown button opens the text. Tests run its Markdown side in macOS's `jsc` (tests/test_commentary.py).
  A new table goes to the caret (`tableAt`; `CARET` remembers it, the picker takes it away). The whole table: ⌘A twice, the bar's first button, or
  Backspace right after it (`TabEd` `select`); Delete or cut removes it (`tableCut`), a pasted pipe table comes in as one (`tablePaste`).
- Undo of a fixed piece (table, picture, front matter): `snap` keeps its Markdown (`mdNow`) and `restoreSnap` draws it again with `w._draw`; never
  `load()` after a change, it empties the history. `histStep` makes a change its own step. `GONE`: blocks a save left out, sent as new when undo brings them back.

## What the Edit view draws (December 2026)

- Goal: no raw Markdown boxes. RichEd keeps characters written without a backslash (`[others]`, `5 * 3`) as `lit` nodes, `_x_` / `__x__`
  as italics / bold that remember the `_` (`m`, data-mk), `H~2~O` as `sub`; code, `<url>`, pictures and `$math$` are chips drawn as they read (`special`).
- Lists with lists inside are typed into (`listEl` / `listMd` in writer.py; Tab and Shift-Tab move an item, `liMove`). Each list keeps
  its indent (data-ind) and marker (data-mk), so an untouched list is given back exactly.
- What cannot be typed into (code, figures, definitions, grid tables, verse, a whole `:::` block, `$$`) is drawn by pandoc through
  `/write/render` (`render_blocks`, `shown()`); a click opens its Markdown. Pictures come from `/project-file` (`picture`, inside the project only).
- Rules: a thin gray line in Read and Edit; `---` then Return makes one, a click offers Remove.
- A plain `<!-- comment -->` is `what: comment` (a 💬 line, or 💬 inside a sentence) with Make it a comment: `cmtPromote` posts
  `/write/comment` with `en`/`esig`/`ebody`, so the old comment goes and the REVIEW thread comes in one undo step. The importer's own notes
  (`_TOOLNOTE`) stay hidden. `reviewunits.parse_blocks` makes text on the line right under a comment its own block (tail `\n`).

- `#` in a to-do (Dec 2026): `/todo/data` offers `everyone` = `people.everyone` (the panel's people plus the authors of every chapter, missing ones too; same address = same person),
  written as a tag of the whole name (`people.tag`: #TestAuthor2). `todo._whose` reads a tag back: you, a whole name, or a first/last name only one person has. An item or a
  TODO in the text for someone else is in the group `wait` ("Waiting on others"), with `who` = the tag in small letters and `labels` for the name to show.
  `#me` is written into TODO.md as your own name (`todo.name_me`), because the file is shared; an old `#me` in it still means whoever reads it.
- People panel (`people.py`; the initials beside Sync, ··· ▸ People…, and the names under the project's title, which open it for
  the whole project: `pplAll`, `PPLALL` in shell.py): Email is a `mailto:` through `location.href`; add, change and remove
  write to the authors' front matter, `_toc.yaml` editors, or `people:` in project.yaml (`email`, `works`, `side`, `hidden`).
  `ask()` from ui.js is not loaded in the shell: confirm inside the panel. Tests: `tests/test_people.py`.

## Bibliography entries for people who do not know LaTeX (December 2026)

- Labels and search hits show BibLaTeX as text: `texchars.to_unicode` (accents in every spelling, `\o \ss \l`, `\&`,
  dashes, `\emph{..}` keeps its words), used by `richapi._clean` and `bibtools.plain`. The .bib is never rewritten for this.
- Entry editor (`bibedit.js`): Fields (friendly names, accents as letters, italics as italics with ⌘I, one person per line,
  pages with a dash, a "Keep capitals as typed" switch instead of `{{ }}`) · Advanced (every field as BibLaTeX) · BibLaTeX
  (the whole entry). Only fields changed in Fields are re-encoded (`decode`/`encodeRich`/`encodePeople`); a field Fields
  cannot show plainly (maths, unknown commands) is read-only there. Tests: `tests/bibedit.test.js` via `test_bibtext.py`.
- A cited key that the .bib lacks: the chip is marked `.miss` (RichEd `markCite`), its popover offers "Add … to the
  bibliography", and the editor opens as a new entry for that key, offering a one-click copy from a reference library and
  accepting a pasted `@type{key,…}` (its key becomes the cited key).
- The GUI's link-citations for keys already written as `[@key]`: `libraries.find_keys` / `adopt_many`
  (`GET /bib/lib-find?keys=`, `POST /bib/adopt-many`): a strip in the Edit view (`bibMissing` in writer.py) and a button in
  the Bibliography page's "Cited, no entry" group (page layout: `bibpages.overview`; groups are `section.view`s chosen by the menu, `renew()` refreshes them after a save). Typed "Author Year" citations still go through the linker (`/bib/relink`).

## Page and type (December 2026)

- `page:` in project.yaml: paper, font, size, footnote-size, line-spacing, margins for the PDF and the Word file; `pdf:` /
  `word:` under it for one only. `engine/scripts/export/page_setup.py` (stdlib) copies the build's defaults files into
  `build/_page/<name>/` with them in: `page.tex` read after the preamble, a look and a template; a reference .docx with
  Normal / Footnote Text / page changed. The engine Makefile runs it for every build (`override DEFAULTS_DIR`); the app's
  own pandoc builds use `templates.with_page`. Facing PDFs (reledmac) do not read it yet.
- Layout screen: "Page and type" (PDF and Word · PDF only · Word only, "Edit as text…"), `/layout/page`,
  `/layout/page-save` (`layout.page_save`). It replaced the one-off Page size / Text size menus. Tests: `test_page_setup.py`.
- Two phrases for an option not set there (Dec 24): "Default (US Letter)", nothing chosen for the project, and "Shared setting (…)", the PDF or Word follows
  the project's own. Never "house style" on screen. `pagedefaults.usual` reads the real values from the files a build uses (a look or template too); what it cannot
  tell is plain "Default". Typst's fixed values are repeated there: change them with `house.typst`. Tests: `test_pagedefaults.py`.
- Margins: in four values `auto` leaves one as the default (or the shared setting) has it: `auto 30mm auto auto`. The translation's four boxes write it.
- Jobs (`exports.start_job`) carry their project (`root`); list them with `X.jobs_of(root)`, never `X.JOBS`, or a window shows another project's build.
  `project=None` is for a job of no project (making a new one). Tests: `test_jobs.py`.

## Running things

- App tests: `cd volume-editor && VOLUME_REPO="<volume repo path>" python3 -m unittest discover -s tests`
  (one test, `NoAbstract.test_makefile_and_script_know_the_option`, fails when `VOLUME_REPO` is set oddly: it locates the
  Makefile relative to the repo, not the setting).
- Importer (`scripts/roundtrip/`): `extract_comments.py` (round trip: tracked changes, comments, citations, notes),
  `untracked_edits.py` (edits made without Track Changes), `untracked_bib.py` (bibliography differences),
  `sent_version.py` (what was sent; also `resolve_since` for `SINCE=`), `changes_since.py`.
  `make import DOCX=<file> CHAPTER=<id>`. The editor's own tracked changes (a Word-compare file) are detected and
  treated as already in the markdown (`--no-auto-own` turns that off).
- Builds: `make chapter-docx-{internal,author,tracked,compare,pair}`, `make chapter-pdf CHAPTER=<id>`;
  `SINCE=<date|time|yesterday|sent|git-ref>` sets the baseline of `-pair`/`-compare` from the chapter as it was then.
  The Makefile reads `type:` (project.py --type) into PROJECT_TYPE: `make` alone runs help-paper/-volume/-facing; in a
  paper CHAPTER defaults to `paper` and `make pdf`, `docx-author`, `docx-tracked` ... alias the chapter-* targets
  (the app still passes CHAPTER= explicitly). Script messages name targets via project.make_target().

## Environment quirks

- The real Mac has current pandoc (3.x) and Python 3.14. A cloud sandbox or VM may have pandoc 2.9, which lacks the
  `mark` extension the volume needs: builds fail there, tests of the importer and parsers still run.
- Fonts (Calibri, Menlo) exist only on the Mac; a PDF cannot be built elsewhere without substituting them.
- Git in a sandboxed session leaves stale `.git/*.lock` files (`index.lock`, `HEAD.lock`, `objects/maintenance.lock`).
  They cannot be deleted there; move them aside (`mv .git/index.lock .git/stale-index-lock-N`) and carry on.
- The volume's `Makefile` is protected from the file-writing tool; edit it with a shell command.

## Rules

- American spelling in drafted text; when outputting plain text (like Markdown/etc), "---" (three hyphens) for parenthetical dashes, not " – ".
- Do not push. Commit messages end with the Co-Authored-By and Claude-Session lines the session gives.
- Do not commit chapters someone is editing, `bib/drafts/`, untracked `sent/*`, or `chapters/00-introduction_merged.md`.
- Never overwrite a user's chapter or `_reviewed.md`; write importer output to a new file and say where it is.
- Change an importer behavior only with a test (`tests/test_importer.py` builds small `.docx` files by hand).

## State of the importer (December 2026)

Handled: tracked changes incl. deleted footnotes and paragraphs, the editor's own revisions, notes and note mapping,
Abstract edits, bibliography-entry edits (reported under the Bibliography note), untracked paragraph and note edits,
citeproc rendering differences inside citations ("pp.", year suffix letters, merged "2014 and 2017"), biblatex
`family=…, prefix=…` names, date-range citations, paragraph joins, formatting-change records mistaken for deleted
paragraph marks. The bibliography editor reads a pasted Harvard / Cite Them Right reference (`parse_ctr_entry`).
Known limits: a real change to a page number inside a citation is indistinguishable from citeproc output and is
skipped; a co-author's message to the editor typed into a note arrives as note text; a trailing space can remain in a
rebuilt note.

## Open items

- Native launcher compile result not yet confirmed.
- Draft bibliography entries in `bib/drafts/` still to be merged into `volume.bib` (the user decides).
- `SINCE=` works for `chapter-docx-pair` and `-compare`; `chapter-docx-tracked` and `-word-compare` still use only the
  saved baseline.

## Suggestions over several paragraphs, comments on suggestions, keywords (December 2026)

- CriticMarkup cannot hold a paragraph break, so `{++A\n\nB++}` counts as one suggestion per paragraph:
  `critic.split_paragraphs` rewrites the file that way when the Edit view opens it (an undoable step), and
  `criticmarkup.lua` does the same at build time. A plain `{>>why<<}` right after a suggestion (or its signature) is
  its note: kept in RichEd's `a`, shown on the card and pop-up (`sigOf(a).note`), dropped with the suggestion when it
  is accepted or rejected. Any other plain `{>>…<<}` is a comment chip; in exports it is a Word comment, and left
  out of the PDF.
- A comment may stand a space after its suggestion (`{~~a~>b~~} {>>why<<}`); a suggestion with a note gets a small 💬.
  Clicking a deletion or its replacement in the text decides both at once (same group as the margin card).
  A heading renamed whole, `{~~# Old~># New~~}`, is rewritten to `# {~~Old~>New~~}` so it draws as a heading
  (and builds as one); `inner()` no longer mistakes a trailing `{~~…~~}` for a heading's `{#id .class}`.
- A comment on its own in the text is a small 💬 chip: clicking it pops up its text with Remove (`cmtPop`), and the side
  panel lists it with the comments ("Comment in the text", Remove; the leader line goes to the chip).
  "Make it a comment" (`cmtPromote`) turns it into a REVIEW thread on the next word(s) (the previous ones at a
  paragraph's end; in a note, the words before the note's number). The read-only Text view (`critic.to_spans`) shows
  it as a 💬 that opens its text, and a suggestion's note on its card.
- A suggestion's note folds to four lines with "Show all" and has "Make it a comment" (`noteBox`). A whole heading
  suggested away or in, `{--## Words--}` / `{++## Words++}`, draws as a heading (`WHOLE`, `data-whole`); deciding it
  away removes the heading. criticmarkup.lua: a deleted heading prints as the heading; an added one only in Word.
  Signed suggestions are matched with `[^{}]` so a match cannot start at an earlier unsigned one.
- `page: numbered-headings: yes|no` (also under pdf:/word:): page_setup sets `number-sections` in the defaults copies
  and `secnumdepth` in page.tex (the house preamble sets 3 itself). A chapter's `numbered-headings: false` (Details →
  Headings) makes its headings unnumbered: chapter-header.lua in chapter builds, assemble_volume.unnumber_headings in
  volume builds. A chapter cannot switch numbering on when the project has it off.
- Edit view: straight quotes are drawn curly (`smartText`, span `.rq` with `data-q`), saved straight.
- The Aa formatting bar starts hidden; its state is kept in `~/.config/suntagma/ui.json` (`prefs.ui_get`,
  POST `/prefs/ui`), since each launch's port gives the page a new localStorage.
- The side panel's Suggestions filter lists the text's suggestions first, then the notes' ("In the notes").
- `keywords:` front matter (`[a, "b, c"]`, a block list, or `a; b`) is in Details as one "a; b" field
  (`volmeta._keywords` / `_keyword_line`). `chapter-header.lua` prints "Keywords: a; b" under the abstract (Word:
  Abstract style; PDF: abstractbox) and pandoc also writes them to the PDF/Word document properties.
- Existing projects keep their own `style/filters/`: copy the two filters in to get these at build time.
- Cross-references in the Edit view (`a[data-url^="#"]`) are atomic (`xrAtoms`, run by `numberNotes`), with a
  zero-width space after one that ends a block so the caret can stand after it. Clicking one opens `xrPop`:
  Go there · Change… (`xref({r,pre})` replaces "n. [x](#…)", keeping a "Cf. " unless the new one brings its own) ·
  Remove (also drops its "cf. n. "). Never call `BODY.focus()`/`body.focus()` without `{preventScroll:true}`:
  focusing the whole document scrolls to its top.
- ⌘I with nothing selected at the end of an italic phrase steps out and moves the spaces typed after its last word
  outside it; with words selected inside a phrase, only those words lose the italics (`unmark`).
- The Markdown view stays literal: the right-hand panel hides there (`body.mdmode #wside…`), and `mdedit.js` turns the
  Mac's smart quotes and "--" → "—" back into what was typed (autocorrect off, plus an input fix-up).
- Line numbers in every Markdown view: `MDEd.lineNumbers(on)` (localStorage `ve-mdlines`, kept in ui.json). Papers and
  chapters: Show ▾ and the right-click menu; facing: the checkbox by "Scroll the two files together". The numbers are the
  file's own, also after a folded block. ⌘L (`__goLine`, also in those menus) goes to a line, opening the block it is in.
- Read: a click on a suggestion opens the side panel at its card (`sugOpen`). The translation's panel (`#side`) drags with
  `veGrip` too, same remembered width (`ve-rpw`). A title without authors: `.front.bare` in Edit, `.byl:empty` in Read.
- Following in the Markdown view (mdedit.js `jumps`, `backFrom`): ⌘-click (or Ctrl) goes comment words ↔ thread and note mark ↔
  text, no floating menu (only when words have several comments, or for a finger). The gray ↑ (`.mde-go`, one for the pointer's
  block, one for the caret's) is a button over the textarea, never in it. Citations and cross-references keep their menu.
- Cited works the .bib lacks are red in the Markdown view too (`opts.lacks` -> `/bib/lib-find`; mdedit.js `scan`, `.t-miss`),
  and the strip's Show (`bibMissing`) goes to them there. Not counted: front matter, comments, code. Facing has no strip.
- Changes opens with `since=last` (server `_last_saved`): the newest saved (Git) version whose text differs from now;
  "seen" still wins for new-from-others. `critic.settle_gone` turns suggestions the older text has but the newer
  no longer has into their original words before comparing, so the page shows words, not CriticMarkup.
- Read and Changes use the same right-hand side panel as Edit (`#rside`; Changes adds change cards, its notes stay at
  the end). Card lines leave from the right end of the last line of their words (reader `wire`, writer `wwire`).
- View settings (`ve-review` in localStorage) are mirrored to ui.json by a script `server._keep_view` injects into
  every page, since the desktop app's port (and so its localStorage) changes between launches.
- The paper sidebar: Saved versions and Layout light up (not Text); the outline marks the current section orange and
  scrolls a heading to just under the page's bar (`headIn`/`headTo`/`outlineMark` in shell.py).
- Layout's Page and type follows the Output tab: "The same for the PDF and Word" (shared `page:`) or this output's own
  `pdf:` / `word:` block.

## More export formats (Dec 17 2026)
- `exportfmt.py`: .odt, EPUB, web page, LaTeX source, JATS XML, filled-in Markdown, written to `build/<fmt>/<chapter>.<ext>`. Each builds a defaults copy of the house style's `docx.yaml` (or `pdf.yaml` for a whole LaTeX document) in `build/layout/`, plus a reading CSS for EPUB/HTML and a small title template for Markdown.
- Layout (`layout.py`) groups the buttons: Pages (PDF, Word, .odt), Screen (EPUB, web page: share the Reading options), Source (LaTeX, JATS, Markdown). Options live in localStorage `layout-opts` (mirrored to ui.json "layout").
- .odt is clean text only (pandoc cannot write comments there) and takes no Page and type. EPUB cover: `style/cover.jpg` if present. Whole-volume export is still PDF/Word only.
- Filters referenced by app path, not copied into projects: `drop-review.lua` (takes REVIEW/HTML comments out unless kept), `drop-raw-tex.lua` (raw LaTeX out of Markdown).
- Find next/previous: ⌘G / ⇧⌘G (Edit menu "Find Next"/"Find Previous" in main.rs → `findAgain` in shell.py) reuse the last search and keep its place.
- Undo/redo in Edit (`restoreSnap(S, from)`): the caret goes to the end of the changed words in the first changed paragraph; the page keeps its scroll unless that place is out of sight.
- Bib key rename (bibedit.js Key box <-> BibLaTeX text, both ways): saving with "Change @old to @new in the text too" runs `bibpages.recite` over every chapter (one undo entry per file).
- Read view side panel: a selected note card is joined to its mark by the wire line (no orange flash while the panel is open).
- Edit bar: Done sits first, where Read's "Edit text" is.
- Notes in Edit (`noteSync` in writer.py): deleting a mark deletes its note text, deleting a whole note deletes its marks; cut text is kept aside and comes back with a pasted mark. Marks with no text: `.rfn.nodef` (red); in the Markdown view `t-nodef` marks and `t-orph` texts are red too.
- Tidy notes: `engine/scripts/common/tidy_notes.py` (para | end; one line per note), Markdown view "Tidy ▾" (POST /write/tidy-notes returns the text, the page saves it) and `make tidy-notes [CHAPTER=] [NOTES=end] [CHECK=1]`. "Plain quotes and dashes" (localStorage/ui.json `mdplain`) turns typed or pasted “ ” ‘ ’ – — into " ' -- ---.
- Markdown view redraws only the changed lines of its overlay (a whole-file redraw per keystroke made long files pause).
- Outline in the Markdown view: `headIn` matches the heading lines (either wording of a heading suggestion).
- Brackets: Edit writes typed [ and ] as \[ \] (richedit.js ALWAYS); the Markdown view escapes a typed [words] once the next character shows it is not a link, span, note, citation or defined reference.

## A contents list in the text (Dec 23)
- `::: {#contents}` (in any chapter or paper) is filled by `style/filters/contents.lua` from the headings: linked, numbered as printed, two levels
  (`depth="3"` for more), no page numbers. A list inside the block is added at the end, except items with the words of a heading already
  listed; `.unlisted` keeps a heading out. After keywordbib in the defaults files. Word: styles TOC 1-3 (in reference.docx), which the importer skips.
- Read runs it in `reader._body` (the app's copy when the project has none; `contents-numbers` from `contents_numbers`). Edit sends the block with the
  page's headings under it to `/write/render` (`tocDraw`), again when a heading changes (`tocSync`). A web page or EPUB then gets no second list
  (`exportfmt._has_contents`). In a volume, `assemble_volume.py` adds `scope="chapter"`. Tests: `test_contents.py`.
- contents.lua also takes the number off headings under an unnumbered one, in every build (`assembled-volume`: chapter titles do not count).
- Links on screen: the contents list has the text's color (teal and underlined under the pointer), other links in the text #1F5C73. PDF and Word: black
  (`Hyperlink` in reference.docx). In Read and Changes a jump stops below the bar through `html{scroll-padding-top}` (the ids are on the sections).
- Existing projects need contents.lua, the defaults files and reference.docx copied in.
- In both PDFs the list looks as TOC 1, TOC 2 ... in Word: from the margin, 0.8cm in per level, 3pt between all lines (`LATEX_LIST`, `TYPST_LIST`).
- Word: first-paragraph.lua names a style for every running paragraph ("Body Text" too): pandoc gives its own "First Paragraph" to the next
  paragraph without one, so the second after a heading lost its indent. The list's space above and below is a 1pt-high paragraph (`docx_gap`).
- The opening: a line per author when their affiliations differ (`affillinemid` for all but the last; each environment chapter-header.lua writes must be in
  centered.lua's ENVS, or it prints as a plain centered paragraph), 12pt more above the text when no abstract, keywords or note stands between
  (chapter-header.lua for LaTeX, `ve-text(air:)` for Typst).

## Panel widths, caret after note marks (Dec 17)
- The left sidebar and the right panel (Edit #wside, Read/Changes #rside) are resizable: server.py GRIP (injected into every page) sets the CSS variables --sw / --rpw from localStorage ve-sw / ve-rpw (mirrored to ui.json "sidebar" / "panel") and defines veGrip(panel, key, side, min, max, part of the window it may take). The Side by side text (#sbs, Read and Edit) has its own: ve-sbw / --sbw / "sidebyside" (use --sbx, the width capped at 70% of the window). Double-click the edge for the usual width.
- The windows over a page (the shell's sheet, Sync, People, stages, details, an entry, …) are resizable through one function: `veWin(box, key, opts)` in `winsize.js`, which server.py puts into every page. A new window calls it once it is in the page (`if(window.veWin)veWin(box,'name')`); a page opened with the shell's `sheet(u)` has it already, each address with its own size. Its usual CSS size is the smallest (only min-width / min-height are set), it is cut to the screen, and sizes are kept in localStorage ve-win / ui.json "windows". Small questions (ask) stay as they are. The Mac app's own Open/New/Settings window keeps its size in desktop.json (main.rs `sheet_size`). Tests: `tests/test_winsize.py`.
- writer.py xrAtoms puts a zero-width space after an inline contenteditable=false piece (note mark, suggestion) that ends a paragraph, so a click after the last line puts the caret there (Safari put it top right). ED.mdOf drops it.
- Changes (reader.marked_texts): removed note marks stay real notes (struck, definition appended by _Notes) unless the note is still marked in the new text (then a struck old number); removed definition lines are taken out of inline deletions; removed text renders citations (citeproc, no list); _open_quote turns a quote at the start of a change the right way.
- Cross-references (Dec 17): papers get no "This chapter / Whole book" scope (writer CFG.paper); the picker draws targets' words as text (xref.js pretty: emphasis, dashes, quotes, citation labels from D.labels). Following one: Edit "Go there" scrolls within the chapter (xrLocal) with the Back button; Markdown view: click a `](#id)` link → "Go to …" + a "↩ Back to the cross-reference" pill (mdedit xrefTarget/backPill). HEAD_RE no longer takes a {~~…~~} heading for attributes.
- Citation style (Dec 17): project.yaml `csl:` is the one style. paths.sync_csl(root) copies it into style/defaults/*.yaml (pandoc reads those) before every app build (exports.start_job, templates.defaults_dir, Layout's house-style line); the engine Makefile uses project.yaml's csl as CSLFILE when the defaults name another, so `make` on its own agrees.
- Typing (Dec 17): the desktop app turns off the Mac's smart quotes/dashes/text replacement for its pages (main.rs plain_typing, `defaults write` before the first window). Edit draws -- --- ... as – — … (richedit DASH, dash nodes) and the file keeps the plain characters; Markdown view stays literal.

## Side panel only, app settings, Typst, exports/ (Dec 17, later)
- Notes and comments: no margin or pop-up placements any more. View settles to `place: side|hidden`; footnotes are
  always at the end of the text (Edit and Read). shell.py `#panb` / menu cmd `panel` shows or hides the side panel.
  The old chips (`#chips,#chmenu`) stay in the code but are hidden by CSS.
- ui.js wraps scrollTo/scrollBy for smooth scrolling: a call with one options argument must stay one argument
  (`oBy(a, undefined)` reads as x/y = 0 and does nothing). That bug had silently broken many jumps (outline etc.).
- Text → Markdown keeps the paragraph: reader `keepPos()` writes ve-pos before `#tomd` opens the Markdown view (the
  shell swaps frames without a pagehide); writer opens `?view=md` with `window._mdGo` and retries goThere.
- Layout: papers get "Yourself (the author)" and no co-editors (WORD_PAPER), translated volumes "With comments"
  (WORD_FACING); only edited volumes have editor-only vs for-the-author comments. Word/.odt preview: the pages via
  LibreOffice (`/layout/pages`, build/_preview/) when installed, else a file card with Open / Show in Finder.
- Menus (main.rs `project_kind`): edited volume → Chapter menu (Send to Author, Bring In Returned Word File, Set Stage);
  translated volume → Part menu (stages, no authors) + "Translation"; paper → no Chapter menu, its items in "Paper".
  App menu "Settings…" (⌘,) and "Setup and Updates…" open /app-settings and /setup in the sheet window; "settings2" stays the project's /settings.
- Rule (Dec 24): what is the app's goes in the settings window (tabs General = /app-settings, Setup and updates = /setup, `setup_pages.app_page`;
  shell `go` sends both to `sheet`), what is one project's goes in /settings (folder, sharing `#sharing`, GitHub login `#github`, its own
  libraries: `libraries.settings_html(scope)`). Only without any project is /setup a page in the main window, with "Get the volume" and the login.
- A project without version history: Project settings, `#sharing`, has the button (`remotes.turn_on_history`, POST /history/turn-on); the shell's "Turn on…" goes there.
- pywebview is only the window of `launch.sh` / `volume.py app --window`; the Tauri app does not use it, so Setup does not list it.
- App settings (setup_pages.app_settings_page): you, citation styles for every project (engine/csl/ + ~/.config/
  suntagma/csl/, csl.py `shelf`, `fetch --shelf`), reference libraries. A project's "Use this" on a shelf style
  (`shelf:<name>.csl`) copies it into style/ first, so the project stays self-contained.
- Bib entry editor Fields view: ESSENTIAL fields per entry type (empty ones shown, left out of the file when empty),
  other fields under "Also in this entry"; Advanced shows only what the entry holds.
- PDF engine: page_setup.prepare picks Typst (`pdf_engine`) unless the project says `page: pdf: engine: latex`, is a
  facing translation, or uses a LaTeX look/template, or typst is not on PATH. pdf.yaml becomes the Typst build
  (engine/style-default/typst/house.typst + filters/typst-house.lua, `to: typst-citations`), pdf-latex.yaml the LaTeX
  one; the Makefile's chapter-pdf falls back to it, volume-pdf always uses it.
- The Typst page is matched to the LaTeX one (Dec 24): house.typst makes every line 1em high (top-edge/bottom-edge), so `leading` = LaTeX's baseline - 1em
  (`page_setup.typst_leading`). Abstract, keywords, quotations, tables, references and notes stay single-spaced whatever `line-spacing:` says (`single`).
  The opening's sizes and gaps copy preamble.tex and chapter-header.lua: change them in both. typst-house.lua picks up the LaTeX pieces
  chapter-header.lua writes ("Abstract:", \vspace) and puts `#ve-text()` where the text begins. Template and filter are read from engine/, not a project's style/.
- Running head (Dec 24): `page: running-head: author-title|title|author|own|none`, `running-head-text: '…'` (single quotes), `running-head-place: center|left|right`,
  shared or under pdf:/word:. `page_setup.running_filter` puts filters/running-head.lua (engine) into the defaults twice, before chapter-header.lua and last, so
  older style/ copies work too. Typst: house.typst's header; LaTeX: `running_tex` in page.tex; Word: scripts/export/running_head.py; whole volume: assemble_volume.py.
  Links print black in both PDFs. The LaTeX export reads pdf-latex.yaml when pdf.yaml is the Typst build.
- Layout's preview (Dec 24): a build is told apart by `files[k].t` (milliseconds), never by `when` (words, minutes only). A build asked for while another
  runs waits in `NEXT` (layout.py `go`): the last one asked, a button before an automatic update. pandoc cannot number headings in .odt.
- pandoc 3.15 writes a horizontal rule in Typst as `#divider()`, older ones `#horizontalrule`: house.typst defines both.
- A rule in Word (Dec 24): pandoc writes a drawn shape, which LibreOffice (the preview) draws as a hollow bar shifted right. `scripts/export/horizontal_rule.py`
  makes it an empty paragraph with a line under it in every Word build (from fix_table_cell_styles.py, and the facing builds); pandoc reads that back as a
  rule. Nothing to copy into projects, except those with their own `scripts/`. Tests: `test_horizontal_rule.py`.
- LaTeX's soul (`\hl`, `\st`) stops at Greek, citations, notes or an invisible character (U+200C) and drops letters such as ṣ: filters/highlight.lua keeps it
  for plain text only (other highlights gold, other strike-outs drawn word by word). `page_setup.highlight_filter` adds it to projects whose pdf.yaml lacks it,
  in the builds and in the previews of the looks (`looks.preview_cmd` reads style/defaults/pdf.yaml itself, without page_setup.prepare).
- A look is read after style/preamble.tex, so after bidi: a package that bidi wants before it stops the PDF (lineno in the "Wide-margin draft" look, which
  says how it is dealt with). Try a changed look with a real XeLaTeX build.
- References in Layout (PDF only, `BIBS`): "No bibliography" needs `-M suppress-bibliography=true` as well; without a refs div citeproc puts the list at the end.
- keywordbib.lua: headings and HTML comments may stand between the refs_* divs of one bibliography. Projects keep their own copy in style/filters/.
- There is no Export page (removed Dec 24): `/export` and `/layout` go to `layout.landing` (the chapter asked for or the first; `?volume=1` asks about the whole volume).
  Layout's "Recent files" is `exports.recent`: what is in exports/, each file once, plus this session's failed builds. A preview is started with `preview=1`
  (`start_job(keep=False)`) and is not copied to exports/, so it never replaces a saved file. Tests: `test_recent.py`.
- exports/: every finished export job is copied there (exports.to_exports; exports/ added to .gitignore); Layout's
  Open / Show in Finder use that copy. build/ is still the working folder (moving it to a hidden .build/ is not done).

## Remove resolved comments (Dec 22)
- The side panel's View ▾ (Read, Edit, facing) has "Remove resolved comments…": asks with the count, then one toast with Undo. POST `/read/comment`
  or `/facing/comment` with `action=purge`; `dry=1` counts and gives a fingerprint (`sig`) that the real call must send back.
  `reader.drop_resolved` does the text; a facing part offers one side or both (two undo entries, ids joined by a comma).

## Layout for translations, another edition's numbers (Dec 22)
- `facinglayout.py` is the Layout screen of a facing project (`/facing-layout`, `facing.layout_page` calls it). It reuses layout.py's CSS, HTML and
  JS with `CFG.book=true` and chapter `@book`: what to export (whole book, one part, a range of sections), Page and type, citation style, a two-page
  preview (`spread`), and a Translation group (`facing-*` keys). No JATS and no looks. The PDF stays on LaTeX.
- `page:` also takes `original-font:` and four margins, `top bottom inner outer`. `page_setup.facing_tex` writes them for the facing PDF; its macros and
  settings go in the generated TeX (`facing_pdf.settings_tex`), not in the preamble, since projects keep their own copy of `style/`.
- `facing_pdf.py --part --from --to --csl --tex-only --out` (make facing-pdf PART= FROM= TO= CSLFILE= OUT=): a part is built from `part.tex`, the book from `book.tex`.
- `facing_text.py` makes the other formats. Word manuscript `--arrange left|right|sections|table`: `left` (original first, double-spaced, the Dumbarton
  Oaks arrangement) is the default. The working Word table that comes back in is still `facing_docx.py`. The index locorum is PDF only.
- Another edition's page or line begins: `[W 24]{.ed}`, `[W 24.5]{.ed}` (`FM.ED_RE`, `ed_parts`, `ed_replace`). A section that opens a page has the mark
  at its first word, not in its title. `facing-edition: margin|inline|hidden`; `facing-linecount: page|section|through` (page is the default).
  `facing-sectionspace: small|line|none`, or an amount (`0.75` lines, `4mm`; `FM.sectionspace_ok`): the space before each section in the PDF.
  More of the PDF's look (Dec 23): `facing-titles: bold|italic|bolditalic|plain`, `facing-edges: justified|ragged`, `facing-headers: top|split|foot|none`,
  `facing-lineevery: 5`; `page: original-size:` (the original's text size, PDF and Word; the lines keep the translation's distance so the sides stay level).
- `fonts.py` (`/layout/fonts`): installed fonts for the Layout screen's font fields in every project type, and which have polytonic Greek; the page
  says so when a chosen font is missing or has no Greek. An original's font may lack Latin letters or the raised dot: `\facingmain`, `\facinganoteleia`.
  Page breaks (`facing_pdf.PAGE_BREAKS`): a section with less than 3.5 lines left starts on the next page, except in a part whose right side has footnotes.
  In a Word table the marks are `⟦W 24⟧` and come back as marks. The Text view draws them from `data-m` by CSS, and `commentary.plain` / `xrefs.plain`
  drop them, so comments and lemmata match the words. Right-click in an open section → "Edition's page or line…" (`edHere`).
- Layout screen, all kinds of project (Dec 23): the page does not scroll; `#opts` (options) and `#pvbody` (preview) do, the Save and Send to… buttons (`.go`) stay. Options
  are in groups (`layout.grp`, `PG` = the `page:` fields one by one, `.pgs` = shown for PDF and Word only); JS `groups()` hides a group with nothing for
  the format and writes on a closed one what is not standard. Which are open is kept in layout-opts. A new field is a `.fld` in one of the groups.
- The whole volume as Word for the press: `layout.volume_clean` → `engine/scripts/export/volume_clean.py` (commentmode=clean, `volume-clean.docx`). There is no make target for it.
- Not done: two editions with a choice of which prints; keeping an edition's exact line breaks.
- Lua filters that match words call `os.setlocale("C")`: in a UTF-8 locale on the Mac `%s` matches byte A0 and cuts letters such as Π.

## Stages (Dec 23)
- `overview.py`: `STAGES` (every value the app knows: label, color, who it waits on), `DEFAULTS` by project type (paper, volume, facing), `COLORS`. A project's own list is
  `stages.yaml` (`value: {label: "…", color: blue, waits: me|other|nobody}`; the older `value: Label` is still read). Nothing should test for a
  status value: use `stage_of(status, root)["waits"]` (To do, Overview, Send). `stub` is the one value the engine tests (left out of the volume PDF).
- `stages.js` (`StageEd.open`, `StageEd.chips`) is the one stages window: the pill's menu in the shell, Details (`details.js`), a part's details (facing.py).
  Renaming keeps the value. Removing a stage in use needs `moves` ({old: new}); `save_stages` refuses it otherwise and writes nothing.
- A translated part's stage is `status:` in its translation file (`facing.part_stages`).

## The Sync window (Dec 23)
- `sync.py` decides, the shell only draws: `changes()` gives each file a `kind` and a suggested `tick`, `lines()` the few rows shown ("Your paper",
  "Setup files the app needs (48)", ...); "Show files" lists every file under its row. New Word/PDF files, source folders, old copies and files over
  50 MB start unticked under "Left out unless you tick them", unless a text uses them by name. When only those remain, Sync shows a toast with Show.
- A deleted file that lives on under another name is one change (`_renames`: same content, then similar text or .bib keys, then a paper's one text /
  the project's one .bib). `share()` always commits both names together; a text or .bib gone without a replacement starts unticked, and a paper's
  old text cannot be shared as deleted before `paper.md` is in the shared copy. Volume chapters start unticked, except on the first share or when
  only renamed; papers and translated parts start ticked. File names go to Git with `--literal-pathspecs`. Tests: `test_sync.py`.
- The shared copy's page in a browser (`remotes.web_link`, `D.sync.web` in the shell): "See it on GitHub ↗" in the Sync window and in the toast after
  sharing, "Shared copy on GitHub" under ⋯ More and in ⌘K. None for a remote that is a folder. `web_address` drops a login kept in the address.

## Saving, returned Word files, errors (release check, Dec 23)
- `safesave.py`: every save sends the text it started from; when the file changed meanwhile (another window, Sync) the two are put
  together, and only the same words changed on both sides ask whose to keep. Writer and facing windows both use it.
- A save that gets no answer (`off:true` in writer.py and facing.py) is sent again every 4 seconds until it arrives.
- Facing windows save a section a moment after typing stops, and each save is in the undo journal.
- `engine/scripts/roundtrip/rendered.py`: the importer builds the chapter once more with invisible marks, to learn how each paragraph
  reads in Word (citations, formulas, sub/superscripts). Without it every such paragraph looked like an untracked change.
  Suggestions of our own that come back are recognized (`keep_own_suggestions`), and settled if accepted or rejected in Word.
- `ingest_docx.py` puts Word's Title, Subtitle, Author and Abstract paragraphs in the front matter (pandoc drops them from the text).
- `server.py` `_caught`: an error in a route gives a "Something went wrong" page (or JSON) with status 500, not a dropped connection.
- `send-name:` in project.yaml: the name of files made with Send to… (Project settings, Advanced).
- No form inside a form: the browser drops the inner one, and its button does what the outer form does ("restore…" did this).

## Sending is part of Layout (Dec 24 2026)

- There is no Send out page: `/send/<id>` goes to `/layout/<id>?send=1`. The panel's HTML, CSS and JS are in `send.py`; its JS uses the Layout script's
  state (`FMT`, `ST`, `TR`, `spec()`), and what `layout.JS` asks of it (`SEND`) is in `send.STATE`, before it. A translation's Layout (`CFG.book`) has no
  panel: `facinglayout.py` gives a stub, so guard new uses of `SEND` there.
- Save and Send use one function, `layout.plan`, so a file that is sent has the citation style, references and format options set on the left. Who it
  goes to decides the comments (`send.audience`); the "Comments and changes" group on the left is for Save, and is read-only while the panel is open.
- The panel offers only who is there (`send.offer`): co-authors when a paper has two or more authors (counted, so a name spelled another way does not
  offer you yourself), a chapter's author and co-editors when someone other than you is named, a colleague (papers) and a press always. The first one
  offered is chosen. `/send/data` gives the list again on focus, when the text changes, and when the People panel saves (`window.peopleChanged`).
- What the panel and the email say about comments is counted from the text (`send.marks`). A clean Word file also drops `{>>...<<}` (`layout.command`,
  `tracked.prepare`), which criticmarkup.lua turns into Word comments in every mode.
- "2 highlights will show in the file" (`#shl`): ==highlights== print in every format but .odt, whoever it is for. It only says so; nothing is stopped.
- A change to an option or to the text after the files were made means they are made again before "Mark as sent" (`schanged`).
- "Mark as sent" keeps copies in `exports/sent/` (`kept` in `build/send-log.json`), which "Last sent" opens; Undo removes them. Older records link only
  to files not made again since. `exports/` is not synced, so the links are on the computer that sent.
- In a window under 1500 px the sidebar folds while the panel is open (`sendFold` in shell.py); that is not saved as a choice.
- Changes mode → "Word with tracked changes" (changesbar.WORD, `/send/changes`): without comments, so no snapshot in `sent/` and no round.
- Not done: a whole volume or a part as something to send; the "Export the whole volume…" button is as it was.

## Word with tracked changes (Dec 23 2026)

- Layout → "Changes", and the Send panel's "Show my changes as tracked changes" (`tracked.choices`: last marked as sent, else as it came back, else the newest file
  made to send, else the newest save). `tracked.prepare` settles suggestions (out of the old text, accepted in the new one, so they show under the
  user's name) and runs `engine/scripts/export/tracked_pair.py`: two .docx with the same settings, the old one without comments and with the .bib of that version.
- The page (`tracked.JS`, `trackedCompare`) compares the two with Docxodus (MIT) as WebAssembly in a worker: `engine/docxodus/compare.js`, `_framework/*.gz` served by
  `/static/docxodus/`. No program to bundle, nothing leaves the computer. The worker must use `addEventListener('message')`: with
  `self.onmessage` set, .NET never starts. How to update it: `engine/docxodus/README.md`.
- `/send/tracked` → `tracked.finish`: deletion before insertion, bookmarks out of ins/del, then checks that accepting all gives the new text and
  rejecting all the old one, notes included (`exact`; the page says so when not). `/send/pair` gives the two files for Word's own Compare.
- Known: moving italics to the next word is applied but not marked; "n. 53" shows as a change when notes renumber. `make chapter-docx-tracked`
  still uses the older Markdown comparison; the app does not call it. Tests: `tests/test_tracked.py`.

## Before there is a project, and keeping people apart on the web (Dec 24)

- With no project, `/` and every page of a project go to `/volumes`; `server.ANYTIME` lists what works all the same (New project,
  App settings, libraries). A new page that needs no project goes in that list, and must take `v=None`.
- Web: a project outside the person's folder is never listed or saved in their config (`webspace.install`), whatever route asked;
  `webspace.outside` refuses such a path early, also with spaces around it, relative, with `..`, or inside JSON. A route whose body
  is a file goes in `webmode.RAW`; every other body is read as a form and checked. Jobs belong to the person who started them.
- Git on the web gets `webspace.GIT_SAFE` (no hooks, no links, no local or `ext` addresses); `_tame_git` cleans the history in a .zip.
  A project with its own build tools, Makefile or Lua filters still runs them as the server's user: invite only people you trust.
- "Saved" (`webspace.describe`) counts new files and every local branch; a .zip counts once it is fully sent.

## Quitting, names on the web, the packed Mac app (Dec 23)
- `window.__flush()` (workspace page, writer, facing): saves what was typed last, false when it could not. main.rs calls it before it
  quits (⌘Q is our own menu item, not the system's) or closes a window, and waits for `/desktop/flushed`. A new page that saves itself needs one.
- `who.py`: the signed-in person of a web request. git started for a request gets that person's name and email (GIT_CONFIG_*), so
  `git config user.name` is right on both versions; prefs.json, ui.json and looked.json are per person on the web. Use `WHO.own(path)`
  for another per-person settings file, and put `WHO.user()` in the key of any cache whose content depends on who is asking.
- `packaging/build_mac.sh` builds the app for anyone's Mac; programs it carries are fetched by `packaging/fetch_runtime.py` (`EXTRA`) and
  are found by name on PATH. LaTeX is not packed: Layout offers to install it (`toolcheck.py`; packages in style-default/tex-packages.txt).

## Help (Dec 24)
- `helppages.py` is all of Help: `/help` (first steps, `GUIDES` in working order, `TERMS`) and `/help/<key>`. One text serves all kinds of project: `_only("volume,paper", …)`
  marks what is for some kinds, and {the}, {The}, {bib} and {Q} (the `?v=`) are filled in by `_for`. The Markdown guide and Welcome are in `welcome.py` and use `_for` too.
  Welcome says what works without the app (`OUTSIDE`, `COMMANDS`): plain Pandoc for a paper or one chapter in the house style, `make` for whole books, facing pages and Layout's choices.
  Keep it in step with `volumes.README`. The app's name there is `wording.APP`.
  A feature that is renamed or moved needs its guide changed. Tests: `test_help.py`.
- Typed dashes show as they print wherever the app draws text (titles, comments, snippets, To do): `texchars.dashes` in Python, `RichEd.dashes` in the writer and facing
  pages, `dsh` in reader.py and asks.py. Not in the Markdown view, fields one types in, or file names; the files keep `---`. `todo.py` takes an item's `sig` from the raw text.

## Saved versions (Dec 24)
- `history.py`: `/history` is one timeline for every project type (a paper's sidebar row goes there too). Bold rows = Git versions; the journal's edits (`undo.py`) are folded under the
  version they went into, the rest on top. `?t=c:<chapter>` / `f:<part>` narrows it. Copies in `sent/` are slim rows, folded when there are more than three in a run.
- `/history/entry?id=edit:<uid>|git:<sha>|sent:<cid>/<file>&view=changes|before|after`: chapters through `RD.render_changes` / `RD._page`, parts through `FC.compared` and `FC.changes_body`
  (rows from `/history/rows`), settings / contents / .bib as tables (`listed`). The strip (`#hstrip`) moves itself into the page's own bar (`#rebar`, `#cbar`).
- `/history/restore` writes through `UN.write` under `safesave.LOCK`, so the text as it was is always the newest row with Undo, and another open window merges as after any change.
- The journal keeps what a file was *before* a change; `UN.text_after` finds what it left (next backup, the file, `build/undo/last/`, `kept/`). A script that writes a text itself: call `UN.note`.
  New wording for a row: `_WORDS` in history.py; the stored `action` texts are keys for joining a run of typing, so do not reword those.
- `/versions/<chapter>` is only the "Compare any two versions" page now. `VS.load` also takes `edit:<uid>:before|after`. Tests: `test_history.py`.

## Words that depend on where the app runs (Dec 24)
- Pages are written for the Mac ("Show in Finder", "on this Mac"). `wording.py` `fix()` rewrites those exact phrases on every HTML page
  (server `_send`): Windows/Linux get File Explorer / "Show in folder" / "this computer"; the web version (`VE_WEB=1`, set by webmode.serve)
  gets Download, "in your copy on the server", no Mail draft (send.py). A new Mac-only phrase on screen needs a line there. Tests: `test_wording.py`.

## The server image (Dec 24)
- `.github/workflows/server-image.yml` builds `deploy/Dockerfile` for amd64 and arm64, runs `deploy/check_image.py` on it, and with a tag `v<VERSION>` publishes
  ghcr.io/travelingancientphilosopher/suntagma. The compose files download that image; `docker-compose.build.yml` on top of one builds it instead.
- `check_image.py` drives the real image over HTTP (accounts, invitation, paper, volume, translation, .zip, new container). When a route or form it uses changes,
  change it there too. It also shows what is missing from the image: Debian lacks some fonts and splits TeX Live (`texlive-fonts-recommended` holds the pzdr font hyperref asks for).
- A new program in the image goes into `deploy/write_sources.py` (unless it is a Debian or Python package) and THIRD-PARTY-NOTICES.md.
- `packaging/requirements.txt` keeps PyMuPDF below 2: later versions bring some 250 MB of machine-learning packages.

## The Linux app (Dec 24)
- The .deb and the AppImage hold the same files, but linuxdeploy rewrites the AppImage's: it stops at a module whose library is missing (so
  `fetch_runtime.py` removes tkinter along with Tcl/Tk), and patchelf breaks statically linked programs (Typst), hence `packaging/patchelf-safe.sh`.
- `packaging/check_appimage.sh` starts every program inside a built AppImage and makes a PDF; the workflow runs it. A new bundled program goes there too.
- An AppImage's launcher sets PYTHONHOME, LD_LIBRARY_PATH and others for the window; `without_appimage` in main.rs takes them away from the server
  and from the system's programs. Any new `Command` on Linux needs it.
- Windows: not in releases (`release: false` in desktop.yml) until `strftime("%-d")`/`"%-I"` and CRLF line endings in written files are fixed.
