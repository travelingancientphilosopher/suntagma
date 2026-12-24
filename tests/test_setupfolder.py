"""Setting up a folder that is not a paper yet (setupfolder.py): the newest draft is the text, nothing is overwritten,
Markdown is renamed, Word goes through the importer, sources move into sources/."""
import shutil
import subprocess
import sys
import tempfile
import time
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import setupfolder as SF  # noqa: E402


class SetUp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.root = Path(self.tmp.name) / "[CC vol.] Medieval Readers of Proclus"
        r.mkdir()
        (r / "Old draft.md").write_text("# Byzantine Platonism\n\nAn early draft.\n", encoding="utf-8")
        (r / "Call for papers.pdf").write_bytes(b"%PDF-1.4 x")
        (r / "refs.bib").write_text("@book{a, title={A}, year={2000}}\n", encoding="utf-8")
        old = time.time() - 86400 * 30
        os.utime(r / "Old draft.md", (old, old))
        self.cfg = Path(self.tmp.name) / "cfg"

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_survey_guesses_roles_and_title(self):
        d = SF.survey(self.root)
        roles = {f["name"]: f["role"] for f in d["files"]}
        self.assertEqual(roles, {"Old draft.md": "text", "Call for papers.pdf": "leave", "refs.bib": "bib"})
        self.assertEqual(d["title"], "Byzantine Platonism")

    def test_markdown_becomes_the_paper_and_nothing_is_lost(self):
        import volume as V
        saved = (V.load_cfg, V.save_cfg)
        V.load_cfg, V.save_cfg = (lambda: {"volumes": []}), (lambda c: None)
        try:
            j = SF.run(self.root, {"kind": "paper", "title": "Medieval Readers of Proclus",
                                   "roles": {"Old draft.md": "text", "refs.bib": "bib", "Call for papers.pdf": "source"}})
        finally:
            V.load_cfg, V.save_cfg = saved
        self.assertTrue(j["ok"], j)
        r = self.root
        self.assertEqual((r / "paper.md").read_text(), "# Byzantine Platonism\n\nAn early draft.\n")
        self.assertFalse((r / "Old draft.md").exists())
        self.assertIn("@book{a", (r / "paper-library.bib").read_text())
        self.assertTrue((r / "sources" / "Call for papers.pdf").exists())
        self.assertIn("type: paper", (r / "project.yaml").read_text())
        self.assertTrue((r / "style").is_dir())
        self.assertTrue(SF.is_set_up(r))

    def test_scaffold_never_overwrites(self):
        import volumes as VOLS
        (self.root / "README.md").write_text("mine\n", encoding="utf-8")
        made = VOLS.scaffold(self.root, "T", "paper", text=False)
        self.assertNotIn("README.md", made)
        self.assertEqual((self.root / "README.md").read_text(), "mine\n")
        self.assertFalse((self.root / "paper.md").exists())

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
    def test_word_goes_through_the_importer(self):
        import volume as V
        r = self.root
        src = Path(self.tmp.name) / "d.md"
        src.write_text("# Medieval Readers of Proclus\n\nPlethon read Plato.\n", encoding="utf-8")
        subprocess.run(["pandoc", str(src), "-o", str(r / "Chapter draft.docx")], check=True)
        saved = (V.load_cfg, V.save_cfg)
        V.load_cfg, V.save_cfg = (lambda: {"volumes": []}), (lambda c: None)
        try:
            j = SF.run(r, {"kind": "paper", "title": "Medieval Readers of Proclus", "roles": {"Chapter draft.docx": "text"}})
        finally:
            V.load_cfg, V.save_cfg = saved
        self.assertTrue(j["ok"], j)
        self.assertIn("Plethon read Plato.", (r / "paper.md").read_text(), j["log"])
        self.assertIn('title: "Medieval Readers of Proclus"', (r / "paper.md").read_text())
        self.assertTrue((r / "Chapter draft.docx").exists())               # the Word file itself stays
        self.assertTrue((r / "Old draft.md").exists())


if __name__ == "__main__":
    unittest.main()
