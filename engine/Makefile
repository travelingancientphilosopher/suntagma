lc = $(subst A,a,$(subst B,b,$(subst C,c,$(subst D,d,$(subst E,e,$(subst F,f,$(subst G,g,$(subst H,h,$(subst I,i,$(subst J,j,$(subst K,k,$(subst L,l,$(subst M,m,$(subst N,n,$(subst O,o,$(subst P,p,$(subst Q,q,$(subst R,r,$(subst S,s,$(subst T,t,$(subst U,u,$(subst V,v,$(subst W,w,$(subst X,x,$(subst Y,y,$(subst Z,z,$1))))))))))))))))))))))))))
### Suntagma engine -- the editing pipeline shared by every volume and paper
###
### All targets run pandoc from the repo root, so every path in
### style/defaults/*.yaml and chapter frontmatter is root-relative
### (no "../"). See README.md for the full explanation of each target.

SHELL := /bin/bash

# Where the scripts are. A project normally has none of its own and uses the app's engine (ENGINE, a link the app
# keeps up to date); a project with its own scripts/ (an older volume, or one whose tools were frozen) uses those.
# The app's settings folder; volume-editor is its name from before December 2026.
APP_FOLDER := $(firstword $(wildcard $(HOME)/.config/suntagma $(HOME)/.config/volume-editor) $(HOME)/.config/suntagma)
ENGINE ?= $(APP_FOLDER)/engine
# on Windows the app passes C:\Users\...; bash in the recipes needs forward slashes
override ENGINE := $(subst \,/,$(ENGINE))
TOOLS ?= $(if $(wildcard scripts/common/project.py),.,$(ENGINE))
export VOLUME_ROOT ?= $(CURDIR)
# Where the chapter files are (project.yaml `chapters:`): chapters/ in a volume, the folder itself in a paper.
CHAPTERS_DIR ?= $(or $(shell VOLUME_ROOT="$(CURDIR)" python3 "$(TOOLS)/scripts/common/project.py" --chapters-dir 2>/dev/null | tail -1),chapters)

# A project without a .venv of its own uses the app's (~/.config/suntagma/venv, made by the app's launcher).
ifeq ($(wildcard .venv/bin/python3),)
ifneq ($(wildcard $(APP_FOLDER)/venv/bin/python3),)
export PATH := $(APP_FOLDER)/venv/bin:$(PATH)
endif
endif

# Use the project's virtualenv automatically when it exists (no `source` needed).
VENV ?= .venv
ifneq ($(wildcard $(VENV)/bin/python3),)
export PATH := $(abspath $(VENV)/bin):$(PATH)
export VIRTUAL_ENV := $(abspath $(VENV))
endif

# Per-machine settings (git-ignored): copy local.mk.example to local.mk and
# set e.g. MASTERBIB there. Included BEFORE the defaults below, so its values
# win over them; a value given on the command line still wins over both.
-include local.mk

# volume, paper or facing (project.yaml `type:`). A paper's one text is paper.md, so CHAPTER defaults to "paper" there.
PROJECT_TYPE ?= $(or $(filter paper volume facing,$(shell VOLUME_ROOT="$(CURDIR)" python3 "$(TOOLS)/scripts/common/project.py" --type 2>/dev/null | tail -1)),volume)
CHAPTER ?= $(if $(filter paper,$(PROJECT_TYPE)),paper)
PART ?=
LOCK ?=
DOCX ?=
ID ?=
OUT ?=
REF ?=
COMMENTMODE ?= clean
VARIANT ?=
ROUND ?=
DEST ?=
DATE ?=
MASTERBIB ?=
APPLY ?=
PARSEUNMATCHED ?=
STRIPBIB ?=
NOCHANGES ?=

BUILD := build
DOCX_DIR := $(BUILD)/docx
PDF_DIR := $(BUILD)/pdf

# One export in another citation style:  make chapter-pdf CHAPTER=<id> CSLFILE=style/<file>.csl
# (pandoc ignores a --csl given after a defaults file's own csl:, so the three defaults files are copied with the
# style swapped, into build/_defaults/, and the build reads those. The volume-wide style is `csl:` in project.yaml.)
CSLFILE ?=
# project.yaml's `csl:` is the style: when the defaults files still name another one (set up by hand), build with it
# (a # inside $(shell …) starts a comment in the Mac's make 3.81, so the character comes from a variable)
CSL_HASH := \#
PROJECT_CSL := $(shell sed -n 's/^csl:[[:space:]]*["'"'"']*\([^"'"'"'[:space:]$(CSL_HASH)]*\).*/\1/p' project.yaml 2>/dev/null | head -1)
DEFAULTS_CSL := $(shell sed -n 's/^csl:[[:space:]]*["'"'"']*\([^"'"'"'[:space:]$(CSL_HASH)]*\).*/\1/p' style/defaults/pdf.yaml 2>/dev/null | head -1)
ifeq ($(CSLFILE),)
ifneq ($(PROJECT_CSL),)
ifneq ($(PROJECT_CSL),$(DEFAULTS_CSL))
ifneq ($(wildcard $(PROJECT_CSL)),)
CSLFILE := $(PROJECT_CSL)
endif
endif
endif
endif
DEFAULTS_DIR := style/defaults
ifneq ($(CSLFILE),)
DEFAULTS_DIR := $(BUILD)/_defaults
$(shell mkdir -p $(DEFAULTS_DIR) && for f in style/defaults/*.yaml; do sed 's|^csl:.*|csl: $(CSLFILE)|' $$f > $(DEFAULTS_DIR)/$$(basename $$f); done)
endif

# Page and type (project.yaml `page:`): paper, font, text and footnote sizes, line spacing and margins for the PDF and
# the Word file, both or each. When set, the defaults files are copied with them into build/_page/<name>/ and the builds
# read those; the house style in style/ is not changed. See scripts/export/page_setup.py.
PAGE_SETUP_PY := $(firstword $(wildcard $(TOOLS)/scripts/export/page_setup.py $(ENGINE)/scripts/export/page_setup.py))
ifneq ($(PAGE_SETUP_PY),)
PAGE_DIR := $(shell VOLUME_ROOT="$(CURDIR)" python3 "$(PAGE_SETUP_PY)" --defaults "$(DEFAULTS_DIR)" --out "$(BUILD)/_page/$(notdir $(DEFAULTS_DIR))" | tail -1)
ifneq ($(PAGE_DIR),)
override DEFAULTS_DIR := $(PAGE_DIR)
endif
endif

# scripts/export/compare_docx.py needs PyUNO (the `uno` module) to drive
# LibreOffice's compare engine, and on macOS that only exists inside
# LibreOffice.app's own bundled Python framework -- system python3 can't
# import it at all. On macOS, auto-detect that framework's python3 (glob
# for whatever version is installed, rather than hardcoding one) and set
# the PYTHONPATH/DYLD_LIBRARY_PATH it needs; elsewhere just use python3.
UNAME_S := $(shell uname -s)
ifeq ($(UNAME_S),Darwin)
LO_PYTHON := $(shell ls /Applications/LibreOffice.app/Contents/Frameworks/LibreOfficePython.framework/Versions/*/bin/python3 2>/dev/null | head -1)
ifneq ($(LO_PYTHON),)
COMPARE_PYTHON := PYTHONPATH="/Applications/LibreOffice.app/Contents/Resources:$$PYTHONPATH" \
	DYLD_LIBRARY_PATH="/Applications/LibreOffice.app/Contents/Frameworks:$$DYLD_LIBRARY_PATH" \
	$(LO_PYTHON)
else
COMPARE_PYTHON := python3
endif
else
COMPARE_PYTHON := python3
endif

.PHONY: tidy-notes help help-paper help-volume help-facing pdf docx-internal docx-author docx-tracked docx-compare docx-pair docx-word-compare changes setup-git shift-footnotes chapter-docx-internal chapter-docx-author chapter-docx-tracked chapter-docx-compare chapter-docx-pair \
        chapter-docx-word-compare \
        chapter-pdf volume-docx-internal volume-docx-author volume-pdf publish-return \
        ingest ingest-bibliography import import-full import-merge review-export review-export-internal todos author-asks baseline bibliography link-citations lint status wordcount \
        spellcheck spell-vocab spell-accept spell-accept-flagged spell-seed clean reference-docx

# `make` alone lists the targets for THIS kind of project: a paper (paper.md at the top, no CHAPTER= needed), a volume
# (chapters/, CHAPTER=<id>), or a facing translation (text/ parts and chapters/). An older project.py without --type
# (a frozen project) prints something else, which the filter turns into "volume".
.DEFAULT_GOAL := help
HELP_EMPTY :=
HELP_SP := $(HELP_EMPTY) $(HELP_EMPTY)
HELP_HASH := \#
help: help-$(PROJECT_TYPE)

# What every kind of project shares. $(OCH) is " [CHAPTER=<id>]" in a volume or facing translation (optional there:
# without it, every chapter), empty in a paper. ROW prints one aligned line: command, then what it does
# (on the next line when the command is too long).
ROW = @bash -c 'if [ -z "$$2" ]; then printf "  %s\n" "$$1"; elif [ $${$(HELP_HASH)1} -gt 40 ]; then printf "  %s\n  %-40s %s\n" "$$1" "" "$$2"; else printf "  %-40s %s\n" "$$1" "$$2"; fi' _
define HELP_CHECKS
	@echo ""
	@echo "Checks:"
	$(ROW) "make todos$(OCH)" "every TODO: marker, as a checklist (build/todos.md)"
	$(ROW) "make lint$(OCH)" "style/consistency checks"
	$(ROW) "make wordcount$(OCH)" "word counts$(if $(OCH), vs the volume's targets)"
	$(ROW) "make tidy-notes$(OCH) [NOTES=end]" "note texts under their paragraphs (or all at the end)"
	$(ROW) "make spellcheck$(OCH)" "spelling (Vale + word list), repeated words, house style;"
	$(ROW) "  [LT=1] [SPELLLANG=en-GB] [VERBOSE=1]" "LT=1 adds LanguageTool grammar checks. Report only."
	$(ROW) "make spell-vocab$(OCH)" "unknown words ranked by use (name/term candidates)"
	$(ROW) "make spell-accept WORDS=\"w1 w2\"" "add words to the shared word list"
	$(ROW) "make spell-accept-flagged$(OCH)" "accept EVERY unknown word now flagged (after fixing the"
	$(ROW) "  [EXCEPT=\"w1 w2\"] [YES=1]" "real typos); shows the list and asks first"
	$(ROW) "make spell-seed" "seed the word list with names from the bibliography"
	@echo ""
	@echo "Housekeeping:"
	$(ROW) "make setup-git" "one-time: git diff shows the text one sentence per line"
	$(ROW) "make reference-docx" "rebuild style/reference.docx from build_reference_docx.py"
	$(ROW) "make clean" "remove build/"
endef

# The Word round trip for one text. $(CH) is " CHAPTER=<id>" (required) in a volume or facing translation, empty in a
# paper; $(WHAT) "the paper" or "the chapter"; $(MD) its file; $(BIBFILE) the bibliography file.
define HELP_ROUNDTRIP
	@echo ""
	@echo "Word round trip:"
	$(ROW) "make ingest DOCX=<path>$(CH)" "one-time: bring an author's .docx (or PDF) in as $(MD)"
	$(ROW) "  [BIBDOCX=<path>]" "add the bibliography if it came as a separate .docx"
	$(ROW) "make import DOCX=<path>$(CH)" "merge a returned .docx: comment threads become REVIEW"
	$(ROW) "  [NOCHANGES=1]" "blocks, tracked changes are applied (NOCHANGES=1: comments"
	$(ROW) "" "only). Writes $(MD:.md=_reviewed.md); nothing is overwritten."
	$(ROW) "make import-merge DOCX=<file>$(CH)" "three-way merge of a Word-compare docx (sent vs returned)"
	$(ROW) "  [OWN=<author>] [MASTERBIB=<path>]" "into the current text; conflicts marked <<<<<<<"
	$(ROW) "make import-full DOCX=<path>$(CH)" "older route: regenerates the whole text -- prefer make import"
	$(ROW) "make changes$(CH)" "what changed in the text and the citations since the baseline,"
	$(ROW) "  [SINCE=baseline|sent|<git-ref>]" "the last sent version or a git ref (an HTML page, opened)"
	$(ROW) "make baseline$(CH) [REF=<git-ref>]" "reset the tracked-changes baseline of $(WHAT)"
	$(ROW) "make publish-return$(CH) ROUND=<n>" "build + copy into an author-returns folder"
	$(ROW) "  VARIANT=<tracked-changes|to-author-comments|clean|pair> DEST=<path>" ""
	$(ROW) "make author-asks$(CH)" "the open comment threads as a list of asks for an email"
	$(ROW) "  [ALL=1] [FORMAT=markdown]" ""
	@echo ""
	@echo "Bibliography:"
	$(ROW) "make link-citations$(CH)" "match footnote citations against your Zotero/BibLaTeX"
	$(ROW) "  MASTERBIB=<path> [APPLY=1]" "library and rewrite them as [@citekey]; PARSEUNMATCHED=1"
	$(ROW) "  [PARSEUNMATCHED=1] [FROMFOOTNOTES=1]" "drafts entries for the rest"
	$(ROW) "make bibliography$(CH)" "match the typed bibliography of $(WHAT) against MASTERBIB"
	$(ROW) "  MASTERBIB=<path> [APPLY=1]" "and copy what is missing into $(BIBFILE) (dry run unless APPLY=1)"
	$(ROW) "make ingest-bibliography$(CH)" "add a bibliography sent as a separate .docx"
	$(ROW) "  BIBDOCX=<path> [APPLY=1] [REPLACE=1]" "(dry run unless APPLY=1)"
	$(ROW) "make shift-footnotes$(CH) [APPLY=1]" "move each footnote under the paragraph that cites it"
endef

help-paper: CH :=
help-paper: OCH :=
help-paper: WHAT := the paper
help-paper: MD := paper.md
help-paper: BIBFILE := paper-library.bib
help-paper:
	@echo "Targets for this paper (paper.md + paper-library.bib; no CHAPTER= needed):"
	@echo "  make pdf                           reviewer PDF                              -> build/pdf/paper.pdf"
	@echo "  make docx-author                   Word file for co-authors/readers (only to-author comments)"
	@echo "  make docx-internal                 Word file with every comment"
	@echo "  make docx-tracked                  Word file with real tracked changes against the baseline snapshot"
	@echo "  make docx-compare                  the same from LibreOffice's compare engine (no editorial comments)"
	@echo "  make docx-pair [COMMENTMODE=author|internal] [SINCE=<date|sent|git-ref>]"
	@echo "                                     plain baseline + current docx, for Word's own Review > Compare"
	@echo "  make docx-word-compare             macOS only: real Word's compare via a VBA macro (one-time setup, see README)"
	@echo "  (Word files land in build/docx/paper-<kind>.docx. Add NOABSTRACT=1 to leave the abstract out,"
	@echo "   CSLFILE=style/<file>.csl for another citation style.)"
	$(HELP_ROUNDTRIP)
	$(HELP_CHECKS)

help-volume: CH := $(HELP_SP)CHAPTER=<id>
help-volume: OCH := $(HELP_SP)[CHAPTER=<id>]
help-volume: WHAT := the chapter
help-volume: MD := chapters/<id>.md
help-volume: BIBFILE := bib/volume.bib
help-volume:
	@echo "Targets for this volume (chapters/<id>.md; CHAPTER=<id> is the file name without .md):"
	@echo "One chapter:"
	@echo "  make chapter-pdf           CHAPTER=<id>   clean reviewer PDF"
	@echo "  make chapter-docx-author   CHAPTER=<id>   author-facing docx (only to-author comments)"
	@echo "  make chapter-docx-internal CHAPTER=<id>   internal review docx (all comments)"
	@echo "  make chapter-docx-tracked  CHAPTER=<id>   author-facing docx with real Word tracked changes"
	@echo "                                             against the chapter's baseline snapshot"
	@echo "  make chapter-docx-compare  CHAPTER=<id>   the same from LibreOffice's compare engine (no editorial comments)"
	@echo "  make chapter-docx-pair     CHAPTER=<id> [COMMENTMODE=author|internal] [SINCE=<date|sent|git-ref>]"
	@echo "                                             plain baseline + current docx, for Word's own Review > Compare"
	@echo "  make chapter-docx-word-compare CHAPTER=<id>  macOS only: real Word's compare via a VBA macro (see README)"
	@echo "The whole volume:"
	@echo "  make volume-pdf                           full-volume reviewer PDF"
	@echo "  make volume-docx-author                   full-volume author-facing docx"
	@echo "  make volume-docx-internal                 full-volume internal docx"
	@echo "  make review-export [COMMENTMODE=clean|author|internal] [OUT=<dir>] [INCLUDESTUBS=1] [NOPDF=1] [NODOCX=1]"
	@echo "                                             one PDF (combined bibliography) + one docx per chapter, for review"
	@echo "  make review-export-internal [PDF=1] [INCLUDESTUBS=1] [OUT=<dir>]"
	@echo "                                             the editors' set: Word files WITH all comments (sent versions recorded)"
	@echo "  make status [STATUS=<s>...] [FLAT=1] [WORDS=1|only]   chapters grouped by their frontmatter status"
	@echo "  (add NOABSTRACT=1 to leave the abstracts out, CSLFILE=style/<file>.csl for another citation style)"
	$(HELP_ROUNDTRIP)
	$(HELP_CHECKS)

help-facing: CH := $(HELP_SP)CHAPTER=<id>
help-facing: OCH := $(HELP_SP)[CHAPTER=<id>]
help-facing: WHAT := the chapter
help-facing: MD := chapters/<id>.md
help-facing: BIBFILE := library.bib
help-facing:
	@echo "Targets for this facing translation (text/<part>.<lang>.md pairs; contents.yaml gives the order):"
	@echo "  make facing-pdf                            the whole book, original and translation on facing pages"
	@echo "                                             (LaTeX reledmac/reledpar)            -> build/pdf/"
	@echo "  make facing-docx PART=text/<name> [LOCK=none|left|right]"
	@echo "                                             one part as a Word table (§ | original | translation)"
	@echo "  make facing-import PART=text/<name> DOCX=<path> [APPLY=1]"
	@echo "                                             bring that table back, row by row into the two files"
	@echo "                                             (writes <name>.<lang>_reviewed.md; APPLY=1 rewrites the files)"
	@echo ""
	@echo "The one-language chapters (chapters/<id>.md: introduction, commentary, appendices):"
	@echo "  make chapter-pdf           CHAPTER=<id>   reviewer PDF of one chapter"
	@echo "  make chapter-docx-author   CHAPTER=<id>   Word file (only to-author comments)"
	@echo "  make chapter-docx-internal CHAPTER=<id>   Word file with every comment"
	@echo "  make chapter-docx-tracked  CHAPTER=<id>   Word file with tracked changes against the baseline"
	$(HELP_ROUNDTRIP)
	$(HELP_CHECKS)

# A paper's short names: the chapter targets with CHAPTER=paper (the default in a paper, so both spellings work).
PAPER_SHORT := pdf docx-internal docx-author docx-tracked docx-compare docx-pair docx-word-compare
ifeq ($(PROJECT_TYPE),paper)
$(PAPER_SHORT): %: chapter-%
else
$(PAPER_SHORT):
	@echo "make $@ is for a paper. Here: make chapter-$@ CHAPTER=<id>$(if $(filter facing,$(PROJECT_TYPE)), (or make facing-pdf),$(if $(filter pdf docx-internal docx-author,$@), (one chapter) or make volume-$@ (the whole volume)))"; exit 1
endif

$(DOCX_DIR) $(PDF_DIR):
	mkdir -p $@

# --- single chapter -----------------------------------------------------

chapter-docx-internal: $(DOCX_DIR)
	@test -n "$(CHAPTER)" || (echo "usage: make chapter-docx-internal CHAPTER=<id>"; exit 1)
	@python3 $(TOOLS)/scripts/roundtrip/sent_version.py snapshot --id "$(CHAPTER)"
	pandoc $(CHAPTERS_DIR)/$(CHAPTER).md \
		--defaults $(DEFAULTS_DIR)/docx.yaml \
		-M commentmode=internal \
		$(if $(NOABSTRACT),-M noabstract=true) \
		-o $(DOCX_DIR)/$(CHAPTER)-internal.docx
	python3 $(TOOLS)/scripts/export/fix_table_cell_styles.py $(DOCX_DIR)/$(CHAPTER)-internal.docx
	@echo "wrote $(DOCX_DIR)/$(CHAPTER)-internal.docx"

chapter-docx-author: $(DOCX_DIR)
	@test -n "$(CHAPTER)" || (echo "usage: make chapter-docx-author CHAPTER=<id>"; exit 1)
	@python3 $(TOOLS)/scripts/roundtrip/sent_version.py snapshot --id "$(CHAPTER)"
	pandoc $(CHAPTERS_DIR)/$(CHAPTER).md \
		--defaults $(DEFAULTS_DIR)/docx.yaml \
		-M commentmode=author \
		$(if $(NOABSTRACT),-M noabstract=true) \
		-o $(DOCX_DIR)/$(CHAPTER)-author.docx
	python3 $(TOOLS)/scripts/export/fix_table_cell_styles.py $(DOCX_DIR)/$(CHAPTER)-author.docx
	@echo "wrote $(DOCX_DIR)/$(CHAPTER)-author.docx"

chapter-docx-tracked: $(DOCX_DIR)
	@test -n "$(CHAPTER)" || (echo "usage: make chapter-docx-tracked CHAPTER=<id>"; exit 1)
	@python3 $(TOOLS)/scripts/roundtrip/sent_version.py snapshot --id "$(CHAPTER)"
	python3 $(TOOLS)/scripts/export/build_tracked_md.py --id "$(CHAPTER)"
	pandoc build/_tracked/$(CHAPTER).md \
		--defaults $(DEFAULTS_DIR)/docx-tracked.yaml \
		-M commentmode=author \
		$(if $(NOABSTRACT),-M noabstract=true) \
		-o $(DOCX_DIR)/$(CHAPTER)-tracked.docx
	python3 $(TOOLS)/scripts/export/fix_table_cell_styles.py $(DOCX_DIR)/$(CHAPTER)-tracked.docx
	@echo "wrote $(DOCX_DIR)/$(CHAPTER)-tracked.docx"

chapter-docx-compare: $(DOCX_DIR)
	@test -n "$(CHAPTER)" || (echo "usage: make chapter-docx-compare CHAPTER=<id>"; exit 1)
	@python3 $(TOOLS)/scripts/roundtrip/sent_version.py snapshot --id "$(CHAPTER)"
	$(COMPARE_PYTHON) $(TOOLS)/scripts/export/compare_docx.py --id "$(CHAPTER)" $(if $(SINCE),--since "$(SINCE)")

chapter-docx-pair: $(DOCX_DIR)
	@test -n "$(CHAPTER)" || (echo "usage: make chapter-docx-pair CHAPTER=<id> [COMMENTMODE=author|internal]"; exit 1)
	@python3 $(TOOLS)/scripts/roundtrip/sent_version.py snapshot --id "$(CHAPTER)"
	python3 $(TOOLS)/scripts/export/compare_docx.py --id "$(CHAPTER)" --pair-only --commentmode "$(COMMENTMODE)" $(if $(SINCE),--since "$(SINCE)")

chapter-docx-word-compare: $(DOCX_DIR)
	@test -n "$(CHAPTER)" || (echo "usage: make chapter-docx-word-compare CHAPTER=<id>"; exit 1)
	@python3 $(TOOLS)/scripts/roundtrip/sent_version.py snapshot --id "$(CHAPTER)"
	python3 $(TOOLS)/scripts/export/compare_docx_word.py --id "$(CHAPTER)"

publish-return: $(DOCX_DIR)
	@test -n "$(CHAPTER)" || (echo "usage: make publish-return CHAPTER=<id> VARIANT=<tracked-changes|to-author-comments|clean|pair> ROUND=<n> DEST=<path>"; exit 1)
	@test -n "$(VARIANT)" || (echo "usage: make publish-return CHAPTER=<id> VARIANT=<tracked-changes|to-author-comments|clean|pair> ROUND=<n> DEST=<path>"; exit 1)
	@test -n "$(ROUND)" || (echo "usage: make publish-return CHAPTER=<id> VARIANT=<tracked-changes|to-author-comments|clean|pair> ROUND=<n> DEST=<path>"; exit 1)
	@test -n "$(DEST)" || (echo "usage: make publish-return CHAPTER=<id> VARIANT=<tracked-changes|to-author-comments|clean|pair> ROUND=<n> DEST=<path>"; exit 1)
	python3 $(TOOLS)/scripts/export/publish_return.py --id "$(CHAPTER)" --variant "$(VARIANT)" --round "$(ROUND)" --dest "$(DEST)" $(if $(DATE),--date "$(DATE)")

chapter-pdf: $(PDF_DIR)
	@test -n "$(CHAPTER)" || (echo "usage: make chapter-pdf CHAPTER=<id>"; exit 1)
	pandoc $(CHAPTERS_DIR)/$(CHAPTER).md \
		--defaults $(DEFAULTS_DIR)/pdf.yaml \
		$(if $(NOABSTRACT),-M noabstract=true) \
		-o $(PDF_DIR)/$(CHAPTER).pdf \
	|| { test -f $(DEFAULTS_DIR)/pdf-latex.yaml && echo "Typst could not make the PDF: making it with LaTeX instead" && \
	     pandoc $(CHAPTERS_DIR)/$(CHAPTER).md --defaults $(DEFAULTS_DIR)/pdf-latex.yaml \
		$(if $(NOABSTRACT),-M noabstract=true) -o $(PDF_DIR)/$(CHAPTER).pdf; }
	@echo "wrote $(PDF_DIR)/$(CHAPTER).pdf"

# --- full volume ---------------------------------------------------------
# Assembles all non-stub chapters into build/_volume.md first (see
# scripts/export/assemble_volume.py), then runs that through the same
# defaults files used for single chapters.

$(BUILD)/_volume.md: $(wildcard $(CHAPTERS_DIR)/_toc.yaml) $(TOOLS)/scripts/export/assemble_volume.py $(wildcard $(CHAPTERS_DIR)/*.md)
	python3 $(TOOLS)/scripts/export/assemble_volume.py --out $(BUILD)/_volume.md

volume-docx-internal: $(BUILD)/_volume.md $(DOCX_DIR)
	pandoc $(BUILD)/_volume.md \
		--defaults $(DEFAULTS_DIR)/docx.yaml \
		-M commentmode=internal \
		$(if $(NOABSTRACT),-M noabstract=true) \
		-o $(DOCX_DIR)/volume-internal.docx
	python3 $(TOOLS)/scripts/export/fix_table_cell_styles.py $(DOCX_DIR)/volume-internal.docx
	@echo "wrote $(DOCX_DIR)/volume-internal.docx"

volume-docx-author: $(BUILD)/_volume.md $(DOCX_DIR)
	pandoc $(BUILD)/_volume.md \
		--defaults $(DEFAULTS_DIR)/docx.yaml \
		-M commentmode=author \
		$(if $(NOABSTRACT),-M noabstract=true) \
		-o $(DOCX_DIR)/volume-author.docx
	python3 $(TOOLS)/scripts/export/fix_table_cell_styles.py $(DOCX_DIR)/volume-author.docx
	@echo "wrote $(DOCX_DIR)/volume-author.docx"

# the whole volume stays with LaTeX (its chapter openings and running heads are LaTeX); a chapter's PDF uses Typst
# when page_setup.py chose it (pdf.yaml is then the Typst build and pdf-latex.yaml the LaTeX one)
PDF_LATEX_DEFAULTS = $(if $(wildcard $(DEFAULTS_DIR)/pdf-latex.yaml),$(DEFAULTS_DIR)/pdf-latex.yaml,$(DEFAULTS_DIR)/pdf.yaml)

volume-pdf: $(BUILD)/_volume.md $(PDF_DIR)
	pandoc $(BUILD)/_volume.md \
		--defaults $(PDF_LATEX_DEFAULTS) \
		$(if $(NOABSTRACT),-M noabstract=true) \
		-o $(PDF_DIR)/volume.pdf
	@echo "wrote $(PDF_DIR)/volume.pdf"

# --- facing translation (type: facing) -----------------------------------
# text/<part>.<left>.md + .<right>.md, paired by paragraph ids; see scripts/facing/.

facing-pdf: $(PDF_DIR)
	python3 $(TOOLS)/scripts/facing/facing_pdf.py $(if $(PART),--part "$(PART)") $(if $(FROM),--from "$(FROM)") $(if $(TO),--to "$(TO)") $(if $(CSLFILE),--csl "$(CSLFILE)") $(if $(OUT),--out "$(OUT)")

facing-docx: $(DOCX_DIR)
	@test -n "$(PART)" || (echo "usage: make facing-docx PART=text/<name> [LOCK=none|left|right]"; exit 1)
	python3 $(TOOLS)/scripts/facing/facing_docx.py --part "$(PART)" $(if $(LOCK),--lock "$(LOCK)") $(if $(OUT),--out "$(OUT)")

facing-import:
	@test -n "$(PART)" -a -n "$(DOCX)" || (echo "usage: make facing-import PART=text/<name> DOCX=<path> [APPLY=1]"; exit 1)
	python3 $(TOOLS)/scripts/facing/facing_import.py --part "$(PART)" --docx "$(DOCX)" $(if $(APPLY),--apply)

# --- editorial round-trip -------------------------------------------------

ingest:
	@test -n "$(or $(PDF),$(DOCX))" || (echo "usage: make ingest DOCX=<path.docx|path.pdf> CHAPTER=<chapter-id>   (ID= and PDF= work too)"; exit 1)
	@test -n "$(or $(ID),$(CHAPTER))" || (echo "usage: make ingest DOCX=<path.docx|path.pdf> CHAPTER=<chapter-id>   (ID= and PDF= work too)"; exit 1)
	python3 $(TOOLS)/scripts/ingest/ingest_docx.py --docx "$(or $(PDF),$(DOCX))" --id "$(or $(ID),$(CHAPTER))" \
		$(if $(BIBDOCX),--bibliography-docx "$(BIBDOCX)")

ingest-bibliography:
	@test -n "$(BIBDOCX)" -a -n "$(CHAPTER)" || (echo "usage: make ingest-bibliography BIBDOCX=<bibliography.docx> CHAPTER=<chapter-id> [APPLY=1] [REPLACE=1]"; exit 1)
	python3 $(TOOLS)/scripts/ingest/bibliography_docx.py --docx "$(BIBDOCX)" --id "$(CHAPTER)" \
		$(if $(APPLY),--apply) $(if $(REPLACE),--replace)

# OWN=<author>: tracked changes by that author are ALREADY in the markdown and are skipped on import (only for a
# Word-Compare copy you sent out under your own name). Off by default for `make import`, so your own tracked
# edits in an exported docx are applied like anyone else's; `import-merge` still defaults to your git user.name.
IMPORT_MERGE_OWN = $(if $(filter undefined,$(origin OWN)),$(shell git config user.name 2>/dev/null),$(OWN))

import:
	@test -n "$(DOCX)" || (echo "usage: make import DOCX=<returned.docx> CHAPTER=<id> [NOCHANGES=1] [UNTRACKED=apply|off] [OWN=<author>|OWN=] [SENT=auto|off|<file.md>]"; exit 1)
	@test -n "$(CHAPTER)" || (echo "usage: make import DOCX=<returned.docx> CHAPTER=<id> [NOCHANGES=1] [UNTRACKED=apply|off] [OWN=<author>|OWN=] [SENT=auto|off|<file.md>]"; exit 1)
	python3 $(TOOLS)/scripts/roundtrip/extract_comments.py \
		--docx "$(DOCX)" \
		--md $(CHAPTERS_DIR)/$(CHAPTER).md \
		--out $(CHAPTERS_DIR)/$(CHAPTER)_reviewed.md \
		$(if $(NOCHANGES),--no-apply-changes) \
		$(if $(OWN),--own-revisions "$(OWN)") $(if $(SENT),--sent "$(SENT)") \
		--untracked=$(if $(filter apply,$(call lc,$(UNTRACKED))),apply,$(if $(filter 0 off no,$(call lc,$(UNTRACKED))),off,report))
	@echo "review the diff, then rename $(CHAPTERS_DIR)/$(CHAPTER)_reviewed.md over $(CHAPTERS_DIR)/$(CHAPTER).md when happy"
	@echo "(tracked changes were applied to the text in place; any it couldn't apply safely are"
	@echo " left as <!-- CHANGE --> notes. Tag action items you leave yourself with 'TODO:' -- 'make todos')"

review-export-internal:
	python3 $(TOOLS)/scripts/export/review_export.py --internal $(if $(PDF),--with-pdf) $(if $(OUT),--out "$(OUT)") $(if $(INCLUDESTUBS),--include-stubs) $(if $(NOWORDCOUNT),--no-wordcount) $(if $(NOABSTRACT),--no-abstract) $(if $(NOSNAPSHOT),--no-snapshot)

review-export:
	python3 $(TOOLS)/scripts/export/review_export.py $(if $(COMMENTMODE),--commentmode $(COMMENTMODE)) $(if $(OUT),--out "$(OUT)") $(if $(INCLUDESTUBS),--include-stubs) $(if $(NOPDF),--no-pdf) $(if $(NODOCX),--no-docx) $(if $(NOWORDCOUNT),--no-wordcount) $(if $(NOABSTRACT),--no-abstract) $(if $(NOCONTENTS),--no-contents) $(if $(NOSTUBPAGES),--no-stub-pages) $(if $(NOSNAPSHOT),--no-snapshot)

import-merge:
	@test -n "$(DOCX)" || (echo "usage: make import-merge DOCX=<compare.docx> CHAPTER=<id> [OWN=<author>] [MASTERBIB=<path>] [COMMENTS=1] [NOLINK=1]"; exit 1)
	@test -n "$(CHAPTER)" || (echo "usage: make import-merge DOCX=<compare.docx> CHAPTER=<id> [OWN=<author>] [MASTERBIB=<path>] [COMMENTS=1] [NOLINK=1]"; exit 1)
	python3 $(TOOLS)/scripts/roundtrip/import_merge.py \
		--docx "$(DOCX)" \
		--md $(CHAPTERS_DIR)/$(CHAPTER).md \
		$(if $(IMPORT_MERGE_OWN),--own-revisions "$(IMPORT_MERGE_OWN)") \
		$(if $(MASTERBIB),--master-bib "$(MASTERBIB)") \
		$(if $(COMMENTS),--comments) $(if $(NOLINK),--no-link)
	@echo "review $(CHAPTERS_DIR)/$(CHAPTER)_reviewed.md (search for <<<<<<<), then rename it over $(CHAPTERS_DIR)/$(CHAPTER).md"

import-full:
	@test -n "$(DOCX)" || (echo "usage: make import-full DOCX=<returned.docx> CHAPTER=<id>"; exit 1)
	@test -n "$(CHAPTER)" || (echo "usage: make import-full DOCX=<returned.docx> CHAPTER=<id>"; exit 1)
	python3 $(TOOLS)/scripts/roundtrip/import_review.py \
		--docx "$(DOCX)" \
		--md $(CHAPTERS_DIR)/$(CHAPTER).md
	@echo "review the diff, then rename $(CHAPTERS_DIR)/$(CHAPTER)_reviewed.md over $(CHAPTERS_DIR)/$(CHAPTER).md when happy"

setup-git:
	git config diff.sentences.textconv "python3 $(TOOLS)/scripts/common/sentence_textconv.py"
	git config diff.sentences.cachetextconv false
	@echo "git diff / git log -p now show chapters/*.md one sentence per line (display only; files and history untouched)."
	@echo "Raw view when you want it: git diff --no-textconv"

shift-footnotes:
	@test -n "$(CHAPTER)" || (echo "usage: make shift-footnotes CHAPTER=<id> [APPLY=1]"; exit 1)
	python3 $(TOOLS)/scripts/ingest/organize_footnotes.py $(CHAPTERS_DIR)/$(CHAPTER).md $(if $(APPLY),--apply)

author-asks:
	@test -n "$(CHAPTER)" || (echo "usage: make author-asks CHAPTER=<id> [ALL=1] [FORMAT=markdown]"; exit 1)
	@mkdir -p $(BUILD)
	@python3 $(TOOLS)/scripts/checks/author_asks.py $(CHAPTER) $(if $(ALL),--all) $(if $(FORMAT),--format $(FORMAT)) -o $(BUILD)/asks-$(CHAPTER).txt
	@echo "-> $(BUILD)/asks-$(CHAPTER).txt"

todos:
	@mkdir -p $(BUILD)
	@python3 $(TOOLS)/scripts/checks/extract_todos.py $(CHAPTER) > $(BUILD)/todos.md
	@cat $(BUILD)/todos.md
	@echo "-> $(BUILD)/todos.md"

baseline:
	@test -n "$(CHAPTER)" || (echo "usage: make baseline CHAPTER=<id> [REF=<git-ref>]"; exit 1)
	python3 $(TOOLS)/scripts/roundtrip/set_baseline.py --id "$(CHAPTER)" $(if $(REF),--ref "$(REF)")

changes:
	@test -n "$(CHAPTER)" || (echo "usage: make changes CHAPTER=<id> [SINCE=baseline|sent|<git-ref>]"; exit 1)
	python3 $(TOOLS)/scripts/roundtrip/changes_since.py --id "$(CHAPTER)" --since "$(or $(SINCE),baseline)" --format html
	@open "$(BUILD)/changes/$(CHAPTER).html" 2>/dev/null || true

bibliography:
	@test -n "$(CHAPTER)" || (echo "usage: make bibliography CHAPTER=<id> MASTERBIB=<path> [APPLY=1]"; exit 1)
	@test -n "$(MASTERBIB)" || (echo "usage: make bibliography CHAPTER=<id> MASTERBIB=<path> [APPLY=1]"; exit 1)
	python3 $(TOOLS)/scripts/bibliography/build_chapter_bibliography.py \
		--md $(CHAPTERS_DIR)/$(CHAPTER).md \
		--master-bib "$(MASTERBIB)" \
		$(if $(APPLY),--apply)

link-citations:
	@test -n "$(CHAPTER)" || (echo "usage: make link-citations CHAPTER=<id> MASTERBIB=<path> [APPLY=1] [PARSEUNMATCHED=1] [FROMFOOTNOTES=1] [STRIPBIB=1] [DOCX=<author.docx>] [NOBODY=1]"; exit 1)
	@test -n "$(MASTERBIB)" || (echo "usage: make link-citations CHAPTER=<id> MASTERBIB=<path> [APPLY=1] [PARSEUNMATCHED=1] [FROMFOOTNOTES=1] [STRIPBIB=1] [DOCX=<author.docx>] [NOBODY=1]"; exit 1)
	python3 $(TOOLS)/scripts/bibliography/link_citations.py \
		--md $(CHAPTERS_DIR)/$(CHAPTER).md \
		--master-bib "$(MASTERBIB)" \
		$(if $(APPLY),--apply) \
		$(if $(PARSEUNMATCHED),--parse-unmatched) \
		$(if $(NOBODY),--no-body) \
		$(if $(FROMFOOTNOTES),--from-footnotes) \
		$(if $(STRIPBIB),--strip-typed-bibliography) \
		$(if $(DOCX),--docx "$(DOCX)")

# --- checks ---------------------------------------------------------------

lint:
	python3 $(TOOLS)/scripts/checks/lint.py $(CHAPTER)

status:
	@python3 $(TOOLS)/scripts/checks/chapter_status.py $(if $(STATUS),--status "$(STATUS)") $(if $(FLAT),--flat) $(if $(WORDS),--words $(WORDS))

wordcount:
	python3 $(TOOLS)/scripts/checks/wordcount.py $(CHAPTER)

# Footnote texts ([^key]: ...) under the paragraph that marks them (NOTES=para, the default) or all at the end
# (NOTES=end), one per line. Without CHAPTER= in a volume: every chapter. CHECK=1 only reports.
NOTES ?= para
tidy-notes:
	@$(if $(CHAPTER),python3 $(TOOLS)/scripts/common/tidy_notes.py $(CHAPTERS_DIR)/$(CHAPTER).md --where $(NOTES) $(if $(CHECK),--check),for f in $(filter-out %_reviewed.md $(CHAPTERS_DIR)/_%,$(wildcard $(CHAPTERS_DIR)/*.md)); do python3 $(TOOLS)/scripts/common/tidy_notes.py "$$f" --where $(NOTES) $(if $(CHECK),--check); done)

# Spelling / grammar. See README ("Spelling and grammar checks"). Needs Vale
# (brew install vale); LT=1 also needs LanguageTool (brew install languagetool).
# Named SPELLLANG, not LANG, because LANG is the shell's locale variable.
SPELL_ARGS = $(if $(LT),--lt) $(if $(SPELLLANG),--lang $(SPELLLANG)) $(if $(VERBOSE),-v)

spellcheck:
	python3 $(TOOLS)/scripts/checks/check_spelling.py $(CHAPTER) $(strip $(SPELL_ARGS))

spell-vocab:
	python3 $(TOOLS)/scripts/checks/check_spelling.py $(CHAPTER) --vocab-candidates

spell-accept:
	@test -n "$(WORDS)" || (echo 'usage: make spell-accept WORDS="Word1 Word2 ..."'; exit 1)
	python3 $(TOOLS)/scripts/checks/check_spelling.py --accept $(WORDS)

spell-accept-flagged:
	python3 $(TOOLS)/scripts/checks/check_spelling.py $(CHAPTER) --accept-flagged $(if $(YES),--yes) $(if $(EXCEPT),--except $(EXCEPT))

spell-seed:
	python3 $(TOOLS)/scripts/checks/check_spelling.py --seed-from-bib

# --- housekeeping -----------------------------------------------------

reference-docx:
	python3 style/build_reference_docx.py

clean:
	rm -rf $(BUILD)
