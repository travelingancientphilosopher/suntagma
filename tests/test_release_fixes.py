"""Things found while testing for the first release (December 2026) that no other test covers."""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))


class FolderNames(unittest.TestCase):
    def test_accented_letters(self):
        import volumes as V
        self.assertEqual(V.slug("Neue Bände"), "Neue-Bande")


@unittest.skipUnless(shutil.which("pandoc"), "needs pandoc")
class WordFileHead(unittest.TestCase):
    def test_title_and_authors_are_kept(self):
        """pandoc takes Word's Title, Subtitle and Author paragraphs out of the text: they belong in the front matter."""
        import importlib.util                         # the engine's, by its place: another test may have loaded a project's own
        spec = importlib.util.spec_from_file_location("engine_ingest_docx", HERE / "engine" / "scripts" / "ingest" / "ingest_docx.py")
        I = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(I)
        with tempfile.TemporaryDirectory() as t:
            src, out = Path(t) / "a.md", Path(t) / "a.docx"
            src.write_text('---\ntitle: The *One* & "Being"\nsubtitle: A sub\nauthor: [Ann Smith, Bob Łukasz]\n---\n\nText.\n', encoding="utf-8")
            subprocess.run(["pandoc", str(src), "-o", str(out)], check=True)
            h = I.docx_head(out)
        self.assertEqual(h["title"], 'The *One* & "Being"')
        self.assertEqual(h["subtitle"], "A sub")
        self.assertEqual(h["author"], ["Ann Smith", "Bob Łukasz"])


class NoAnswer(unittest.TestCase):
    def test_a_save_that_did_not_arrive_is_sent_again(self):
        for name, n in (("writer.py", 2), ("facing.py", 2)):
            s = (HERE / name).read_text(encoding="utf-8")
            self.assertEqual(len(re.findall(r"if\([rj]\.off\)", s)), n, name)


if __name__ == "__main__":
    unittest.main()
