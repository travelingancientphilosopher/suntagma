# Suntagma

A small dashboard for the volume, running on **your own computer** only. The shared copy of everything is the
volume's Git repository; there is no server to log in to.

## First time

```
python3 volume.py init            # asks for the repository URL, branch, folder, your name
python3 volume.py doctor          # checks Python, Git, pandoc 3, XeLaTeX, fonts
```

If the repository is private and uses https, Git asks once for your username and a personal access token (not your
password); macOS keeps it in the Keychain. An ssh URL works too.

## Every day

```
python3 volume.py app             # opens the dashboard at http://127.0.0.1:8765
python3 volume.py sync -m "what you did"
python3 volume.py status
```

The dashboard shows each chapter's status, length against the target, open items (review comments, highlights,
TODO marks, citations the linker could not resolve), who last changed it, and links to "what changed" against the
baseline or against what was last sent. Its Sync button does the same as `volume sync`.

If two people changed the same lines, the sync stops and lists the files; `volume sync --abort` goes back to
before it. Author-return files (Word files from authors) are not in Git: keep them wherever you keep them now.

## The bibliography page

The dashboard's **Bibliography** tab (`/bib`) is the workbench for `bib/volume.bib`:

- **The line under the title** — what needs doing, most urgent first: cited works with no entry, typed citations the linker could not match, drafts to check. Not there when nothing does. Clicking a part shows those works in the list ("Add entry" opens the editor).
- **The menu beside the search box** — all entries, or one group, with its number: also never cited, look damaged, odd or incomplete. A group with nothing in it is left out.
- **Add an entry** — paste the reference, press *Draft* (the volume's own parser makes BibLaTeX, flagged `AUTO-GENERATED`), correct it, press *Preview* to see how it prints in the volume's citation style, then *Save*. Afterwards the page offers to re-run the citation linker on that chapter: first a dry run, then *Apply* (the chapter's earlier text is copied to `build/bib-backups/chapters/`).
- **Drafts to check** — the auto-generated entries; open one, correct it, tick "checked" and the flag is removed.
- **Never cited** — tick the ones to delete.

Every save is checked first (one well-formed entry, a usable key, no clash), written atomically, and the previous file is kept in `build/bib-backups/` (the latest 30). A save is refused if `volume.bib` changed after you opened the entry. New entries go beside the entry whose key sorts just before them, so the file is never reshuffled; `python3 scripts/bibliography/bibfile.py sort` shows what a full sort would change (`--apply` does it, as a one-time large diff).

## Edits made without Track Changes, and notes left for hand work

When a returned file is imported, the app runs the importer twice behind the scenes: once as usual, once with only the
tracked changes applied. Comparing the two tells which edits were tracked in Word and which were typed in without
Track Changes. On the review page:

- **Tracked changes** and **Edits made without Track Changes** are separate sections; each card carries a small tag.
  Untracked edits start accepted (the editor did write them) but are grouped so you can check them as a set.
- Every card has *change the new wording* (or *edit the paragraph*): fix the text before it goes in.
- Notes that merely repeat a card (the "new paragraph found" note; a tracked insertion whose text is already there as a
  paragraph or edit) are folded into that card, which says "Also recorded as a tracked insertion by …".
- **Paragraph break deleted** cards show the spot with a ¶. *Join them now* merges the two paragraphs; *Keep note* leaves
  the note in the chapter; *Dismiss* drops it.
- **Tracked insertion that could not be placed**: the text sits in a box. Edit it, choose *Put it here* (before the first
  paragraph, or after any paragraph) and press *Insert this text*.
- A new paragraph the importer put at the end (below "Unplaced review comments") asks you to choose its place.
- The commit message records how many untracked edits were accepted and how many texts were changed by hand.

## Editing in the Read view

With the page served by the app, hovering a paragraph or heading shows a ✎ at its left. It opens a **visual editor**: the paragraph
as formatted text, like Word. Type normally; select words and use **B**, *I*, Highlight, x² or Link (Cmd-B, Cmd-I, Cmd-K work too).
**+ Citation** searches the bibliography (author, title or key) and takes an optional page range; clicking a citation chip changes
or removes it. **+ Footnote** adds a note at the cursor and opens its text; clicking an existing footnote chip opens and edits that
note, and "Remove this footnote" takes mark and note out together. New notes are written into the chapter right after the
paragraph (and its comments); everything is saved in one step and one Undo takes it all back. A heading keeps its `##` and
`{.unnumbered}`; only its words are edited.

The visual editor never rewrites what it does not understand: before opening, it converts the paragraph to its tree and back and
checks it gets the identical text. If not (a table, a raw HTML tag, a lone `*`), the paragraph opens as **source text**, with a
Preview button, and **Source / Visual** switches between the two. Things it keeps as grey chips (inline code, `[]{#id}` anchors,
attribute spans, raw HTML) are kept exactly as written. Typed asterisks, brackets and the like are escaped so they cannot turn
into markup by accident.

Nothing is committed by an edit; Sync does that (or tick "save a version after every change" in the ··· menu of the Comments tab). If the chapter
changed since the page was drawn the save is refused and you reload. The other Read features: footnotes as margin notes (click a
marker to open, they stay open until Collapse), Word-style comment cards with Reply, Resolve and Delete written back to the file,
✎ Edit entry on bibliography entries (a field-by-field BibLaTeX editor), and a Preview / Markdown toggle.

## The chapter page, and navigation

Clicking a chapter's title opens its **chapter page**: what needs attention (places to settle, news from others, problems to
check), open items, comparisons with earlier versions, recent saved versions and your own recent edits, and buttons for
Read and edit, Comments, Take in a returned Word file, Layout. The top bar is Chapters, To do and comments, Bibliography
and a **More** menu (Take in a Word file, Layout, History and undo, Settings, Help); "Changes to settle" appears when there are any.
Help starts with a five-step getting-started list.

## Since you last looked

The app remembers, **on this computer only** (`build/looked.json`), the saved version of the volume at the moment you last marked
each chapter as seen. Chapters changed since by *other people's* saved versions are listed on the first page ("New from others
since you last looked": who, when, paragraphs changed or added, new comment threads and replies), on the chapter page, and after a
Sync ("Brought in from others"). **See what changed** opens the Changes view against that older text; **Mark as seen** (there, on the
chapter page, or "Mark all as seen") moves the marker to now. The first run counts everything as seen. Your own saved versions do not
count as news. This needs the volume to be a Git checkout.

## Changes view

The dashboard's "since baseline / since sent" links and the import's "whole file side by side" now open the same page as Read,
with insertions in green and deletions struck through, comments marked new or removed, the reference list diffed (new,
changed, no longer cited entries), and j / k to walk through the changes. Preview and Markdown views are both available.

## Changes to settle (conflicts)

When two people changed the very same words, the merge leaves both versions in the chapter file between `<<<<<<< yours`,
`=======` and `>>>>>>> others` (during a sync Git runs a rebase, and the marks say which side is which; Git's own
`ours`/`theirs`/`HEAD` marks are understood too). The **Changes to settle** page (it appears in the menu with a count when
there is something to settle, and the dashboard shows a red box) lists each place with the two versions side by side and the
differing words marked. Choose *keep yours*, *keep theirs*, *keep both*, *write it myself* or *keep neither*, per place or for the
whole chapter ("Keep yours everywhere"). Places left unchosen stay in the file. When the last place of a file is settled the file is
marked resolved for Git, and when that was the last file of a half-done sync (or merge) the sync continues; "Give up this sync" goes
back to before it. A chapter that still has conflict marks opens a notice in Read instead of a garbled page ("Read it anyway" is there).

## Problems found in the files ("to check")

`checks.py` reads each chapter file (no Pandoc needed) and lists, on the Mistakes tab and as a red/amber box on the dashboard:
a footnote mark with no note (the cause of Pandoc's "found N named footnote reference(s) ... produced N-1"; fix: write the note there
or take the mark out), a note nothing refers to, a note defined twice, a citation key that is not in the bibliography, a ==highlight==
that is not closed, an unclosed front-matter header, leftover conflict marks, and comments whose anchored words are gone.
Error messages from Pandoc and the other tools are turned into a plain sentence by `friendly.py`, with the original under "Technical details".

## Comment anchors

A comment sits after its paragraph and is anchored to a phrase of it. If the phrase is **edited in the app** (the pencil editor), the
anchor follows the edit: it becomes the words that now stand where the phrase stood. If the phrase is **simply missing** (and nothing says
where it went), the anchor moves to the **last word of the paragraph**: the Read view marks that word, and the check above lists the comment with
a "Move it to the last word" button that writes this into the file. Years and citations inside a phrase are ignored when matching, because the
page draws a citation differently from the file (`anchors.py`).

## History and undo

Every change the app makes to a chapter file (paragraph edits, highlights, replies and resolves, TODO and note fixes, settling conflicts,
restoring a version) goes through `undo.py`: the file as it was is kept in `build/undo/`, and the change is listed on the **History** page,
where it can be undone (if the chapter has changed since, the page says so and asks first). The messages after an edit carry an **Undo** button.
The last 300 changes are kept. This is separate from Git and covers changes that were never saved or synced. The **Help** page explains the app's terms.

## Tests

`VOLUME_REPO=<path to the volume> python3 -m unittest discover -s tests` runs the checks (about 100, a few seconds): the paragraph merge, conflict settling (including a
real half-done sync in a throw-away Git repository), anchors, problem checks, Open items actions, paragraph edits, the visual editor's Markdown conversion (run under Node, skipped without it) and its note saving, "since you last looked", versions, undo, and a
smoke test that starts the server on a free port and opens every page. They build their own small volume in a temporary folder and never touch
yours. Two of them need Pandoc 3 (they are skipped without it).


## Bibliography, entry editor and volume details

- **Bibliography page**: all entries with search (author, title, year, key, DOI, ISBN), paging, filters, and editing in place; one line under the title for what needs doing, and a menu with the groups and their numbers. "＋ New entry" opens the shared entry editor.
- **Entry editor** (`bibedit.js`, also used in the Read view, the cite picker and the Markdown view): a Fields form and a BibLaTeX source tab, a lookup bar (DOI and ISBN via Crossref / Open Library / Google Books, or author and title), "Protect capitals" for `{{ }}`, BibLaTeX tips, live "worth a look" notes and a preview. Saving goes through the same validated, backed-up path as before.
- **Damaged entries** (`bibtools.py`): a check of the information (missing parts, garbled characters, HTML in titles, odd years, bad DOI/ISBN, run-together authors, duplicates), listed under "Look damaged" in the menu.
- **Read view**: open notes stay open while you click other notes or the text and close when you click in the margins; the marker lights up with the note; citation chips have "Edit entry"; the picker has "New bibliography entry"; the preview shows a footnote as a footnote (no parentheses) and a paragraph with its notes. The Markdown view has a pencil per block and hover "Edit entry" on `[@key]`.
- **Import** takes a new paper (Word or PDF; PDF needs `pymupdf`) as well as a returned Word file.
- **Volume details**: Settings edits the `volume:` block of `_toc.yaml` and `project.yaml`; the chapter page has "Chapter details…" for the front matter (standard fields, authors, custom attributes, raw YAML). Edits are line-level (`yamledit.py`), keep comments, and are undoable.

## The workspace window, and running as an app

`/workspace` is the main entry point: one window with a sidebar (the chapters with status dot and open-item count, and the
tools), a top bar (back/forward, ⌘K search and commands, the save/sync state with a Sync button, running exports and imports) and
the page itself in a frame. The older pages are unchanged; when framed they hide their own navigation (`ui.js` sets class `emb`
on `<html>`), links that would open a new tab stay in the window, and the browser's `confirm()` boxes are replaced by in-page ones
(`ask()` / `ask2(form, msg)` in `ui.js`; a test makes sure `confirm(` is not used again). Opening `/` still works in a plain tab.

Own window instead of a browser tab (macOS): `pip3 install pywebview`, then `python3 volume.py app --window`.
`launch.sh` (and so `Suntagma.app` from `make_app.sh`) uses the window automatically when pywebview is importable, and the
browser otherwise. The window closes the app. Links to other websites are handed to the default browser (`/open-url`).
Not yet done for a fully self-contained download: bundling Python, pandoc and the volume's Python packages into the .app, code
signing and notarization. LaTeX (for PDFs) cannot be bundled and stays a separate install.

## Packaging, setup check, updates

- `packaging/` builds a self-contained `Suntagma.app` (own Python, pandoc, packages): `bash packaging/build_app.sh [--dmg]` on a Mac; see `packaging/README.md`, including the draft Homebrew formula and cask.
- App settings, "Setup and updates" tab: what is installed, one-click installs (Homebrew, TinyTeX) and Updates (on a first launch also getting a volume from its Git address).

## License

Suntagma is free software under the GNU Affero General Public License, version 3 or (at your option) any later version:
see [LICENSE](LICENSE). The built app also carries Pandoc, GNU make, Typst, Python and other programs under their own
licenses; [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) lists them and says what a download of the app must include.
