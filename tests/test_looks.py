"""Choose a look: the Word file is made from the default one, a look is written into the project and set, and the
house style clears it again."""
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the app on the path)
import looks as LK
import paths as P
import prefs as PF
import templates as TP
import volumes as VOLS


class Looks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(PF, "FILE", Path(self.tmp.name) / "prefs.json")
        p.start()
        self.addCleanup(p.stop)
        self.root = Path(self.tmp.name) / "p"
        self.root.mkdir()
        VOLS.scaffold(self.root, "A Paper", "paper")
        P._CACHE.clear()

    def test_docx_has_the_page_and_font(self):
        z = zipfile.ZipFile(io.BytesIO(LK.make_docx(LK.BY_ID["book"]["docx"])))
        self.assertIn('w:w="8845"', z.read("word/document.xml").decode())
        st = z.read("word/styles.xml").decode()
        self.assertIn('w:ascii="Garamond"', st)
        self.assertNotIn("Times New Roman", st)

    def test_use_and_back_to_house(self):
        made = LK.use(self.root, "preprint")
        self.assertEqual(sorted(made), ["style/templates/look-preprint.docx", "style/templates/look-preprint.tex"])
        self.assertEqual(LK.current(self.root), "preprint")
        self.assertFalse(TP.is_full_template(self.root, "style/templates/look-preprint.tex"))
        LK.use(self.root, "house")
        self.assertEqual(LK.current(self.root), "house")

    def test_excerpt_keeps_used_notes_only(self):
        t = "---\ntitle: X\n---\n\nOne[^a] two.\n\n" + "word " * 1000 + "\n\nLater[^b].\n\n[^a]: Note a.\n\n[^b]: Note b.\n"
        x = LK.excerpt(t, 900)
        self.assertIn("[^a]: Note a.", x)
        self.assertNotIn("Note b", x)
        self.assertTrue(x.startswith("---\ntitle: X\n---\n"))

    def test_preview_of_an_older_project_has_the_highlight_filter(self):
        y = self.root / "style" / "defaults" / "pdf.yaml"
        y.write_text("".join(x for x in y.read_text(encoding="utf-8").splitlines(True) if "highlight.lua" not in x), encoding="utf-8")
        for lid in LK.BY_ID:
            LK.preview_cmd(self.root, P.PAPER_ID, lid)
            made = (self.root / "build" / "looks" / P.PAPER_ID / f"{lid}.yaml").read_text(encoding="utf-8")
            self.assertEqual(made.count("highlight.lua"), 1, lid)


if __name__ == "__main__":
    unittest.main()
