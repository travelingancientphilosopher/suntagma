# Suntagma

**An (humblingly admitted vibe-coded) grand unified editor and manager for academic writing projects** grounded in Markdown-formatted plain text files, built on [Pandoc](https://pandoc.org), [Typst](https://typst.app) and LaTeX.

Suntagma is for scholars who write papers, edit volumes or translate texts, and whose co-authors and publishers work in Word. You write and edit in one window, exchange Word files with everyone else, and keep the text itself in plain files that belong to you.

![A chapter of an edited volume, with comments, footnotes and suggested changes beside the text](docs/images/edited-volume.png)

## What you can make

- **A paper**, on your own or with co-authors.
- **An edited volume**, with its chapters, their authors, and an overview of who has which chapter and what is waiting for you.
- **A facing translation**, with the original and the translation side by side, section by section, and room for a commentary.

![A facing translation, with Greek on the left and English on the right](docs/images/facing-translation.png)

## What it does

- **Word files, out and back in.** Send a Word file with comments and tracked changes. When it comes back, go through the changes one by one, including those made without Track Changes.
- **Comments and suggestions.** Discuss a passage beside the text, suggest changes instead of making them, and see everything still open in one list.
- **References.** Add works by DOI, ISBN or title, or copy them from a Zotero export. Suntagma points out citations with no entry and entries that look damaged, and formats the bibliography in the style you choose.
- **Versions.** Save versions as you go, see what changed between them, and return to an earlier one. Projects can be shared with co-editors through a Git repository.
- **Layout and export.** Set the page and type with a preview beside them. Papers and chapters export to PDF, Word, OpenDocument, EPUB, web page, LaTeX, JATS and Markdown. Whole volumes and translations have fewer formats for now.

## Your files, with or without the app

This is the main idea behind Suntagma. A project is an ordinary folder of plain files that you can open anywhere:

- the **text**, in Markdown;
- the **references**, in a BibLaTeX file;
- the **layout**, in a `style/` folder with Pandoc settings, filters and a Word template;
- a **Makefile** with the build commands, and a README that explains them.

So you can write in another editor, such as iA Writer, and come to Suntagma for the editorial work: comments, returned Word files, references and layout. It reads the same files, so your changes are there when you come back.

You can also build everything from the Terminal, with the same tools the app uses. In a paper's folder, for example:

```bash
make                # lists what you can build
make pdf            # the PDF
make docx-author    # a Word file for co-authors
```

`make` uses the build tools that come with Suntagma. "Include build tools" in the app copies them into the project, which then builds on a computer without Suntagma. Even without them, plain Pandoc is enough for a paper or a chapter:

```bash
pandoc paper.md --defaults style/defaults/docx.yaml -o paper.docx
```

## Install

Suntagma comes in two versions:

- **Mac:** an app with its own windows and menus. This is the main version.
- **Web:** the same app in a browser, hosted on your own server.

**Linux** has a first build, for Ubuntu 22.04 and later and similar systems. It opens there, but has had little testing. **Windows** does not work properly yet.

### On a Mac

**There is no ready-made download yet.** The first one will appear on the [Releases page](https://github.com/travelingancientphilosopher/suntagma/releases). It will not be signed by Apple, so macOS will refuse to open it the first time. You only need to allow it once:

1. Try to open Suntagma, and close the warning.
2. Within an hour, go to System Settings > Privacy & Security, scroll down to Security, and click Open Anyway.
3. Enter your password. From then on, Suntagma opens with a double-click.

On macOS 14 or earlier, you can right-click the app and choose Open instead.

Until the download is available, you can run Suntagma on a Mac from its source, if you are comfortable with the Terminal. With [Homebrew](https://brew.sh) installed:

```bash
brew install python pandoc typst
git clone https://github.com/travelingancientphilosopher/suntagma.git
cd suntagma
./launch.sh
```

The first start takes a little longer, because it downloads a few Python packages. Then choose what you want to make, or start from Word files you already have. Facing translations and whole-volume PDFs also need LaTeX, which the app offers to install.

### On the web

You need a server that runs Docker. The [server guide](deploy/README.md) explains, step by step, how to install, update and back it up, and who to invite.

## Status

Suntagma is at version 0.1.0, and it is young. It is developed and used on a Mac. Keep a backup of anything you care about, and please [report problems](https://github.com/travelingancientphilosopher/suntagma/issues).

## For developers

[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) explains how to run, test and build the app, and where things are in the code.

## License

Suntagma is free software under the [GNU Affero General Public License](LICENSE), version 3 or (at your option) any later version. The programs and files it includes keep their own licenses, listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
