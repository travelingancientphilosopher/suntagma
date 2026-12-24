"""The picture of a look's first page is made by pdfpic.py, without Quick Look."""
import sys
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import looks
import pdfpic

try:
    import pymupdf
except ImportError:
    pymupdf = None


class PdfPic(unittest.TestCase):
    def test_no_quick_look(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "project.yaml").write_text("type: paper\n", encoding="utf-8")
            (root / "paper.md").write_text("---\ntitle: T\n---\n\nText.\n", encoding="utf-8")
            (root / "style" / "defaults").mkdir(parents=True)
            (root / "style" / "defaults" / "pdf.yaml").write_text("pdf-engine: xelatex\n", encoding="utf-8")
            cmd, _ = looks.preview_cmd(root, "paper", "preprint")
        self.assertNotIn("qlmanage", cmd[-1])
        self.assertIn("pdfpic.py", cmd[-1])
        self.assertIn(sys.executable, cmd[-1])

    @unittest.skipUnless(pymupdf, "PyMuPDF is not installed")
    def test_first_page(self):
        with tempfile.TemporaryDirectory() as t:
            pdf, png = str(Path(t) / "a b.pdf"), str(Path(t) / "a.png")
            d = pymupdf.open()
            d.new_page(width=300, height=600)
            d.new_page(width=600, height=300)
            d.save(pdf)
            self.assertTrue(pdfpic.first_page(pdf, png, 1100))
            pix = pymupdf.Pixmap(png)
            self.assertEqual((pix.width, pix.height), (550, 1100))


if __name__ == "__main__":
    unittest.main()
