"""Reference libraries: other .bib files searched when inserting a citation; a chosen entry is copied into the project."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the app on the path)
import libraries as LIB
import paths as P
import prefs as PF
import volumes as VOLS


class Libraries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        for mod, name in ((LIB, "libraries.json"), (PF, "prefs.json")):
            p = mock.patch.object(mod, "FILE", t / name)
            p.start()
            self.addCleanup(p.stop)
        self.root = t / "p"
        self.root.mkdir()
        VOLS.scaffold(self.root, "A Paper", "paper")
        (self.root / "paper-library.bib").write_text("@book{own2001,\n  author = {Own, A.},\n  title = {Mine},\n  year = {2001},\n}\n")
        self.zot = t / "zotero.bib"
        self.zot.write_text("@book{own2001,\n  title = {Other copy},\n}\n\n@article{hartley1996,\n  author = {Hartley, John},\n  title = {The Later Academics},\n  year = {1996},\n}\n")
        P._CACHE.clear()

    def test_cite_keys_in_text(self):
        import richapi as RA
        t = "see @a1 and [@b; @c, p. 3] {++x++}{>>@Mara Ellison 2026-12-08<<} mail x@y.com https://m.org/@z"
        self.assertEqual(RA.cite_keys(t), ["b", "c", "a1"])

    def test_search_and_adopt(self):
        self.assertTrue(LIB.add(None, str(self.zot), "all")["ok"])
        hits = LIB.search(self.root, "hartley", {"own2001"})
        self.assertEqual([h["key"] for h in hits], ["hartley1996"])
        self.assertEqual(LIB.search(self.root, "own", {"own2001"}), [])
        r = LIB.adopt(self.root, "hartley1996", hits[0]["libpath"])
        self.assertTrue(r["ok"] and r["added"], r)
        t = (self.root / "paper-library.bib").read_text()
        self.assertIn("@article{hartley1996,", t)
        self.assertIn("@book{own2001,", t)
        self.assertFalse(LIB.adopt(self.root, "hartley1996", hits[0]["libpath"])["added"])

    def test_copy_cited_keys_from_library(self):
        """The GUI's link-citations: cited [@keys] missing from the project's .bib come over from a library in one write."""
        self.assertEqual(LIB.find_keys(self.root, ["hartley1996"])["libraries"], 0)
        LIB.add(None, str(self.zot), "all")
        f = LIB.find_keys(self.root, ["own2001", "hartley1996", "nowhere2020"])
        self.assertEqual(f["bib"], "paper-library.bib")
        self.assertEqual(f["have"], ["own2001"])
        self.assertEqual(list(f["found"]), ["hartley1996"])
        self.assertEqual(f["found"]["hartley1996"]["label"], "Hartley 1996")
        self.assertEqual(f["missing"], ["nowhere2020"])
        r = LIB.adopt_many(self.root, ["hartley1996", "nowhere2020", "own2001"])
        self.assertEqual((r["added"], r["missing"]), (["hartley1996"], ["nowhere2020"]))
        t = (self.root / "paper-library.bib").read_text()
        self.assertEqual(t.count("@article{hartley1996,"), 1)
        self.assertEqual(t.count("@book{own2001,"), 1)
        self.assertEqual(LIB.adopt_many(self.root, ["hartley1996"])["added"], [])

    def test_project_list_and_unknown_file(self):
        LIB.add(self.root, str(self.zot), "project")
        self.assertEqual([r["name"] for r in LIB.listing(self.root)["project"]], ["zotero.bib"])
        self.assertFalse(LIB.adopt(self.root, "hartley1996", str(Path(self.tmp.name) / "elsewhere.bib"))["ok"])
        self.assertFalse(LIB.add(self.root, str(self.root / "paper.md"), "project")["ok"])


if __name__ == "__main__":
    unittest.main()
