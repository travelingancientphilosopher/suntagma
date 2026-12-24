"""A horizontal rule in a Word file: a thin line inside the text's margins, which comes back as `---` (export/horizontal_rule.py)."""
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)

SCRIPTS = Path(__file__).resolve().parents[1] / "engine" / "scripts"
sys.path[:0] = [str(SCRIPTS / "export"), str(SCRIPTS / "roundtrip")]
import extract_comments as EC  # noqa: E402

TEXT = "The first paragraph is about gardens and their walls.\n\n---\n\nThe second paragraph is about rivers and their banks.\n"


def document(p):
    return zipfile.ZipFile(p).read("word/document.xml").decode("utf-8")


@unittest.skipUnless(shutil.which("pandoc"), "needs pandoc")
class Rule(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.docx = Path(self.dir.name) / "a.docx"

    def build(self, text):
        subprocess.run(["pandoc", "-f", "markdown", "-o", str(self.docx)], input=text, text=True, encoding="utf-8", check=True)
        subprocess.run([sys.executable, str(SCRIPTS / "export" / "fix_table_cell_styles.py"), str(self.docx)], check=True, capture_output=True)
        return document(self.docx)

    def test_a_line_and_not_a_shape(self):
        x = self.build(TEXT + "\n* * *\n\nEnd.\n")
        self.assertNotIn("v:rect", x)
        self.assertEqual(x.count("<w:pBdr>"), 2)

    def test_comes_back_as_a_rule(self):
        self.build(TEXT)
        r = subprocess.run(["pandoc", str(self.docx), "-t", "native"], capture_output=True, text=True, encoding="utf-8", check=True)
        self.assertEqual(r.stdout.count("HorizontalRule"), 1)

    def test_the_importer_leaves_the_text_alone(self):
        self.build(TEXT)
        self.assertEqual(EC.merge_docx_into_text(self.docx, TEXT).text, TEXT)

    def test_a_file_without_rules_is_not_rewritten(self):
        import horizontal_rule
        self.build("Only a paragraph.\n")
        before = self.docx.read_bytes()
        self.assertEqual(horizontal_rule.apply(self.docx), 0)
        self.assertEqual(self.docx.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
