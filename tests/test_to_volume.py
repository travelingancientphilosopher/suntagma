"""A paper becomes a volume whose first chapter is the paper."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the app on the path)
import paths as P
import prefs as PF
import volumes as VOLS


class ToVolume(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(PF, "FILE", Path(self.tmp.name) / "prefs.json")
        p.start()
        self.addCleanup(p.stop)
        self.root = Path(self.tmp.name) / "p"
        self.root.mkdir()
        VOLS.scaffold(self.root, "Medieval Readers of Proclus: A Study", "paper")
        (self.root / "paper-library.bib").write_text("@book{a, title={A}}\n", encoding="utf-8")
        P._CACHE.clear()

    def test_files_move_and_settings_change(self):
        r = subprocess.run(["git", "init", "-q"], cwd=self.root)
        subprocess.run(["git", "add", "-A"], cwd=self.root)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], cwd=self.root)
        res = VOLS.to_volume(self.root)
        cid = res["chapter"]
        self.assertEqual(cid, "01-medieval-readers-of-proclus")
        self.assertFalse(P.is_paper(self.root))
        self.assertEqual(P.chapter_file(self.root, cid), self.root / "chapters" / f"{cid}.md")
        self.assertTrue((self.root / "chapters" / f"{cid}.md").exists())
        self.assertFalse((self.root / "paper.md").exists())
        self.assertIn("@book{a", (self.root / "bib" / "volume.bib").read_text())
        self.assertEqual(P.bib_rel(self.root), "bib/volume.bib")
        self.assertIn("bibliography: bib/volume.bib", (self.root / "chapters" / f"{cid}.md").read_text())
        self.assertIn(f"  - {cid}", (self.root / "chapters" / "_toc.yaml").read_text())
        st = subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True, text=True).stdout
        self.assertRegex(st, r"R. paper.md -> chapters/")
        with self.assertRaises(ValueError):
            VOLS.to_volume(self.root)


if __name__ == "__main__":
    unittest.main()
