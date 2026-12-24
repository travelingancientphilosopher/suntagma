"""Page and type (project.yaml `page:`): paper, font, sizes and spacing for the PDF and the Word file, shared or each
(engine/scripts/export/page_setup.py), and the Layout screen's settings (layout.page_save)."""
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import layout as LY
import templates as TP

PS = TP.page_setup()
APP = Path(__file__).resolve().parents[1]
BLOCK = """name: x
page:   # both
  paper: letter
  font: "Times New Roman"
  size: 12pt   # the text

  footnote-size: 10
  pdf:
    font: Libertinus Serif
    size: 11pt
  word:
    line-spacing: double
    margins: 2.5cm 3cm
# the citation style
csl: style/a.csl
"""


class FakeS:
    TOKEN = "t"


class Settings(unittest.TestCase):
    def test_parse_and_merge(self):
        c = PS.parse_block(BLOCK)
        self.assertEqual(PS.for_output(c, "pdf"), {"paper": "letter", "font": "Libertinus Serif", "size": "11pt", "footnote-size": "10"})
        self.assertEqual(PS.for_output(c, "word")["line-spacing"], "double")
        self.assertEqual(PS.for_output(c, "word")["font"], "Times New Roman")
        self.assertTrue(PS.block_text(BLOCK).rstrip().endswith("margins: 2.5cm 3cm"))
        self.assertEqual(PS.problems(c), [])
        self.assertEqual(len(PS.problems({"paper": "huge", "size": "big", "word": {"line-spacing": "lots"}})), 3)

    def test_typst_lines_as_far_apart_as_latex(self):
        # house.typst: a line is 1em high, so size + leading = the LaTeX baseline (1.2 x size x \\setstretch)
        for ls, stretch in ((1.0, 1.0), (1.5, 4 / 3), (2.0, 5 / 3), (None, 1.07)):
            self.assertAlmostEqual(1 + PS.typst_leading(12, ls), 1.2 * stretch, places=2)
        y = PS.typst_yaml("to: pdf\nvariables:\n  fontsize: 11pt\n", {"paper": "royal", "size": "12pt", "line-spacing": "1.5"})
        self.assertIn('leading: "0.6em"', y)
        self.assertIn('pagewidth: "156mm"', y)

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc")
    def test_typst_opening(self):
        """The label and the bare spaces chapter-header.lua writes as LaTeX, and authors who stand with their affiliations."""
        style = APP / "engine" / "style-default"
        src = ("---\ntitle: T\nauthor:\n  - name: Ann Other\n    affiliation: EC\n  - name: Bo Peep\n    affiliation: NU\n"
               "abstract: Words.\n---\n\nBody.\n")
        out = subprocess.run(["pandoc", "-f", "markdown", "-t", "typst", "--template", str(style / "typst" / "house.typst"),
                              "-V", "pagewidth=156mm", "-V", "pageheight=234mm",
                              "-L", str(style / "filters" / "chapter-header.lua"), "-L", str(style / "filters" / "typst-house.lua")],
                             input=src, capture_output=True, text=True, check=True).stdout
        self.assertRegex(out, r'#ve-style\("Abstract Title"\)\[\s*Abstract:')
        self.assertEqual(out.count("Ann Other"), 1)
        self.assertIn("width: 156mm, height: 234mm", out)
        self.assertLess(out.index('#ve-style("Abstract")'), out.index("#ve-text()\n"))

    def test_running_head_settings(self):
        c = PS.parse_block("page:\n  running-head: own\n  running-head-text: 'Draft #2: it''s \"new\"'\n  pdf:\n    running-head: none\n")
        self.assertEqual(c["running-head-text"], "Draft #2: it's \"new\"")
        self.assertEqual(PS.parse_block(LY._page_text(c)), c)                       # saved from the Layout screen and read again
        import yaml
        self.assertEqual(yaml.safe_load(LY._page_text(c))["page"]["running-head-text"], c["running-head-text"])
        self.assertEqual(len(PS.problems({"running-head": "both", "running-head-place": "top"})), 2)
        self.assertIn("\\fancyhead[L]{\\fontsize{10}{12}\\selectfont 50\\% A\\&B}", PS.pdf_tex({"running-head": "own", "running-head-text": "50% A&B", "running-head-place": "left"}))
        self.assertIn("{\\fancyhead{}}", PS.pdf_tex({"running-head": "none"}))
        self.assertNotIn("fancyhead", PS.pdf_tex({"size": "12pt"}))                 # a look keeps its own
        d = (APP / "engine" / "style-default" / "defaults" / "docx.yaml").read_text()
        self.assertEqual(PS.running_filter(d, {"size": "12pt"}), d)
        y = yaml.safe_load(PS.running_filter(d, {"running-head": "title"}))
        at = [i for i, f in enumerate(y["filters"]) if f.endswith("running-head.lua")]
        self.assertEqual((len(at), at[1]), (2, len(y["filters"]) - 1))
        self.assertTrue(y["filters"][at[0] + 1].endswith("chapter-header.lua"))

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc")
    def test_running_head_text(self):
        flt = APP / "engine" / "style-default" / "filters"
        src = "---\ntitle: 'Plato and the Rest: A Study'\nauthor:\n  - name: Ann de Vries\n  - name: Bo Peep\n---\n\nBody.\n"

        def head(to, *meta):
            out = subprocess.run(["pandoc", "-s", "-t", to, *[x for m in meta for x in ("-M", m)], "-L", str(flt / "running-head.lua"),
                                  "-L", str(flt / "chapter-header.lua"), "-L", str(flt / "typst-house.lua"), "-L", str(flt / "running-head.lua"),
                                  *(["--template", str(flt.parent / "typst" / "house.typst")] if to == "typst" else [])],
                                 input=src, capture_output=True, text=True, check=True).stdout
            m = re.search(r"here\(\).*?size: 10pt\)\[(.*?)\]\)" if to == "typst" else r"renewcommand\{\\chaprunhead\}\{(.*?)\}\\this", out, re.S)
            return m and " ".join(m.group(1).split())
        for to in ("typst", "latex"):
            self.assertEqual(head(to), "de Vries and Peep: Plato and the Rest")
            self.assertEqual(head(to, "ve-running-head=title"), "Plato and the Rest")
            self.assertEqual(head(to, "ve-running-head=author"), "de Vries and Peep")
            self.assertEqual(head(to, "ve-running-head=title", "short-title=Plato"), "Plato")
            self.assertEqual(head(to, "ve-running-head=own", "ve-running-head-text=Draft 2"), "Draft 2")
        self.assertIsNone(head("typst", "ve-running-head=none"))

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc")
    def test_opening_with_several_authors(self):
        flt = APP / "engine" / "style-default" / "filters"
        people = [("Mara Ellison", "Eastbrook College"), ("Tomas Ferreira-Lund", "Northfield University"), ("Ida Quill", "Westmere Institute")]

        def tex(front, to="latex"):
            names = ["chapter-header", "centered", "first-paragraph"] + (["typst-house"] if to == "typst" else [])
            return subprocess.run(["pandoc", "-s", "-t", to, *[x for n in names for x in ("-L", str(flt / (n + ".lua")))]],
                                  input=f"---\ntitle: T\n{front}---\n\nBody.\n", capture_output=True, text=True, check=True).stdout
        who = lambda n: "author:\n" + "".join(f"  - name: {a}\n    affiliation: {b}\n" for a, b in people[:n])  # noqa: E731
        for n in (2, 3):                                                             # every line in the same size, the last one closes them
            t = tex(who(n))
            self.assertEqual((t.count("\\begin{affillinemid}"), t.count("\\begin{affilline}")), (n - 1, 1))
            self.assertNotIn("centeredpar", t)
        self.assertRegex(tex(who(2)), r"\\end\{affilline\}\s+\\vspace\{12pt\}\s+\\noindent Body")   # some air above the text
        self.assertNotIn("\\vspace{12pt}", tex(who(2) + "abstract: A.\n"))
        self.assertIn("#ve-text(air: 12pt)", tex(who(2), "typst"))
        self.assertIn("#ve-text()", tex(who(2) + "abstract: A.\n", "typst"))
        one = tex("author: Mara Ellison\n")                                          # a name as it stands, not in a list
        self.assertIn("\\chaprunhead}{Ellison: T}", one)
        self.assertIn("\\selectfont Mara Ellison\\par", one)

    def test_text_after_a_quote_has_the_size_of_the_rest(self):
        ref = APP / "engine" / "style-default" / "reference.docx"
        x = zipfile.ZipFile(io.BytesIO(PS.make_reference(ref.read_bytes(), {"size": "11pt", "line-spacing": "1.15"}))).read("word/styles.xml").decode()
        for s in ("Normal", "AfterQuote", "AfterTable"):
            b = re.search(rf'<w:style [^>]*w:styleId="{s}".*?</w:style>', x, re.S).group(0)
            self.assertIn('<w:sz w:val="22"/>', b)
            self.assertIn('w:line="276"', b)

    def test_pdf_lines(self):
        t = PS.pdf_tex({"paper": "royal", "font": "EB Garamond", "size": "11.5pt", "footnote-size": "9pt", "line-spacing": "1.5"})
        self.assertIn("paperwidth=156mm,paperheight=234mm", t)
        self.assertIn("\\setmainfont{EB Garamond}", t)
        self.assertIn("\\normalsize{11.5}{13.8}", t)
        self.assertIn("\\fontsize{9}{10.8}", t)
        y = PS.rewrite_pdf_yaml("variables:\n  header-includes:\n    - \\input{style/preamble.tex}\n  fontsize: 11pt\n  papersize: a4\n",
                                {"size": "12pt", "paper": "letter"}, "build/_page/d/page.tex")
        self.assertIn("    - \\input{style/preamble.tex}\n    - \\input{build/_page/d/page.tex}\n", y)
        self.assertIn("fontsize: 12pt", y)
        self.assertIn("papersize: letter", y)

    def test_word_reference(self):
        data = (APP / "engine" / "style-default" / "reference.docx").read_bytes()
        out = PS.make_reference(data, {"paper": "letter", "font": "Georgia", "size": "11pt", "footnote-size": "9pt", "line-spacing": "double", "margins": "2.5cm"})
        z = zipfile.ZipFile(io.BytesIO(out))
        st = z.read("word/styles.xml").decode()
        normal = re.search(r'<w:style [^>]*w:styleId="Normal".*?</w:style>', st, re.S).group(0)
        self.assertIn('w:ascii="Georgia"', normal)
        self.assertIn('<w:sz w:val="22"/>', normal)
        self.assertIn('w:line="480"', normal)
        fn = re.search(r'<w:style [^>]*w:styleId="FootnoteText".*?</w:style>', st, re.S).group(0)
        self.assertIn('<w:sz w:val="18"/>', fn)
        doc = z.read("word/document.xml").decode()
        self.assertIn('<w:pgSz w:w="12240" w:h="15840"/>', doc)
        self.assertIn('w:top="1417"', doc)
        self.assertNotIn("Times New Roman", st)

    @unittest.mock.patch.object(PS, "typst_available", lambda: False)       # the LaTeX build, whether or not Typst is installed
    def test_prepare_and_layout_save(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "style" / "defaults").mkdir(parents=True)
            for f in ("pdf.yaml", "docx.yaml"):
                (root / "style" / "defaults" / f).write_text((APP / "engine" / "style-default" / "defaults" / f).read_text())
            (root / "style" / "reference.docx").write_bytes((APP / "engine" / "style-default" / "reference.docx").read_bytes())
            (root / "project.yaml").write_text("type: paper\n# citation style\ncsl: style/a.csl\n")
            self.assertEqual(PS.prepare(root, "style/defaults", "build/_page/defaults"), "")
            v = {"path": str(root), "name": "t"}
            r = LY.page_save(FakeS, v, {"data": [json.dumps({"page": {"paper": "a4", "size": "12pt"}, "pdf": {}, "word": {"font": "Georgia"}})]})
            self.assertTrue(r["ok"] and r["saved"], r)
            y = (root / "project.yaml").read_text()
            self.assertIn("csl: style/a.csl", y)
            self.assertIn("page:", y)
            self.assertEqual(PS.parse_block(y), {"paper": "a4", "size": "12pt", "word": {"font": "Georgia"}})
            out = PS.prepare(root, "style/defaults", "build/_page/defaults")
            self.assertEqual(out, "build/_page/defaults")
            self.assertIn("reference-doc: build/_page/defaults/reference-page.docx", (root / out / "docx.yaml").read_text())
            self.assertIn("build/_page/defaults/page.tex", (root / out / "pdf.yaml").read_text())
            bad = LY.page_save(FakeS, v, {"mode": ["text"], "text": ["page:\n  paper: huge\n"]})
            self.assertFalse(bad["ok"])
            r = LY.page_save(FakeS, v, {"mode": ["text"], "text": ["page:\n  font: EB Garamond   # mine\n"]})
            self.assertTrue(r["ok"], r)
            self.assertIn("font: EB Garamond   # mine", (root / "project.yaml").read_text())
            self.assertEqual((root / "project.yaml").read_text().count("page:"), 1)


class Numbering(unittest.TestCase):
    def test_numbered_headings(self):
        c = PS.parse_block("page:\n  numbered-headings: no\n  word:\n    numbered-headings: yes\n")
        self.assertEqual(PS.problems(c), [])
        self.assertIn("number-sections: false", PS.set_numbering("number-sections: true\n", PS.for_output(c, "pdf")))
        self.assertIn("number-sections: true", PS.set_numbering("from: markdown\n", PS.for_output(c, "word")))
        self.assertIn("secnumdepth}{-1000}", PS.pdf_tex(PS.for_output(c, "pdf")))
        self.assertTrue(PS.problems(PS.parse_block("page:\n  numbered-headings: maybe\n")))


class FacingPages(unittest.TestCase):
    """What a translation adds: four margins, and a font of its own for the original."""
    def test_four_margins(self):
        self.assertEqual(PS.margins4_mm("20mm 24mm 30mm 26mm"), (20, 24, 30, 26))
        self.assertEqual(PS.margin_sides("20mm 24mm 30mm 26mm")["left"], 28)      # one left and right margin: their average
        self.assertEqual(PS.problems(PS.parse_block("page:\n  margins: 20mm 24mm 30mm 26mm\n  original-font: GFS Didot\n")), [])

    def test_only_one_margin(self):
        """`auto` leaves a margin as the default, or the shared setting, has it."""
        one = PS.parse_block("page:\n  margins: auto 30mm auto auto\n")
        self.assertEqual(PS.problems(one), [])
        self.assertIn("\\geometry{bottom=30mm}", PS.facing_tex(PS.for_output(one, "pdf"), "greek"))
        self.assertIn("\\geometry{bottom=30mm}", PS.pdf_tex(PS.for_output(one, "pdf")))
        both = PS.parse_block("page:\n  margins: 2.5cm\n  pdf:\n    margins: auto 30mm auto auto\n")
        self.assertEqual(PS.margins4_mm(PS.for_output(both, "pdf")["margins"]), (25, 30, 25, 25))
        self.assertIn("top: 27mm, bottom: 30mm, left: 35mm", PS.typst_yaml("variables:\n  indent: true\n", {"margins": "auto 30mm auto auto"}))
        x = zipfile.ZipFile(io.BytesIO(PS.make_reference((PS.ENGINE_DIR / "style-default" / "reference.docx").read_bytes(), PS.for_output(one, "word"))))
        self.assertRegex(x.read("word/document.xml").decode(), r'w:top="1417" w:bottom="1701" w:left="1417"')
        for bad in ("auto", "auto 2cm", "auto auto auto auto", "2cm x"):
            self.assertTrue(PS.problems({"margins": bad}), bad)

    def test_facing_tex(self):
        s = PS.for_output(PS.parse_block("page:\n  paper: a5\n  margins: 20mm 24mm 30mm 26mm\n  original-font: GFS Didot\n"), "pdf")
        t = PS.facing_tex(s, "greek")
        self.assertIn("inner=30mm,outer=26mm", t)
        self.assertIn("\\newfontfamily\\greekfont{GFS Didot}", t)
        self.assertNotIn("facingoriginalsize", t)
        self.assertIn("\\fontsize{12}{\\f@baselineskip}", PS.facing_tex({"original-size": "12pt"}, "greek"))
        self.assertTrue(PS.problems({"original-size": "big"}))
        self.assertNotIn("\\input", PS.facing_tex({"original-font": "x}\\input{y"}, "greek"))


if __name__ == "__main__":
    unittest.main()
