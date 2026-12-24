"""A facing translation: paired files aligned on paragraph ids, the contents list, the app's edits, Word out and back."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import engine as E                    # noqa: E402
import facing as FC                   # noqa: E402
import volumes as VOLS                # noqa: E402

FM = FC.FM
SCRIPTS = E.ENGINE / "scripts"


def pandoc3() -> bool:
    try:
        out = subprocess.run(["pandoc", "--version"], capture_output=True, text=True).stdout
    except OSError:
        return False
    m = re.search(r"pandoc\S*\s+(\d+)", out)
    return bool(m) and int(m.group(1)) >= 3


class FakeS:
    ROOT_OVERRIDE = None
    TOKEN = "t"

    @staticmethod
    def tool_env(root):
        return dict(os.environ)

    @staticmethod
    def e(s):
        import html
        return html.escape(str(s), quote=True)

    @staticmethod
    def page(title, body):
        return body.encode()


def form(**kw) -> dict:
    return {k: [v] for k, v in kw.items()}


class Facing(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "dl"
        VOLS.scaffold_facing(self.root, "Diogenes Laertius, Lives", {
            "left": "grc", "right": "en", "left-editor": "A", "right-editor": "B", "part": "01-prologue",
            "text": "Τὸ τῆς φιλοσοφίας ἔργον.\n\nΑἰγύπτιοι μὲν γὰρ.\n\nἀπὸ δὲ τούτου."})
        self.v = {"name": "dl", "path": str(self.root)}
        st = FM.settings(self.root)
        self.lf, self.rf = FM.part_files(self.root, "text/01-prologue", st)
        self.rf.write_text(self.rf.read_text(encoding="utf-8") + "\n::: {#1}\nThe work of philosophy.\n:::\n\n::: {#2}\nThe Egyptians.\n:::\n",
                           encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- the files
    def test_scaffold(self):
        st = FM.settings(self.root)
        self.assertEqual((st["type"], st["left"], st["right"], st["left-editor"]), ("facing", "grc", "en", "A"))
        self.assertEqual(st["short-name"], "Diogenes-Laertius")
        kinds = [(e.kind, e.target) for e in FM.read_contents(self.root)]
        self.assertIn(("facing", "text/01-prologue"), kinds)
        self.assertEqual(kinds[-2:], [("generate", "bibliography"), ("generate", "index-locorum")])
        self.assertTrue((self.root / "library.bib").exists())
        self.assertTrue((self.root / "style" / "facing-preamble.tex").exists())
        self.assertTrue(FM.is_facing(self.root))

    def test_align_and_missing(self):
        s = FM.status(self.root, "text/01-prologue")
        self.assertEqual((s["missing_left"], s["missing_right"]), (0, 1))
        rows = FM.align(FM.read_side(self.lf), FM.read_side(self.rf))
        self.assertEqual([(r.id, r.missing) for r in rows if r.kind == "p"], [("1", None), ("2", None), ("3", "right")])

    def test_contents_round_trip(self):
        es = FM.read_contents(self.root)
        FM.write_contents(self.root, es)
        self.assertEqual([(e.kind, e.target, e.extra) for e in FM.read_contents(self.root)], [(e.kind, e.target, e.extra) for e in es])

    # --- the app's edits
    def test_details_passages_and_source(self):
        r = FC.details_save(FakeS, self.v, form(part="01-prologue", title="Prologue", refs="1.1–5", **{"right-source": "Hicks (Loeb, 1925)",
                            "right-title": "Prologue", "right-who": ""}))
        self.assertTrue(r["ok"], r)
        e = FC.entry_for(self.root, "01-prologue")
        self.assertEqual((e.extra.get("title"), e.extra.get("refs")), ("Prologue", "1.1–5"))
        d = FC.details(FakeS, self.v, {"part": ["01-prologue"]})
        self.assertEqual((d["refs"], d["sides"]["right"]["source"], d["title"]), ("1.1–5", "Hicks (Loeb, 1925)", "1.1–5 Prologue"))
        FC.details_save(FakeS, self.v, form(part="01-prologue", title="", refs=""))
        self.assertNotIn("refs", FC.entry_for(self.root, "01-prologue").extra)

    def test_save_paragraph(self):
        r = FC.save(FakeS, self.v, form(part="01-prologue", side="right", id="2", text="The *Egyptians* say.", sig=FC.sig(self.rf)))
        self.assertTrue(r["ok"], r)
        self.assertEqual(FM.read_side(self.rf).get("2").text, "The *Egyptians* say.")
        self.assertIn("::: {#1}\nThe work of philosophy.\n:::", self.rf.read_text(encoding="utf-8"))

    def test_save_refuses_stale_and_fences(self):
        r = FC.save(FakeS, self.v, form(part="01-prologue", side="right", id="2", text="x", sig="old"))
        self.assertTrue(r.get("stale"))
        r = FC.save(FakeS, self.v, form(part="01-prologue", side="right", id="2", text="a\n:::\nb"))
        self.assertFalse(r["ok"])
        r = FC.save(FakeS, self.v, form(part="../x", side="right", id="2", text="x"))
        self.assertFalse(r["ok"])

    def test_fill_start_and_untranslated(self):
        r = FC.fill(FakeS, self.v, form(part="01-prologue", side="right", id="3", action="start"))
        self.assertTrue(r["ok"], r)
        right = FM.read_side(self.rf)
        self.assertEqual(right.ids[-1], "3")
        self.assertEqual(FM.status(self.root, "text/01-prologue")["missing_right"], 0)
        # undo by hand, then mark it untranslated instead
        self.rf.write_text(FM.remove_block(right, "3"), encoding="utf-8")
        r = FC.fill(FakeS, self.v, form(part="01-prologue", side="right", id="3", action="untranslated"))
        self.assertTrue(r["ok"], r)
        self.assertTrue(FM.read_side(self.lf).get("3").untranslated)
        FC.fill(FakeS, self.v, form(part="01-prologue", side="right", id="3", action="translate"))
        self.assertFalse(FM.read_side(self.lf).get("3").untranslated)

    def test_contents_add_move_remove(self):
        r = FC.contents_save(FakeS, self.v, form(op="add-part", name="Thales", first="1.22", refs="1.22–44"))
        self.assertTrue(r["ok"], r)
        es = FM.read_contents(self.root)
        parts = [e.target for e in es if e.kind == "facing"]
        self.assertEqual(parts, ["text/01-prologue", "text/02-thales"])
        self.assertEqual(FM.read_side(FM.part_files(self.root, "text/02-thales")[0]).ids, ["1.22"])
        self.assertFalse(FC.contents_save(FakeS, self.v, form(op="add-generated", what="bibliography"))["ok"])
        items = [{"kind": e.kind, "target": e.target} for e in es]
        items.reverse()
        FC.contents_save(FakeS, self.v, form(op="order", items=json.dumps(items)))
        self.assertEqual(FM.read_contents(self.root)[0].target, "index-locorum")
        FC.contents_save(FakeS, self.v, form(op="remove", kind="facing", target="text/02-thales"))
        self.assertNotIn("text/02-thales", [e.target for e in FM.read_contents(self.root)])
        self.assertTrue(FM.part_files(self.root, "text/02-thales")[0].exists())      # the files stay
        # taken out with "Move to Trash": both side files leave the folder (here: to build/trash, not the real Trash)
        import trash as TR
        from unittest import mock
        FM.write_contents(self.root, FM.read_contents(self.root) + [FM.Entry("facing", "text/02-thales", {})])
        with mock.patch.object(TR.sys, "platform", "test"), mock.patch.object(TR, "_gio", return_value=False):
            r = FC.contents_save(FakeS, self.v, form(op="remove", kind="facing", target="text/02-thales", trash="1"))
        self.assertEqual(r.get("trashed"), 2, r)
        self.assertFalse(any(f.exists() for f in FM.part_files(self.root, "text/02-thales")))
        self.assertEqual(len(list((self.root / "build" / "trash").iterdir())), 2)

    def test_generated_pages(self):
        com = self.root / "chapters" / "commentary.md"
        com.write_text('---\ntitle: "Notes on the text"\n---\n\nSee [1](#1) and [9](#9).\n', encoding="utf-8")
        FM.write_contents(self.root, FM.read_contents(self.root) + [FM.Entry("chapter", "chapters/commentary.md", {})])
        body = FC.generated_page(FakeS, self.v, {"what": ["index-locorum"]}).decode()
        self.assertIn("Notes on the text</a>, line 5", body)
        self.assertIn("?at=1", body)
        self.assertIn("class=bad", body)                       # 9 is not a section
        body = FC.generated_page(FakeS, self.v, {"what": ["bibliography"]}).decode()
        self.assertIn("Nothing is cited yet", body)

    def test_layout_keys(self):
        FC.layout_save(FakeS, self.v, form(**{"facing-pages": "columns", "facing-ids": "hidden", "facing-linenumbers": "bogus"}))
        st = FM.settings(self.root)
        self.assertEqual((st["pages"], st["ids"]), ("columns", "hidden"))
        self.assertIn("Lcolwidth", self.tex() if pandoc3() else "Lcolwidth")     # measured after the margins are set
        self.assertNotEqual(st["linenumbers"], "bogus")

    def test_links_checked(self):
        c = self.root / "chapters" / "commentary.md"
        c.write_text(c.read_text(encoding="utf-8") + "\nSee [2](#2) and [9](#9.9).\n", encoding="utf-8")
        bad = [x["id"] for x in FM.check_links(self.root) if not x["ok"]]
        self.assertEqual(bad, ["9.9"])

    # --- builds (pandoc 3)
    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_tex(self):
        r = subprocess.run([sys.executable, str(SCRIPTS / "facing" / "facing_pdf.py"), "--root", str(self.root), "--tex-only"],
                           cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        tex = (self.root / "build" / "facing" / "book.tex").read_text(encoding="utf-8")
        self.assertIn("\\begin{pages}", tex)
        self.assertIn("\\edlabel{fp:2}", tex)
        self.assertIn("\\Pages", tex)

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_headings_in_sections_build(self):
        """## to #### inside a section: bold lines in the PDF (no \\subsection inside \\pstart); a comment on a
        Greek heading's words reaches the Word table."""
        t = self.lf.read_text(encoding="utf-8")
        i = t.index("\n", t.index("::: {#1"))
        t = (t[:i + 1] + "## Περὶ πίστεως ἁπάσης\n\n#### Ἔτι\n\n" + t[i + 1:])
        j = t.index(":::", i + 1)
        t = t[:j] + '\n<!-- REVIEW anchored to: "πίστεως ἁπάσης"\n- **Ed** (2026-12-22T10:00:00Z): Check.\n-->\n' + t[j:]
        self.lf.write_text(t, encoding="utf-8")
        r = subprocess.run([sys.executable, str(SCRIPTS / "facing" / "facing_pdf.py"), "--root", str(self.root), "--tex-only"],
                           cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        tex = (self.root / "build" / "facing" / "book.tex").read_text(encoding="utf-8")
        self.assertIn("{\\facingtitle Περὶ πίστεως ἁπάσης} \\newline {\\itshape Ἔτι}", tex)
        self.assertNotIn("\\subsection", tex.split("\\begin{pages}")[1])
        sys.path.insert(0, str(SCRIPTS / "facing"))
        import facing_docx as FD
        out = self.root / "build" / "docx" / "h.docx"
        FD.build(self.root, "text/01-prologue", out, "none")
        import zipfile
        z = zipfile.ZipFile(out)
        self.assertIn("Check.", z.read("word/comments.xml").decode())

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_word_round_trip(self):
        sys.path.insert(0, str(SCRIPTS / "facing"))
        import facing_docx as FD
        import facing_import as FI
        out = self.root / "build" / "docx" / "p.docx"
        FD.build(self.root, "text/01-prologue", out, "left")
        res = FI.run(self.root, "text/01-prologue", out, False)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["files"], [])
        # the text moves on after the file went out: the Word file now differs in 2 (it has the old English)
        side = FM.read_side(self.rf)
        self.rf.write_text(FM.set_block(side, "2", "The Egyptians, newly."), encoding="utf-8")
        res = FI.run(self.root, "text/01-prologue", out, False)
        self.assertEqual(res["sides"]["right"]["changed"], ["2"])
        self.assertEqual(res["sides"]["left"]["changed"], [])
        self.assertTrue((self.root / "text" / "01-prologue.en_reviewed.md").exists())
        self.assertIn("The Egyptians, newly.", self.rf.read_text(encoding="utf-8"))   # a dry run overwrites nothing

    # --- another edition's page and line numbers: [W 24]{.ed}, [W 24.5]{.ed}
    MARKED = "[W 17]{.ed} Τὸ τῆς [W 17.5]{.ed} φιλοσοφίας ἔργον."

    def mark(self):
        self.lf.write_text(FM.set_block(FM.read_side(self.lf), "1", self.MARKED), encoding="utf-8")

    def tex(self, *args, name="book.tex"):
        r = subprocess.run([sys.executable, str(SCRIPTS / "facing" / "facing_pdf.py"), "--root", str(self.root), "--tex-only", *args],
                           cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return (self.root / "build" / "facing" / name).read_text(encoding="utf-8")

    def test_edition_mark_parts(self):
        self.assertEqual(FM.ed_parts("W 24.5"), ("W", "24", "5"))
        self.assertEqual(FM.ed_parts("24"), ("", "24", ""))
        self.assertEqual(FM.ed_parts("PG 688A"), ("PG", "688A", ""))
        self.assertEqual(FM.ed_replace("a [W 24.5]{.ed} b", lambda p: "", lambda n: ""), "a b")
        self.assertEqual(FM.ed_replace("a [W 24.5]{.ed} b", str, lambda n: f"[{n}]", True), "a [5] b")

    def test_edition_marks_are_not_words_of_the_text(self):
        import commentary as CM
        import xrefs as XR
        self.assertEqual(CM.plain(self.MARKED), "Τὸ τῆς φιλοσοφίας ἔργον.")
        self.assertEqual(XR.plain(self.MARKED), "Τὸ τῆς φιλοσοφίας ἔργον.")

    def test_row_range(self):
        rows = FM.pair(self.root, "text/01-prologue")[2]
        self.assertEqual([r.id for r in FM.row_range(rows, "2", "3")], ["2", "3"])
        self.assertEqual(len(FM.row_range(rows)), len(rows))
        self.assertRaises(ValueError, FM.row_range, rows, "3", "2")
        self.assertRaises(ValueError, FM.row_range, rows, "9")

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_edition_marks_in_the_page(self):
        self.mark()
        h = FC.render_side(self.root, self.lf)["1"]
        self.assertIn('data-m="W 17"', h)
        self.assertNotIn(">W 17<", h)                    # drawn by the CSS, so not among the words a comment can sit on

    def test_words_of_a_drawn_section(self):
        h = ('<p>On <em>faith</em>: don’t say neo-Platonic<sup class=fn data-n=\'1\'>1</sup> &amp; go.<span class="ed" data-m="W 17"></span></p>'
             "<ol class=fnl><li value='1'><p>See Harlow 1953.</p></li></ol>")
        self.assertEqual(FC.count_html(h), (7, 3))
        self.assertEqual(FC.count_html('<p>οὔτε <τὸ> δίκαιον</p>\n<!-- REVIEW anchored to: "<τὸ> δίκαιον"\n- why -->'), (3, 0))
        self.assertEqual(FC.count_html("<p>κατα\u0300 λο\u0301γον</p>"), (2, 0))      # accents typed as characters of their own

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_word_counts_of_a_part(self):
        a = FC.word_counts(self.root, "text/01-prologue")
        t = self.rf.read_text(encoding="utf-8")
        self.rf.write_text(t.replace("The Egyptians.", "The Egyptians said so.[^1]\n\n<!-- REVIEW anchored to: \"so\"\n- **A** (2026-01-01T00:00:00Z): why\n-->\n\n[^1]: A note."), encoding="utf-8")
        b = FC.word_counts(self.root, "text/01-prologue")
        self.assertEqual(b["left"], a["left"])
        self.assertEqual(b["right"], [a["right"][0] + 2, a["right"][1] + 2])           # the comment's words are not counted

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_edition_marks_and_line_numbers_in_the_pdf(self):
        self.mark()
        tex = self.tex()
        self.assertIn("W 17", tex)
        self.assertNotIn("W 17.5", tex)                 # the line prints as its number alone
        self.assertNotIn("{.ed}", tex)
        for key, val in (("facing-edition", "hidden"), ("facing-edition", "inline"), ("facing-linecount", "section"), ("facing-linecount", "through")):
            FC.layout_save(FakeS, self.v, form(**{key: val}))
            t2 = self.tex()
            self.assertEqual("W 17" in t2, val != "hidden", val)

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_space_between_sections(self):
        n = len(FM.pair(self.root, "text/01-prologue")[2]) - 1                    # before every section but the first
        sp = "\\pstart[][\\vspace{0.5\\baselineskip}]"
        self.assertEqual(self.tex().count(sp), 2 * n)                             # the same on both sides
        self.assertIn("\\facingtitles{1}\\Pages", self.tex())                     # no title alone at the foot of a page
        t = self.rf.read_text(encoding="utf-8")
        self.rf.write_text(t.replace("The Egyptians.", "The Egyptians.[^1]\n\n[^1]: A note."), encoding="utf-8")
        self.assertIn("\\facingtitles{0}\\Pages", self.tex())
        self.rf.write_text(t, encoding="utf-8")
        FC.layout_save(FakeS, self.v, form(**{"facing-pages": "columns"}))
        self.assertEqual(self.tex().count("\\pstart[][\\facingkeepcolumns\\vspace{0.5\\baselineskip}]"), n)     # two columns share one
        FC.layout_save(FakeS, self.v, form(**{"facing-sectionspace": "none"}))
        self.assertNotIn("\\vspace{0.5\\baselineskip}", self.tex())

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_look_of_the_pages(self):
        t = self.tex()
        self.assertIn("\\newcommand{\\facingtitle}{\\bfseries}", t)
        self.assertIn("\\setcounter{firstlinenum}{5}", t)
        self.assertNotIn("\\rightskip=0pt plus", t)
        for k, x in {"facing-sectionspace": "0,75", "facing-titles": "italic", "facing-edges": "ragged", "facing-headers": "split", "facing-lineevery": "10"}.items():
            self.assertTrue(FC.layout_save(FakeS, self.v, form(**{k: x}))["ok"], k)
        t = self.tex()
        self.assertIn("\\vspace{0.75\\baselineskip}", t)
        self.assertIn("\\newcommand{\\facingtitle}{\\itshape}", t)
        self.assertEqual(t.count("\\rightskip=0pt plus"), 2 * t.count("\\begin{Leftside}"))
        self.assertIn("\\setcounter{linenumincrementR}{10}", t)
        self.assertIn("\\itshape\\leftmark\\hfil", t)
        FC.layout_save(FakeS, self.v, form(**{"facing-sectionspace": "4 mm"}))
        self.assertIn("\\vspace{4mm}", self.tex())
        for bad in ("9 lines", "99", "50mm", "1\\input{x}", "-1"):
            self.assertFalse(FC.layout_save(FakeS, self.v, form(**{"facing-sectionspace": bad}))["ok"], bad)
        self.assertIn("\\vspace{4mm}", self.tex())

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_original_in_a_font_without_latin(self):
        t = self.lf.read_text(encoding="utf-8")
        self.lf.write_text(t.replace("μὲν γὰρ.", "μὲν\u00b7 γὰρ."), encoding="utf-8")
        self.assertIn("μὲν\\facinganoteleia{} γὰρ", self.tex())
        self.lf.write_text(t, encoding="utf-8")

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_pdf_of_a_range(self):
        tex = self.tex("--part", "text/01-prologue", "--from", "2", "--to", "2", name="part.tex")
        self.assertIn("fp:2}", tex)
        self.assertNotIn("\\edlabel{fp:1}", tex)
        self.assertNotIn("\\edlabel{fp:3}", tex)

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_word_table_round_trip_keeps_edition_marks(self):
        sys.path.insert(0, str(SCRIPTS / "facing"))
        import facing_docx as FD
        import facing_import as FI
        self.mark()
        out = self.root / "build" / "docx" / "e.docx"
        FD.build(self.root, "text/01-prologue", out, "none")
        res = FI.run(self.root, "text/01-prologue", out, False)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["files"], [], res)

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_a_rule_in_the_word_table_comes_back(self):
        sys.path.insert(0, str(SCRIPTS / "facing"))
        import facing_docx as FD
        import facing_import as FI
        import zipfile
        side = FM.read_side(self.rf)
        self.rf.write_text(FM.set_block(side, "2", "The Egyptians.\n\n---\n\nAnd the others."), encoding="utf-8")
        out = self.root / "build" / "docx" / "r.docx"
        FD.build(self.root, "text/01-prologue", out, "none")
        x = zipfile.ZipFile(out).read("word/document.xml").decode()
        self.assertNotIn("v:rect", x)
        self.assertIn("<w:pBdr>", x)
        res = FI.run(self.root, "text/01-prologue", out, False)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["files"], [], res)

    @unittest.skipUnless(pandoc3(), "needs pandoc 3")
    def test_word_manuscript_arrangements(self):
        import zipfile
        self.mark()
        for how in ("left", "right", "sections", "table"):
            out = self.root / "build" / "docx" / f"{how}.docx"
            r = subprocess.run([sys.executable, str(SCRIPTS / "facing" / "facing_text.py"), "--root", str(self.root), "--to", "docx",
                                "--arrange", how, "--part", "text/01-prologue", "--out", str(out)], cwd=self.root, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, how + r.stderr)
            x = zipfile.ZipFile(out).read("word/document.xml").decode()
            i, j = x.index("φιλοσοφίας"), x.index("The Egyptians")
            self.assertEqual(i < j, how != "right", how)
            self.assertEqual("<w:tbl>" in x, how == "table", how)
            self.assertIn("W 17", x)

    def test_layout_screen(self):
        import facinglayout as FL
        from unittest import mock
        with mock.patch.object(FL.X, "_styles", return_value={"current": "style/a.csl", "styles": []}):
            body = FL.page(FakeS, self.v).decode()
        self.assertIn("@book", body)
        for what in ("page and type as text", "Inner", "Outer", "Side by side", "Other edition", "id=g-sections", "id=g-numbers"):
            self.assertIn(what, body)
        cmd, out = FL.command(self.root, "docx", "01-prologue", "2", "3", "{}", "")
        self.assertIn("left", cmd)                       # the original first is the default
        self.assertTrue(out.endswith("2-3-manuscript.docx"), out)
        self.assertRaises(FL.Bad, FL.command, self.root, "pdf", "01-prologue", "3", "2", "{}", "")
        self.assertRaises(FL.Bad, FL.command, self.root, "pdf", "nowhere", "", "", "{}", "")


class SetUpFolderAsFacing(unittest.TestCase):
    """"Set up this folder" can make a facing translation from the files already there."""

    def test_original_translation_and_chapters(self):
        import setupfolder as SF
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "orig.md").write_text("# Prooemium\n\nΠρῶτον μέν.\n\nΔεύτερον δέ.[^1]\n\n[^1]: Westerhof.\n", encoding="utf-8")
        (d / "trans.md").write_text("First of all.\n\nSecond.\n", encoding="utf-8")
        (d / "Introduction.md").write_text("Intro.\n", encoding="utf-8")
        (d / "Commentary.md").write_text("Notes.\n", encoding="utf-8")
        (d / "lib.bib").write_text("", encoding="utf-8")
        j = SF.run(d, {"kind": "facing", "title": "T", "facing": {"left": "grc", "right": "en"},
                       "roles": {"orig.md": "left", "trans.md": "right", "Introduction.md": "chapter", "Commentary.md": "chapter", "lib.bib": "bib"}})
        self.assertTrue(j["ok"], j)
        grc = (d / "text" / "01-orig.grc.md").read_text(encoding="utf-8")
        self.assertIn('title: "Prooemium"', grc)
        self.assertIn("::: {#2}\nΔεύτερον δέ.[^1]\n:::", grc)
        self.assertTrue(grc.rstrip().endswith("[^1]: Westerhof."))
        self.assertIn("::: {#1}\nFirst of all.\n:::", (d / "text" / "01-orig.en.md").read_text(encoding="utf-8"))
        c = (d / "contents.yaml").read_text(encoding="utf-8")
        self.assertLess(c.index("introduction.md"), c.index("facing: text/01-orig"))
        self.assertLess(c.index("facing: text/01-orig"), c.index("commentary.md"))
        self.assertTrue((d / "library.bib").exists() and (d / "orig.md").exists())
        self.assertFalse(SF.run(d, {"kind": "facing", "roles": {"orig.md": "left", "trans.md": "left"}})["ok"])


class SectionsAndTitles(unittest.TestCase):
    """Section numbers in a text become ids, the bold words after them titles; bring in, align, renumber."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "ps"
        en = ("**1\\. On Faith**\n\nFaith is assent.\n\nA second paragraph.\n\n"
              "**2\\. On *enypostaton***\n\nThe enhypostatic.\n\n**3\\. On God**\n\nGod is one.")
        VOLS.scaffold_facing(self.root, "Psellos", {"left": "grc", "right": "en", "part": "01-dod", "text-right": en})
        self.v = {"name": "ps", "path": str(self.root)}
        st = FM.settings(self.root)
        self.lf, self.rf = FM.part_files(self.root, "text/01-dod", st)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def P(self, **kw):
        kw.setdefault("part", "01-dod")
        return form(**kw)

    def test_title_split_join(self):
        self.assertEqual(FM.split_title("**On *x***\n\nBody."), ("On *x*", "Body."))
        self.assertEqual(FM.split_title("**Bold** start of a sentence."), ("", "**Bold** start of a sentence."))
        self.assertEqual(FM.join_title("T", "B"), "**T**\n\nB")
        self.assertEqual(FM.join_title("", "B"), "B")

    def test_sections_from_markdown(self):
        s = FM.sections_from_markdown("**1\\. On Faith**\n\nA.\n\nB.\n\n**2\\. On *enypostaton***\n\nC.")
        self.assertEqual([(x["id"], x["title"]) for x in s], [("1", "On Faith"), ("2", "On *enypostaton*")])
        self.assertEqual(s[0]["body"], "A.\n\nB.")
        s = FM.sections_from_markdown("**1\\. On *enypostaton*** *Enypostaton* is.\n\n**2\\. On God** God is one.\n\n**App. I: A reply**")
        self.assertEqual([(x["id"], x["title"], x["body"]) for x in s],
                         [("1", "On *enypostaton*", "*Enypostaton* is."), ("2", "On God", "God is one."), ("App.-I", "A reply", "")])
        self.assertEqual(FM.sections_from_markdown("Just prose.\n\nMore prose."), [])
        s = FM.sections_from_markdown("1. Alpha text.\n\n2. Beta text.")
        self.assertEqual([(x["id"], x["body"]) for x in s], [("1", "Alpha text."), ("2", "Beta text.")])

    def test_sections_from_table(self):
        md = "| § | Greek | English |\n|---|---|---|\n| 1 | Περὶ πίστεως | On Faith |\n| 2 | Περὶ θεοῦ | On God |\n"
        rows, col = FM.sections_from_table(md, ["Greek", "grc"])
        self.assertEqual(col, "Greek")
        self.assertEqual([(x["id"], x["text"]) for x in rows], [("1", "Περὶ πίστεως"), ("2", "Περὶ θεοῦ")])

    def test_new_project_numbers_and_titles(self):
        right = FM.read_side(self.rf)
        self.assertEqual([b.id for b in right.blocks], ["1", "2", "3"])
        self.assertEqual(FM.split_title(right.get("1").text), ("On Faith", "Faith is assent.\n\nA second paragraph."))
        self.assertEqual([b.id for b in FM.read_side(self.lf).blocks], ["1", "2", "3"])     # the empty original follows

    def test_bring_greek_titles_and_text(self):
        inc = FC.incoming(self.root)
        inc.mkdir(parents=True, exist_ok=True)
        (inc / "h.md").write_text("| § | Greek | English |\n|---|---|---|\n| 1 | Περὶ πίστεως | On Faith |\n| 2 | Περὶ ἐνυποστάτου | x |\n", encoding="utf-8")
        dry = FC.bring(FakeS, self.v, self.P(side="left", f="h.md", mode="fill"))
        self.assertTrue(dry["ok"], dry)
        self.assertEqual((dry["as"], dry["titled"]), ("titles", 2))
        self.assertNotIn("Περὶ", self.lf.read_text(encoding="utf-8"))                     # a dry run writes nothing
        FC.bring(FakeS, self.v, self.P(side="left", f="h.md", mode="fill", apply="1"))
        self.assertEqual(FM.split_title(FM.read_side(self.lf).get("1").text)[0], "Περὶ πίστεως")
        (inc / "g.md").write_text("**1\\. Περὶ πίστεως**\n\nΠίστις ἐστί.\n\n3\\. Θεὸς εἷς.\n\n4\\. Νέον.", encoding="utf-8")
        r = FC.bring(FakeS, self.v, self.P(side="left", f="g.md", mode="fill", apply="1"))
        self.assertEqual((r["filled"], r["added"]), (2, 1))
        left = FM.read_side(self.lf)
        self.assertEqual(left.get("1").text, "**Περὶ πίστεως**\n\nΠίστις ἐστί.")
        self.assertEqual(left.get("3").text, "Θεὸς εἷς.")
        self.assertEqual([b.id for b in left.blocks], ["1", "2", "3", "4"])

    def test_save_title_and_paragraphs(self):
        r = FC.save(FakeS, self.v, self.P(side="right", id="3", title="On the One God", paras=json.dumps(["God is one.", "", "And simple."])))
        self.assertTrue(r["ok"], r)
        self.assertEqual(FM.read_side(self.rf).get("3").text, "**On the One God**\n\nGod is one.\n\nAnd simple.")

    def test_align_actions(self):
        A = lambda **kw: FC.align_action(FakeS, self.v, self.P(**kw))          # noqa: E731
        r = A(action="newsec", side="right", id="1", at="1")
        self.assertTrue(r["ok"], r)
        right = FM.read_side(self.rf)
        self.assertEqual(right.get("1").text, "**On Faith**\n\nFaith is assent.")
        self.assertEqual(right.get(r["id"]).text, "A second paragraph.")
        self.assertTrue(A(action="moveprev", side="right", id=r["id"])["ok"])
        self.assertEqual(FM.read_side(self.rf).get("1").text, "**On Faith**\n\nFaith is assent.\n\nA second paragraph.")
        self.assertTrue(A(action="renumber", id="3", to="3a")["ok"])
        self.assertIn("3a", [b.id for b in FM.read_side(self.lf).blocks])
        self.assertIn("3a", [b.id for b in FM.read_side(self.rf).blocks])
        self.assertTrue(A(action="insert", id="1")["ok"])
        d = A(action="delete", id="2")
        self.assertTrue(d.get("ask"))
        self.assertTrue(A(action="delete", id="2", force="1")["ok"])
        self.assertNotIn("2", [b.id for b in FM.read_side(self.rf).blocks])

    def test_resection(self):
        self.rf.write_text("---\ntitle: X\n---\n\n::: {#1}\n**1\\. A**\n\nText a.\n:::\n\n::: {#2}\nMore a.\n:::\n\n::: {#3}\n2\\. Text b.\n:::\n", encoding="utf-8")
        r = FC.resection(FakeS, self.v, self.P(side="right"))
        self.assertTrue(r["ok"], r)
        right = FM.read_side(self.rf)
        self.assertEqual([b.id for b in right.blocks], ["1", "2"])
        self.assertEqual(right.get("1").text, "**A**\n\nText a.\n\nMore a.")
        self.assertTrue((self.root / r["backup"]).exists())
        self.assertEqual([b.id for b in FM.read_side(self.lf).blocks], ["1", "2"])

    def test_status_counts_filled(self):
        s = FM.status(self.root, "text/01-dod")
        self.assertEqual((s["paras"], s["filled_left"], s["filled_right"]), (3, 0, 3))

    def test_headings_alone_are_not_filled(self):
        mk = lambda t: FM.Block(id="1", kind="p", text=t)  # noqa: E731
        self.assertFalse(FM.filled(mk("## 66. On virtues")))
        self.assertFalse(FM.filled(mk("## 66. On virtues\n\n### A part")))
        self.assertTrue(FM.filled(mk("## 66. On virtues\nThree orders of virtue.")))
        self.assertFalse(FM.filled(mk("**On virtues**")))

    def test_page_edits_headings_and_colors_markdown(self):
        src = (Path(__file__).resolve().parent.parent / "facing.py").read_text(encoding="utf-8")
        for k in ("const HEADRE=", "function blocks(md)", "Heading 3", "dataset.tight", "/static/mdedit.js", "MDEd.mount(ta", "NEXTAT", "sect. '+x.id",
                  "replace(/[\\s\\u00a0]/g,' ')"):
            self.assertIn(k, src)

    @unittest.skipUnless(pandoc3(), "pandoc 3 needed")
    def test_render_cache(self):
        h1 = FC.render_side(self.root, self.rf, dict(os.environ))
        self.assertIn("On Faith", h1["1"])
        self.assertTrue((self.root / "build" / "facing" / "html-cache.json").exists())
        h2 = FC.render_side(self.root, self.rf, dict(os.environ))
        self.assertEqual(h1, h2)

    def test_page_and_overview(self):
        code, body = FC.page(FakeS, self.v, "01-dod", {})
        self.assertEqual(code, 200)
        self.assertIn(b"id=prog", body)
        self.assertIn("01-dod", FC.overview_html(FakeS, self.v))


class EditorChunks(unittest.TestCase):
    def test_comment_threads_stay_whole(self):
        t = ("**Title**\n\nOne.\n\n<!-- REVIEW anchored to: \"One\" (2)\n- **A** (2026-12-01): first\n\n  - **B** (2026-12-02): reply\n-->\n\n"
             "> quoted\n\n[^n1]: a note")
        ch = FC.chunks(t)
        self.assertEqual([c["kind"] for c in ch], ["text", "text", "comment", "text", "text"])
        c = ch[2]["c"]
        self.assertEqual((c["anchor"], c["occ"], c["who"], len(c["thread"])), ("One", 2, "A", 2))
        self.assertEqual("\n\n".join(c["md"] for c in ch), t)


class FacingComments(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "c"
        VOLS.scaffold_facing(self.root, "C", {"left": "grc", "right": "en", "part": "01-p",
                                              "people": [{"name": "Ann", "side": "right"}, {"name": "Bo", "side": "both"}],
                                              "text": "Α.\n\nΒ.", "text-right": "One word, one word.\n\nTwo."})
        self.v = {"name": "c", "path": str(self.root)}
        self.lf, self.rf = FM.part_files(self.root, "text/01-p", FM.settings(self.root))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_who_from_front_matter(self):
        d = FC.details(FakeS, self.v, form(part="01-p"))
        self.assertEqual((d["sides"]["left"]["who"], d["sides"]["right"]["who"]), ("", "Ann"))
        FC.details_save(FakeS, self.v, form(part="01-p", title="Prologue", **{"left-who": "Cy", "left-title": "Προοίμιον"}))
        meta = FM.read_side(self.lf).meta
        self.assertEqual((meta["editor"], meta["title"]), ("Cy", "Προοίμιον"))
        self.assertEqual(FC.side_who(FM.read_side(self.rf).meta, "right"), "Ann")
        FC.details_save(FakeS, self.v, form(part="01-p", **{"right-who": ""}))
        self.assertNotIn("translator", FM.read_side(self.rf).meta)

    def test_thread_round_trip(self):
        before = self.rf.read_text(encoding="utf-8")
        C = lambda **kw: FC.comment(FakeS, self.v, form(part="01-p", side="right", **kw))     # noqa: E731
        self.assertTrue(C(action="new", id="1", phrase="one word", occ="2", text="Why twice?")["ok"])
        txt = self.rf.read_text(encoding="utf-8")
        self.assertIn('REVIEW anchored to: "one word" (2)', txt)
        import reader as RD
        sig = lambda: RD.md5(next(RD.REVIEW_RE.finditer(self.rf.read_text(encoding="utf-8"))).group(0))   # noqa: E731
        self.assertTrue(C(action="reply", idx="0", sig=sig(), text="On purpose")["ok"])
        self.assertTrue(C(action="edit", idx="0", sig=sig(), entry="1", text="Deliberately")["ok"])
        self.assertTrue(C(action="resolve", idx="0", sig=sig())["ok"])
        cm = FC.comments_in(self.rf.read_text(encoding="utf-8"))[0]
        self.assertEqual(([t["text"] for t in cm["thread"]], cm["resolved"], cm["occ"]), (["Why twice?", "Deliberately"], True, 2))
        self.assertFalse(C(action="delete", idx="0", sig="old")["ok"])
        self.assertTrue(C(action="delete", idx="0", sig=sig())["ok"])
        self.assertEqual(self.rf.read_text(encoding="utf-8"), before)

    def test_remove_resolved_from_one_side_or_both(self):
        import undo as UN
        orig = {f: f.read_text(encoding="utf-8") for f in (self.lf, self.rf)}
        th = '\n\n<!-- REVIEW at top\n- **A** (2026-01-01) [RESOLVED]: done\n-->\n:::\n'
        for f in orig:
            f.write_text(orig[f].replace("\n:::\n", th, 1), encoding="utf-8")
        full = {f: f.read_text(encoding="utf-8") for f in orig}
        C = lambda **kw: FC.comment(FakeS, self.v, form(part="01-p", action="purge", **kw))     # noqa: E731
        c = C(dry="1")
        self.assertEqual((c["left"]["n"], c["right"]["n"]), (1, 1))
        sg = {"sig-left": c["left"]["sig"], "sig-right": c["right"]["sig"]}
        self.assertFalse(C(side="both", **dict(sg, **{"sig-right": "old"}))["ok"])
        self.assertEqual({f: f.read_text(encoding="utf-8") for f in orig}, full)              # neither side written
        self.assertEqual(C(side="right", **sg)["n"], 1)
        self.assertEqual((self.lf.read_text(encoding="utf-8"), self.rf.read_text(encoding="utf-8")), (full[self.lf], orig[self.rf]))
        self.rf.write_text(full[self.rf], encoding="utf-8")
        r = C(side="both", **sg)
        self.assertEqual({f: f.read_text(encoding="utf-8") for f in orig}, orig)
        for uid in r["undo"].split(","):
            self.assertTrue(UN.undo(self.root, uid)[0])
        self.assertEqual({f: f.read_text(encoding="utf-8") for f in orig}, full)


class ChangesDiff(unittest.TestCase):
    def test_words_marked_tags_kept(self):
        h, n = FC.html_diff("<p>the human race itself began</p>", "<p>the <em>whole</em> human race began</p>")
        self.assertEqual(n, 2)
        self.assertIn("<em><ins>whole</ins></em>", h)
        self.assertIn("<del>itself </del>", h)
        self.assertEqual(re.sub(r"<del>.*?</del>|</?ins>", "", h), "<p>the <em>whole</em> human race began</p>")

    def test_wrapping_and_note_numbers_are_not_changes(self):
        a = "<p>one two\nthree<sup class=fn data-n='4'>4</sup></p><ol class=fnl><li value='4'>x</li></ol><!-- REVIEW c -->"
        b = "<p>one two three<sup class=fn data-n='1'>1</sup></p><ol class=fnl><li value='1'>x</li></ol>"
        self.assertEqual(FC._norm(a), FC._norm(b))
        self.assertEqual(FC.html_diff(FC._norm(a), FC._norm(b))[1], 0)


class MovingWithComments(unittest.TestCase):
    """A comment thread and a note written inside a section travel with their paragraph, and a stray thread can be
    sent back to the section with its words."""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "m"
        VOLS.scaffold_facing(self.root, "M", {"left": "grc", "right": "en", "part": "01-p", "text": "Α.\n\nΒ."})
        self.v = {"name": "m", "path": str(self.root)}
        self.lf, self.rf = FM.part_files(self.root, "text/01-p", FM.settings(self.root))
        self.rf.write_text("---\ntitle: P\n---\n\n::: {#1}\nAlpha words.\n\n<!-- REVIEW anchored to: \"Alpha\"\n- **A** (2026-01-01T00:00:00Z): why\n-->\n\n"
                           "Beta words[^b]: here.\n\n[^b]: The note.\n:::\n\n::: {#2}\nGamma.\n:::\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_last_paragraph_takes_its_note_not_the_comment(self):
        r = FC.align_action(FakeS, self.v, form(part="01-p", action="movenext", side="right", id="1"))
        self.assertTrue(r["ok"], r)
        side = FM.read_side(self.rf)
        self.assertEqual(side.get("1").text.strip(), 'Alpha words.\n\n<!-- REVIEW anchored to: "Alpha"\n- **A** (2026-01-01T00:00:00Z): why\n-->')
        self.assertEqual(side.get("2").text.strip(), "Beta words[^b]: here.\n\nGamma.\n\n[^b]: The note.")

    def test_move_a_stray_comment_home(self):
        import reader as RD
        FC.align_action(FakeS, self.v, form(part="01-p", action="moveprev", side="right", id="2"))
        FC.align_action(FakeS, self.v, form(part="01-p", action="movenext", side="right", id="1"))   # Gamma back
        txt = self.rf.read_text(encoding="utf-8").replace("Alpha words.\n\n<!--", "Alpha words.\n\n:::\n\n::: {#1b}\nDelta.\n\n<!--")
        self.rf.write_text(txt, encoding="utf-8")                          # the thread now sits in 1b, away from Alpha
        b = next(RD.REVIEW_RE.finditer(txt)).group(0)
        r = FC.comment(FakeS, self.v, form(part="01-p", side="right", action="move", idx="0", sig=RD.md5(b), to="1"))
        self.assertTrue(r["ok"], r)
        side = FM.read_side(self.rf)
        self.assertEqual(side.get("1").text.strip(), "Alpha words.\n\n" + b)
        self.assertEqual(side.get("1b").text.strip().split("\n\n")[0], "Delta.")
        self.assertNotIn("REVIEW", side.get("1b").text)


if __name__ == "__main__":
    unittest.main()
