"""The people panel: who is on the list, adding, changing and removing them (people.py), in throw-away projects."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import helpers  # noqa: F401  (puts the app on the path)
import people as PE
import volmeta as VM

S = SimpleNamespace(ID_RE=re.compile(r"^[\w\-]+$"))
PAPER = "---\ntitle: X\nauthor:\n  - name: Me Myself\n    email: me@example.org\n  - name: Lucas Vermeer\n    affiliation: Northfield University\nword-goal: 500\n---\n\nText.\n"


class People(unittest.TestCase):
    def project(self, files, git=True):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for f, t in files.items():
            (root / f).parent.mkdir(parents=True, exist_ok=True)
            (root / f).write_text(t, encoding="utf-8")
        if git:
            for a in (["init", "-q"], ["config", "user.name", "Me Myself"], ["config", "user.email", "me@example.org"], ["add", "."],
                      ["commit", "-qm", "x"], ["commit", "-qm", "y", "--allow-empty", "--author=Anna K <anna@example.org>"]):
                subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)
        self.root = root
        return root

    def paper(self, **k):
        return self.project({"project.yaml": "# mine\ntype: paper\nchapters: .   # here\n", "paper.md": PAPER}, **k)

    def do(self, fn, **f):
        return fn(S, {"path": str(self.root)}, {k: [x] for k, x in f.items()})

    def test_everyone_is_one_row_each_and_knows_you(self):
        self.paper()
        f = self.root / "paper.md"
        f.write_text(PAPER.replace("Me Myself", "M. E. Myself").replace("  - name: Lucas", "  - name: Anna Kowalska\n    email: anna@example.org\n  - name: Lucas")
                     .replace("Lucas Vermeer", "Élodie D’Arc-Müller"), encoding="utf-8")
        self.assertEqual(sorted((p["name"], p["tag"], p["me"]) for p in PE.everyone(self.root)),
                         [("Anna Kowalska", "AnnaKowalska", False), ("M. E. Myself", "M.E.Myself", True), ("Élodie D’Arc-Müller", "ÉlodieDArc-Müller", False)])
        import todo as TD
        self.assertEqual(TD.TAG.findall("x #ÉlodieDArc-Müller, #M.E.Myself."), ["ÉlodieDArc-Müller", "M.E.Myself"])

    def who(self, cid="", name="Lucas Vermeer"):
        return next((p for p in PE.people(self.root, cid)["people"] if p["name"] == name), None)

    def test_author_email_goes_to_the_front_matter(self):
        r = self.paper()
        self.assertEqual(self.who("paper")["role"], "Author")
        self.assertTrue(self.do(PE.save, chapter="paper", was="Lucas Vermeer", name="Lucas Vermeer", email="jan@example.org", aff="Northfield University", works="word")["ok"])
        self.assertEqual(self.who("paper")["email"], "jan@example.org")
        t = (r / "paper.md").read_text()
        self.assertEqual(t, PAPER.replace("Northfield University\n", "Northfield University\n    email: jan@example.org\n"))
        self.assertNotIn("people:", (r / "project.yaml").read_text())

    def test_how_they_work_and_back(self):
        r = self.paper()
        before = (r / "project.yaml").read_text()
        self.do(PE.save, chapter="paper", was="Lucas Vermeer", name="Lucas Vermeer", aff="Northfield University", works="git")
        self.assertEqual(self.who("paper")["how"], "Works with the shared copy (Git)")
        self.assertIn("works: git", (r / "project.yaml").read_text())
        self.assertTrue((r / "project.yaml").read_text().startswith(before))
        self.do(PE.save, chapter="paper", was="Lucas Vermeer", name="Lucas Vermeer", aff="Northfield University", works="word")
        self.assertEqual(self.who("paper")["how"], "Gets Word files from you")
        self.assertNotIn("people:", (r / "project.yaml").read_text())
        self.assertEqual((r / "paper.md").read_text(), PAPER)

    def test_add_and_remove(self):
        r = self.paper(git=False)
        self.assertTrue(self.do(PE.save, chapter="paper", name="Ἄννα Κ.", email="a@example.org", works="word", **{"as": "other"})["ok"])
        p = self.who("paper", "Ἄννα Κ.")
        self.assertEqual((p["role"], p["email"], p["how"]), ("Collaborator", "a@example.org", "Gets Word files from you"))
        self.assertNotIn("Κ.", (r / "paper.md").read_text())
        self.assertFalse(self.do(PE.save, chapter="paper", name="Lucas Vermeer", **{"as": "other"})["ok"])   # there already
        self.assertFalse(self.do(PE.save, chapter="paper", name="B", email="nonsense", **{"as": "other"})["ok"])
        self.do(PE.save, chapter="paper", name="New Author", works="word", **{"as": "author"})
        self.assertEqual(self.who("paper", "New Author")["role"], "Author")
        for n in ("Ἄννα Κ.", "New Author"):
            self.assertTrue(self.do(PE.remove, chapter="paper", name=n)["ok"])
            self.assertIsNone(self.who("paper", n))
        self.assertEqual((r / "paper.md").read_text(), PAPER)

    def test_someone_in_the_history(self):
        self.paper()
        self.assertEqual(self.who("", "Anna K")["role"], "Contributor")
        self.assertFalse(self.do(PE.save, was="Anna K", name="Other Name")["ok"])
        self.assertTrue(self.do(PE.save, was="Anna K", name="Anna K", email="new@example.org", works="word")["ok"])
        self.assertEqual((self.who("", "Anna K")["email"], self.who("", "Anna K")["works"]), ("new@example.org", "word"))
        self.assertTrue(self.do(PE.remove, name="Anna K")["ok"])
        self.assertIsNone(self.who("", "Anna K"))
        self.assertTrue(self.do(PE.save, name="Anna K", works="git", **{"as": "other"})["ok"])
        self.assertIsNotNone(self.who("", "Anna K"))
        self.assertFalse(self.do(PE.remove, name="Me Myself")["ok"])

    def test_volume_editors(self):
        r = self.project({"project.yaml": "name: V\n", "chapters/_toc.yaml": 'volume:\n  title: "V"\n  editors:\n    - "Me Myself"\n  publisher: ""\n\ncontents:\n  - 01-a\n',
                          "chapters/01-a.md": "---\ntitle: A\nauthors:\n  - name: Lucas Vermeer\n---\n\nText.\n"})
        self.assertEqual(VM.read_volume(r)["volume"]["editors"], ["Me Myself"])
        self.assertTrue(self.do(PE.save, name="Bo Li", email="bo@example.org", works="git", **{"as": "editor"})["ok"])
        self.assertEqual(VM.read_volume(r)["volume"]["editors"], ["Me Myself", "Bo Li"])
        self.assertEqual((self.who("01-a", "Bo Li")["role"], self.who("01-a", "Bo Li")["email"]), ("Co-editor", "bo@example.org"))
        self.do(PE.save, chapter="01-a", was="Lucas Vermeer", name="Lucas Vermeer", email="jan@example.org", works="word")
        t = (r / "chapters/01-a.md").read_text()
        self.assertIn("authors:\n  - name: Lucas Vermeer\n    email: jan@example.org\n", t)
        self.assertNotIn("author:\n", t.replace("authors:\n", ""))
        self.do(PE.remove, name="Bo Li")
        self.assertEqual(VM.read_volume(r)["volume"]["editors"], ["Me Myself"])

    def test_translation_sides(self):
        r = self.project({"project.yaml": "type: facing\nleft: grc\nleft-name: Greek\nleft-editor: Me Myself\nright: en\nright-editor: \"By hand\"\npeople:   # who\n  - name: Me Myself\n    side: left\n\ntext: text\n",
                          "chapters/_toc.yaml": 'volume:\n  title: "V"\n  editors: ["Me Myself"]\n'})
        self.assertEqual(self.who("", "Me Myself")["role"], "You · edits the Greek")
        self.do(PE.save, name="Ann Lee", email="ann@example.org", works="word", **{"as": "both"})
        t = (r / "project.yaml").read_text()
        self.assertIn("left-editor: Me Myself, Ann Lee\n", t)
        self.assertIn('right-editor: "By hand"\n', t)
        self.assertIn("people:   # who\n", t)
        self.assertIn("\ntext: text\n", t)
        self.assertEqual(self.who("", "Ann Lee")["role"], "Edits the Greek · translator")
        self.do(PE.remove, name="Ann Lee")
        self.assertIn("left-editor: Me Myself\n", (r / "project.yaml").read_text())

    def test_saving_one_field_keeps_the_custom_ones(self):
        r = self.paper(git=False)
        self.assertTrue(VM.save_chapter(r, "paper", {"sig": VM.read_chapter(r, "paper")["sig"], "fields": {"status": "done"}})["ok"])
        self.assertIn("word-goal: 500", (r / "paper.md").read_text())


if __name__ == "__main__":
    unittest.main()
