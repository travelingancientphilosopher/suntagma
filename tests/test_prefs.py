"""App-wide preferences (prefs.py) fill in a new paper's author, a new volume's editor and the importer's placeholders."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import prefs as PF  # noqa: E402


class Prefs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = PF.FILE
        PF.FILE = Path(self.tmp.name) / "prefs.json"
        self.assertTrue(PF.save({"name": "Mara Ellison", "affiliation": "Eastbrook College", "email": "mara@example.org",
                                 "orcid": "https://orcid.org/0000-0002-1825-0097"})["ok"])

    def tearDown(self):
        PF.FILE = self.old
        self.tmp.cleanup()

    def test_saved_and_checked(self):
        self.assertEqual(PF.get()["orcid"], "0000-0002-1825-0097")
        self.assertFalse(PF.save({"orcid": "12"})["ok"])
        self.assertFalse(PF.save({"email": "nope"})["ok"])

    def test_new_paper_and_volume(self):
        import volumes as VOLS
        p = Path(self.tmp.name) / "p"
        VOLS.scaffold(p, "A Paper", "paper")
        fm = (p / "paper.md").read_text()
        self.assertIn('  - name: "Mara Ellison"\n    affiliation: "Eastbrook College"\n    email: "mara@example.org"\n    orcid: "0000-0002-1825-0097"\n', fm)
        v = Path(self.tmp.name) / "v"
        VOLS.scaffold(v, "A Volume", "volume")
        self.assertIn('  editors:\n    - "Mara Ellison"\n', (v / "chapters" / "_toc.yaml").read_text())

    def test_importer_placeholders(self):
        f = Path(self.tmp.name) / "paper.md"
        f.write_text('---\ntitle: "[fill in]"\nauthor:\n  - name: "[fill in]"\n    affiliation: "[fill in]"\n---\n\nText.\n', encoding="utf-8")
        self.assertTrue(PF.fill_front_matter(f, "Medieval Readers of Proclus"))
        t = f.read_text()
        self.assertTrue(t.startswith('---\ntitle: "Medieval Readers of Proclus"\nauthor:\n  - name: "Mara Ellison"\n    affiliation: "Eastbrook College"\n    email: "mara@example.org"\n    orcid: "0000-0002-1825-0097"\n---\n\nText.'), t)


if __name__ == "__main__":
    unittest.main()
