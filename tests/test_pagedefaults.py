"""What Layout says an option left on Default gives (pagedefaults.py), against the app's own style files."""
import os
import shutil
import unittest

from helpers import APP, VolumeCase

import looks as LK
import pagedefaults as PD

BOOK = """\\documentclass[11pt,twoside]{book}
\\usepackage[paperwidth=150mm,paperheight=230mm,inner=2cm,outer=24mm,top=22mm,bottom=26mm]{geometry}  % \\geometry{top=1mm}
"""


class Defaults(VolumeCase):
    def setUp(self):
        super().setUp()
        s = self.root / "style"
        if s.is_symlink():
            s.unlink()
        shutil.copytree(APP / "engine" / "style-default", s)

    def test_latex_typst_and_word_agree_with_the_builds(self):
        d = PD.usual(self.root, "01-first", "")
        for k, x in {"paper": "A4", "size": "11 pt", "footnote-size": "9.5 pt", "margins": "2.7cm 3.5cm", "numbered-headings": "numbered"}.items():
            self.assertEqual(d["pdf"][k], x)
        self.assertEqual((d["word"]["margins"], d["word"]["line-spacing"], d["word"]["font"]), ("2.5cm", "1.5", "Times New Roman"))
        self.assertNotIn("paper", d["word"])                  # the reference file names none: plain "Default"
        b = self.root / "bin"
        b.mkdir()
        (b / ("typst.exe" if os.name == "nt" else "typst")).write_text("")
        (b / ("typst.exe" if os.name == "nt" else "typst")).chmod(0o755)
        t = PD.usual(self.root, "01-first", str(b))["pdf"]
        self.assertEqual({k: t[k] for k in d["pdf"] if k != "font"}, {k: x for k, x in d["pdf"].items() if k != "font"})

    def test_the_projects_own_page_and_a_look(self):
        f = self.root / "style" / "preamble.tex"
        f.write_text(f.read_text(encoding="utf-8").replace("top=2.7cm", "top=3cm"), encoding="utf-8")
        self.assertEqual(PD.usual(self.root, "01-first", "")["pdf"]["margins"], "3cm 2.7cm 3.5cm 3.5cm")
        LK.use(self.root, "book")
        d = PD.usual(self.root, "01-first", "")
        self.assertEqual((d["pdf"]["paper"], d["pdf"]["size"], d["pdf"]["mm"]), ("Royal octavo", "10.5 pt", ["20", "24", "19", "19"]))
        self.assertNotIn("line-spacing", d["pdf"])
        self.assertEqual((d["word"]["paper"], d["word"]["font"]), ("Royal octavo", "Garamond"))

    def test_a_translation(self):
        self.assertEqual(PD.usual(self.root, "@book", "")["pdf"]["mm"], ["22", "26", "20", "24"])
        (self.root / "style" / "facing-preamble.tex").write_text(BOOK, encoding="utf-8")
        d = PD.usual(self.root, "@book", "")["pdf"]
        self.assertEqual((d["paper"], d["mm"], d["footnote-size"]), ("150 × 230 mm", ["22", "26", "20", "24"], "9 pt"))

    def test_a_template_of_ones_own(self):
        (self.root / "style" / "own.tex").write_text("\\documentclass{article}\n$body$\n", encoding="utf-8")
        import templates as TP
        TP.set_value(self.root, "pdf-template", "style/own.tex")
        self.assertEqual(PD.usual(self.root, "01-first", "")["pdf"], {})


if __name__ == "__main__":
    unittest.main()
