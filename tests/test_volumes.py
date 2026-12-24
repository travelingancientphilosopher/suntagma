"""Opening, creating and listing several volumes."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))


class Volumes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        import volume as V
        self.V = V
        self._old = V.CONFIG
        V.CONFIG = self.tmp / "config.json"
        src = self.tmp / "src"
        (src / "scripts" / "checks").mkdir(parents=True)
        (src / "scripts" / "checks" / "x.py").write_text("print(1)\n")
        (src / "scripts" / "common").mkdir()
        (src / "scripts" / "common" / "project.py").write_text("")
        (src / "style" / "vale" / "styles" / "config" / "vocabularies" / "Src").mkdir(parents=True)
        (src / "style" / "vale" / "styles" / "config" / "vocabularies" / "Src" / "accept.txt").write_text("Vogel\n")
        (src / "style" / "a.csl").write_text("csl")
        (src / "Makefile").write_text("all:\n")
        (src / "project.yaml").write_text("short-name: Src\n")
        V.save_cfg({"volumes": [{"name": "Src", "path": str(src), "remote": "", "branch": "", "is_volume": True}], "default": "Src"})
        self.src = src

    def tearDown(self):
        self.V.CONFIG = self._old

    def test_adopt_plain_folder_and_forget(self):
        import volumes as VS
        d = self.tmp / "plain"
        d.mkdir()
        v = VS.adopt(str(d))
        self.assertEqual(v["name"], "plain")
        self.assertEqual(self.V.load_cfg()["default"], "plain")
        self.assertEqual(VS.adopt(str(d))["name"], "plain")                       # again: no duplicate
        self.assertEqual(len(self.V.load_cfg()["volumes"]), 2)
        self.assertEqual(VS.missing_tooling(d), ["style"])                        # scripts come from the app
        self.assertEqual(VS.add_tools(str(d)), ["style", "Makefile"])
        self.assertEqual(VS.missing_tooling(d), [])
        self.assertEqual(VS.add_tools(str(d)), [])
        self.assertTrue(VS.forget("plain"))
        self.assertEqual(self.V.load_cfg()["default"], "Src")
        self.assertTrue(d.exists())                                               # files are never deleted

    def test_same_name_gets_a_suffix(self):
        import volumes as VS
        a, b = self.tmp / "a" / "paper", self.tmp / "b" / "paper"
        a.mkdir(parents=True)
        b.mkdir(parents=True)
        self.assertEqual(VS.adopt(str(a))["name"], "paper")
        self.assertEqual(VS.adopt(str(b))["name"], "paper-2")

    def test_create_new_volume(self):
        import engine as E
        import volumes as VS
        v = VS.create(str(self.tmp / "vols"), 'My Volume: "a" test', "volume")
        r = Path(v["path"])
        self.assertFalse((r / "scripts").exists())                                # the scripts stay in the app
        self.assertTrue(E.is_stub(r / "Makefile"))
        self.assertTrue((r / "style" / "defaults" / "docx.yaml").exists())
        self.assertTrue((r / "style" / "reference.docx").exists())
        self.assertEqual((r / "style" / "vale" / "styles" / "config" / "vocabularies" / "House" / "accept.txt").read_text(), "")
        self.assertFalse(list((r / "style").glob("*.bak")))
        y = (r / "project.yaml").read_text()
        self.assertIn("type: volume", y)
        self.assertIn('name: "My Volume: \\"a\\" test"', y)
        self.assertIn(f"engine: {E.version()}", y)
        self.assertEqual(E.recorded(r), E.version())
        self.assertIn("contents: []", (r / "chapters" / "_toc.yaml").read_text())
        self.assertTrue((r / "bib" / "volume.bib").exists())
        self.assertTrue((r / "sent" / ".gitkeep").exists())
        readme = (r / "README.md").read_text()
        self.assertIn("pandoc chapters/<id>.md --defaults style/defaults/docx.yaml", readme)
        self.assertIn("/build/", (r / ".gitignore").read_text())
        self.assertTrue((r / ".git").exists())
        self.assertEqual(E.tools(r), E.ENGINE)
        self.assertEqual(E.fix_cmd(r, ["scripts/checks/lint.py", "x"]), [str(E.ENGINE / "scripts/checks/lint.py"), "x"])
        with self.assertRaises(ValueError):
            VS.create(str(self.tmp / "vols"), 'My Volume: "a" test', "volume")      # not empty any more

    def test_create_new_paper(self):
        import paths as P
        import volumes as VS
        r = Path(VS.create(str(self.tmp / "papers"), "On Being", "paper")["path"])
        y = (r / "project.yaml").read_text()
        self.assertIn("type: paper", y)
        md = (r / "paper.md").read_text()                                         # at the top, next to its .bib
        self.assertTrue(md.startswith('---\ntitle: "On Being"\n'))
        self.assertIn("bibliography: paper-library.bib", md)
        self.assertTrue((r / "paper-library.bib").exists())
        for absent in ("chapters", "bib", "sent", "scripts"):                      # minimal: sent/ is made when first needed
            self.assertFalse((r / absent).exists(), absent)
        self.assertIn("pandoc paper.md --defaults style/defaults/pdf.yaml -o build/paper.pdf", (r / "README.md").read_text())
        self.assertIn("/paper_reviewed.md", (r / ".gitignore").read_text())
        self.assertTrue(P.is_paper(r))
        self.assertEqual(P.chapter_file(r, "paper"), r / "./paper.md")
        self.assertEqual(P.chapter_rel(r, "paper"), "paper.md")
        self.assertEqual(P.bib_file(r), r / "paper-library.bib")
        self.assertEqual([p.name for p in P.chapter_files(r)], ["paper.md"])     # never README.md
        self.assertEqual(P.cid_of(r, "paper.md"), "paper")
        self.assertIsNone(P.cid_of(r, "README.md"))
        with self.assertRaises(ValueError):
            VS.create(str(self.tmp / "papers"), "", "paper")

    def test_paths_of_a_volume(self):
        import paths as P
        r = self.src
        self.assertFalse(P.is_paper(r))
        self.assertEqual(P.chapter_rel(r, "01-x"), "chapters/01-x.md")
        self.assertEqual(P.bib_rel(r), "bib/volume.bib")
        self.assertEqual(P.cid_of(r, "chapters/01-x.md"), "01-x")
        self.assertIsNone(P.cid_of(r, "bib/volume.bib"))

    def test_freeze_copies_the_engine(self):
        import engine as E
        import volumes as VS
        r = Path(VS.create(str(self.tmp / "papers"), "Frozen", "paper", make_git=False)["path"])
        VS.freeze(str(r))
        self.assertTrue((r / "scripts" / "common" / "project.py").exists())
        self.assertFalse(E.is_stub(r / "Makefile"))
        self.assertTrue(E.own_tools(r))
        self.assertEqual(E.tools(r), r)
        self.assertEqual(E.fix_cmd(r, ["scripts/checks/lint.py"]), ["scripts/checks/lint.py"])
        self.assertTrue(E.recorded(r).startswith("frozen at "))
        with self.assertRaises(ValueError):
            VS.freeze(str(r))

    def test_engine_link(self):
        import engine as E
        lp = E.ensure_link()
        self.assertEqual(lp, self.tmp / "engine")
        self.assertTrue((lp / "Makefile").exists())
        self.assertEqual(E.ensure_link(), lp)                                     # again: unchanged

    def test_cli_open_registers(self):
        import volumes as VS
        d = self.tmp / "other"
        d.mkdir()
        VS.adopt(str(d), make_default=False)
        self.assertEqual(self.V.load_cfg()["default"], "Src")

    def test_volumes_page_and_switcher_data(self):
        import server as SV
        import volumes as VS
        d = self.tmp / "plain"
        d.mkdir()
        VS.adopt(str(d), make_default=False)
        html = VS.page(SV, {"name": "Src", "path": str(self.src)}).decode()
        self.assertIn("Open a folder", html)
        self.assertIn("plain", html)
        self.assertIn("Add tools", html)                                          # plain has no style/ yet
        self.assertIn("own copy of the tools", html)                              # Src has its own scripts/
        self.assertIn("Start a new academic project", html)
        self.assertIn("name=kind value=paper", html)


class ProvisionalNote(unittest.TestCase):
    def test_front_bits_reads_the_note(self):
        import reader as R
        md = "---\ntitle: T\nabstract: A\nprovisional-note: This is *provisional* and needs work.\n---\n\nBody\n"
        fb = R._front_bits(md)
        self.assertEqual(fb["note"], "This is *provisional* and needs work.")
        self.assertEqual(fb["abstract"], "A")


if __name__ == "__main__":
    unittest.main()
