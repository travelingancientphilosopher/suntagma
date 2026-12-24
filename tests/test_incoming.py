"""A chapter returned in another format (LibreOffice, older Word, RTF, Markdown, LaTeX) is made into a .docx first."""
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import imports as IM  # noqa: E402


@unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
class Incoming(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.inbox = self.root / "build" / "imports" / "_inbox"
        self.inbox.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def text_of(self, docx: Path) -> str:
        with zipfile.ZipFile(docx) as z:
            return z.read("word/document.xml").decode("utf-8")

    def test_names_keep_their_kind(self):
        self.assertEqual(IM.safe_name("Chapter 3.odt"), "Chapter 3.odt")
        self.assertEqual(IM.safe_name("ch.tex"), "ch.tex")
        self.assertEqual(IM.safe_name("ch.exe"), "ch.exe.docx")

    def test_markdown_comes_in_as_word(self):
        f = self.inbox / "ch.md"
        f.write_text("# Title\n\nThe philosophers are depicted as two sorts.\n", encoding="utf-8")
        out, how = IM.to_docx(self.root, f)
        self.assertTrue(out and zipfile.is_zipfile(out), how)
        self.assertIn("two sorts", self.text_of(out))
        self.assertIn("Markdown", how)

    def test_latex_comes_in_as_word(self):
        f = self.inbox / "ch.tex"
        f.write_text("\\section{Title}\nThe philosophers are \\emph{depicted} as two sorts.\n", encoding="utf-8")
        out, how = IM.to_docx(self.root, f)
        self.assertTrue(out and zipfile.is_zipfile(out), how)
        self.assertIn("depicted", self.text_of(out))

    def test_an_unknown_kind_is_refused(self):
        f = self.inbox / "ch.pages"
        f.write_bytes(b"x")
        out, why = IM.to_docx(self.root, f)
        self.assertIsNone(out)
        self.assertTrue(why)

    @unittest.skipUnless(IM._soffice(), "LibreOffice is not installed")
    def test_rtf_through_libreoffice(self):
        f = self.inbox / "ch.rtf"
        f.write_text("{\\rtf1\\ansi The philosophers are depicted as two sorts.\\par}", encoding="utf-8")
        out, how = IM.to_docx(self.root, f)
        self.assertTrue(out and zipfile.is_zipfile(out), how)
        self.assertIn("two sorts", self.text_of(out))


if __name__ == "__main__":
    unittest.main()
