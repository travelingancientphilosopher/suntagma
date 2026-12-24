"""The PDF and Word templates chosen for the volume or one chapter (templates.py) reach the builds."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import templates as TP  # noqa: E402

PDF = """pdf-engine: xelatex
csl: style/a.csl
variables:
  header-includes:
    - \\input{style/preamble.tex}
  fontsize: 11pt
"""
DOCX = "from: markdown\nreference-doc: style/reference.docx\ncsl: style/a.csl\n"


class Templates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.root = Path(self.tmp.name)
        (r / "chapters").mkdir()
        (r / "style" / "defaults").mkdir(parents=True)
        (r / "project.yaml").write_text("name: Test\nchapters: chapters\n", encoding="utf-8")
        (r / "chapters" / "01-a.md").write_text("---\ntitle: A\n---\n\nText.\n", encoding="utf-8")
        (r / "chapters" / "02-b.md").write_text("No front matter.\n", encoding="utf-8")
        (r / "style" / "defaults" / "pdf.yaml").write_text(PDF, encoding="utf-8")
        (r / "style" / "defaults" / "docx.yaml").write_text(DOCX, encoding="utf-8")
        (r / "style" / "house.docx").write_bytes(b"PK")
        (r / "style" / "extra.tex").write_text("\\usepackage{xcolor}\n", encoding="utf-8")
        (r / "style" / "whole.latex").write_text("\\documentclass{article}\n$body$\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_nothing_set_leaves_the_house_style(self):
        self.assertEqual(TP.defaults_dir(self.root, "01-a"), "")

    def test_a_volume_word_template_reaches_every_chapter(self):
        TP.set_value(self.root, "docx-reference", "style/house.docx")
        d = TP.defaults_dir(self.root, "02-b")
        self.assertIn("reference-doc: style/house.docx", (self.root / d / "docx.yaml").read_text())
        self.assertIn("docx-reference: style/house.docx", (self.root / "project.yaml").read_text())

    def test_a_chapter_template_wins_and_a_preamble_is_added_after_the_house_one(self):
        TP.set_value(self.root, "pdf-template", "style/whole.latex")
        TP.set_value(self.root, "pdf-template", "style/extra.tex", "01-a")
        st = TP.state(self.root, "01-a")["pdf-template"]
        self.assertEqual((st["from"], st["kind"]), ("chapter", "preamble"))
        pdf = (self.root / TP.defaults_dir(self.root, "01-a", "style/b.csl") / "pdf.yaml").read_text()
        self.assertIn("    - \\input{style/preamble.tex}\n    - \\input{style/extra.tex}\n", pdf)
        self.assertIn("csl: style/b.csl", pdf)
        self.assertNotIn("template:", pdf)
        self.assertTrue((self.root / "chapters" / "01-a.md").read_text().startswith("---\ntitle: A\npdf-template: style/extra.tex\n---\n"))

    def test_a_whole_latex_template_replaces_pandocs(self):
        TP.set_value(self.root, "pdf-template", "style/whole.latex")
        pdf = (self.root / TP.defaults_dir(self.root, "02-b") / "pdf.yaml").read_text()
        self.assertTrue(pdf.startswith("template: style/whole.latex\n"))

    def test_clearing_takes_the_line_out(self):
        TP.set_value(self.root, "pdf-template", "style/extra.tex", "02-b")
        self.assertIn("pdf-template:", (self.root / "chapters" / "02-b.md").read_text())
        TP.set_value(self.root, "pdf-template", "", "02-b")
        self.assertNotIn("pdf-template", (self.root / "chapters" / "02-b.md").read_text())

    def test_a_file_from_outside_is_copied_in(self):
        with tempfile.TemporaryDirectory() as other:
            f = Path(other) / "press.docx"
            f.write_bytes(b"PK2")
            rel, note = TP.adopt(self.root, str(f), "docx-reference")
        self.assertEqual(rel, "style/templates/press.docx")
        self.assertTrue((self.root / rel).exists() and note)
        with self.assertRaises(ValueError):
            TP.adopt(self.root, str(self.root / "style" / "extra.tex"), "docx-reference")

    def test_layout_passes_the_folder_to_make(self):
        import layout as LY
        TP.set_value(self.root, "docx-reference", "style/house.docx")
        cmd = LY.command(self.root, "01-a", "docx", "author", False, "", False)[0]
        self.assertIn("DEFAULTS_DIR=build/_tpl/01-a", cmd)


if __name__ == "__main__":
    unittest.main()
