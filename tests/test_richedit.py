"""The visual paragraph editor: its Markdown conversion (run under Node), and the server side that saves its notes."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import VolumeCase, FakeS
import reader as RD
import richapi as RA
import reviewunits as RU

HERE = Path(__file__).resolve().parent


def form(**kw):
    return {k: [v if isinstance(v, str) else str(v)] for k, v in kw.items()}


@unittest.skipUnless(shutil.which("node"), "needs Node to run richedit.js")
class Conversion(unittest.TestCase):
    def test_markdown_round_trip(self):
        r = subprocess.run(["node", str(HERE / "richedit.test.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class Notes(VolumeCase):
    def setUp(self):
        super().setUp()
        self.v = {"path": str(self.root), "name": "t"}
        self.n = next(i for i, b in enumerate(RU.parse_blocks(self.text())) if "first paragraph says" in b.body)

    def get(self):
        return RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(self.n)]})

    def save(self, body, notes, got=None):
        got = got or self.get()
        nsig = {k: x["sig"] for k, x in got["notes"].items()}
        return RD.block_save(FakeS, self.v, form(chapter="01-first", n=self.n, sig=got["sig"], body=body,
                                                 notes=json.dumps(notes), nsig=json.dumps(nsig)))

    def test_get_gives_notes_names_and_keys(self):
        g = self.get()
        self.assertEqual(list(g["notes"]), ["n1"])
        self.assertEqual(g["notes"]["n1"]["md"], "A note on the Academy [@plato2000].")
        self.assertEqual(g["keys"], ["n1"])
        self.assertEqual(RA.labels_for(self.root, ["plato2000", "nope"]), {"plato2000": "Plato 2000"})

    def test_edit_an_existing_note(self):
        g = self.get()
        r = self.save(g["body"], {"edited": {"n1": "A better note [@plato2000, 3]."}})
        self.assertTrue(r["ok"], r)
        self.assertIn("[^n1]: A better note [@plato2000, 3].", self.text())
        self.assertNotIn("A note on the Academy", self.text())

    def test_add_a_note_after_the_paragraph_and_its_comment(self):
        g = self.get()
        body = g["body"].replace("two sentences.", "two sentences.[^n2]")
        r = self.save(body, {"added": [{"key": "n2", "md": "New *note*."}]})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["notes_added"], ["n2"])
        t = self.text()
        self.assertLess(t.index("Which dialogue"), t.index("[^n2]: New *note*."))
        self.assertLess(t.index("[^n2]: New *note*."), t.index("The second paragraph"))
        self.assertEqual(RU.parse_blocks(t)[self.n + 2].body, "[^n2]: New *note*.")

    def test_drop_a_note_whose_mark_was_taken_out(self):
        g = self.get()
        body = g["body"].replace("[^n1]", "")
        r = self.save(body, {"dropped": ["n1"]})
        self.assertTrue(r["ok"], r)
        self.assertNotIn("[^n1]", self.text())
        self.assertNotIn("A note on the Academy", self.text())

    def test_a_note_still_used_elsewhere_is_not_dropped(self):
        g = self.get()
        r = self.save(g["body"].replace("[^n1]", ""), {"dropped": ["n1"]})
        self.assertTrue(r["ok"])
        # n1 was only used here; now try a key used in another paragraph
        t = self.text().replace("The second paragraph is longer.", "The second paragraph is longer.[^n9]") + "\n[^n9]: Nine.\n"
        (self.root / "chapters" / "01-first.md").write_text(t, encoding="utf-8")
        n = next(i for i, b in enumerate(RU.parse_blocks(t)) if "first paragraph says" in b.body)
        g = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(n)]})
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=n, sig=g["sig"], body=g["body"] + " x", notes=json.dumps({"dropped": ["n9"]}), nsig="{}"))
        self.assertTrue(r["ok"])
        self.assertIn("[^n9]: Nine.", self.text())

    def test_stale_note_is_refused(self):
        g = self.get()
        (self.root / "chapters" / "01-first.md").write_text(self.text().replace("A note on the Academy", "Changed elsewhere"), encoding="utf-8")
        g2 = self.get()
        g2["notes"]["n1"]["sig"] = g["notes"]["n1"]["sig"]
        r = self.save(g2["body"], {"edited": {"n1": "mine"}}, g2)
        self.assertFalse(r["ok"])
        self.assertIn("Changed elsewhere", self.text())

    def test_one_undo_takes_back_paragraph_and_notes(self):
        import undo as UN
        before = self.text()
        g = self.get()
        r = self.save(g["body"].replace("two sentences.", "two sentences.[^n2]"), {"added": [{"key": "n2", "md": "x"}], "edited": {"n1": "y"}})
        self.assertTrue(r["ok"])
        UN.undo(self.root, r["undo"])
        self.assertEqual(self.text(), before)

    def test_notes_sharing_one_block_are_edited_separately(self):
        t = self.text().replace("[^n1]: A note on the Academy [@plato2000].", "[^n1]: First note.\n[^n3]: Third note.").replace("Academy.[^n1]", "Academy.[^n1][^n3]")
        (self.root / "chapters" / "01-first.md").write_text(t, encoding="utf-8")
        n = next(i for i, b in enumerate(RU.parse_blocks(t)) if "first paragraph says" in b.body)
        g = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(n)]})
        body = g["body"]
        nsig = {k: x["sig"] for k, x in g["notes"].items()}
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=n, sig=g["sig"], body=body,
                                              notes=json.dumps({"edited": {"n1": "One!", "n3": "Three!"}}), nsig=json.dumps(nsig)))
        self.assertTrue(r["ok"], r)
        self.assertIn("[^n1]: One!\n[^n3]: Three!", self.text())

    def test_cite_search(self):
        hits = RA.cite_search(self.root, "plat")
        self.assertEqual([h["key"] for h in hits], ["plato2000"])
        self.assertEqual(RA.cite_search(self.root, "zzz"), [])


if __name__ == "__main__":
    unittest.main()


class OneNoteOfSeveral(VolumeCase):
    def setUp(self):
        super().setUp()
        t = self.text().replace("[^n1]: A note on the Academy [@plato2000].", "[^n1]: First note.\n[^n3]: Third note.")
        self.ch().write_text(t, encoding="utf-8")
        self.v = {"path": str(self.root), "name": "t"}
        self.n = next(i for i, b in enumerate(RU.parse_blocks(t)) if b.body.startswith("[^n1]:"))

    def test_get_gives_only_that_note(self):
        g = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(self.n)], "key": ["n3"]})
        self.assertEqual((g["ok"], g["body"]), (True, "Third note."))

    def test_save_changes_only_that_note(self):
        g = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(self.n)], "key": ["n3"]})
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=self.n, key="n3", sig=g["sig"], body="Third, *revised*."))
        self.assertTrue(r["ok"], r)
        self.assertIn("[^n1]: First note.\n[^n3]: Third, *revised*.", self.text())

    def test_marks_are_placed_for_each_note(self):
        marked = RD._mark_blocks(self.text())
        self.assertIn('data-k="n1"', marked)
        self.assertIn('data-k="n3"', marked)
