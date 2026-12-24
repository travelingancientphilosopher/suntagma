import unittest

from helpers import VolumeCase, FakeS
import issues as IS
import undo as UN


def form(**kw):
    return {k: [str(v)] for k, v in kw.items()}


class Issues(VolumeCase):
    def setUp(self):
        super().setUp()
        self.v = {"path": str(self.root), "name": "t"}

    def act(self, cid="02-second", **kw):
        return IS.act(FakeS, self.v, form(chapter=cid, **kw))

    def test_collect(self):
        c = IS.collect(self.root, "02-second")
        self.assertEqual((len(c["highlights"]), len(c["todos"]), len(c["comments"])), (1, 1, 0))
        self.assertEqual(len(IS.collect(self.root, "01-first")["comments"]), 1)

    def test_add_todo_goes_after_the_front_matter(self):
        r = self.act(action="todo_add", text="Check the Greek")
        self.assertTrue(r["ok"], r)
        t = self.text("02-second")
        self.assertTrue(t.index("TODO: Check the Greek") > t.index("status: stub\n---"))
        self.assertTrue(UN.recent(self.root))

    def test_resolve_highlight_keeps_the_text(self):
        h = IS.collect(self.root, "02-second")["highlights"][0]
        r = self.act(action="hl_resolve", n=h["n"], k=h["k"], sig=h["sig"])
        self.assertTrue(r["ok"], r)
        self.assertIn("a highlighted phrase inside", self.text("02-second"))
        self.assertNotIn("==", self.text("02-second"))

    def test_stale_sig_is_refused(self):
        h = IS.collect(self.root, "02-second")["highlights"][0]
        r = self.act(action="hl_resolve", n=h["n"], k=h["k"], sig="0" * 32)
        self.assertFalse(r["ok"])
        self.assertIn("==", self.text("02-second"))

    def test_todo_done_removes_a_todo_paragraph(self):
        t = IS.collect(self.root, "02-second")["todos"][0]
        self.assertTrue(t["whole"])
        r = self.act(action="todo_done", n=t["n"], k=t["k"], sig=t["sig"])
        self.assertTrue(r["ok"], r)
        self.assertNotIn("TODO", self.text("02-second"))

    def test_highlight_to_comment(self):
        h = IS.collect(self.root, "02-second")["highlights"][0]
        r = self.act(action="hl_comment", n=h["n"], k=h["k"], sig=h["sig"], text="Please expand.")
        self.assertTrue(r["ok"], r)
        self.assertIn('<!-- REVIEW anchored to: "highlighted phrase"', self.text("02-second"))

    def test_define_and_remove_a_missing_note(self):
        self.ch().write_text(self.text().replace("Lyceum closed.", "Lyceum closed.[^late]"), encoding="utf-8")
        ck = next(x for x in IS.collect(self.root, "01-first")["checks"] if x["kind"] == "note_missing")
        r = self.act("01-first", action="fn_define", n=ck["n"], sig=ck["sig"], key="late", text="Added later.")
        self.assertTrue(r["ok"], r)
        self.assertIn("[^late]: Added later.", self.text())
        self.assertEqual([x for x in IS.collect(self.root, "01-first")["checks"] if x["kind"] == "note_missing"], [])
        # and taking the mark out instead
        self.ch().write_text(self.text().replace("Lyceum closed.", "Lyceum closed.[^gone]"), encoding="utf-8")
        ck = next(x for x in IS.collect(self.root, "01-first")["checks"] if x["kind"] == "note_missing")
        r = self.act("01-first", action="fn_remove", n=ck["n"], sig=ck["sig"], key="gone")
        self.assertTrue(r["ok"], r)
        self.assertNotIn("[^gone]", self.text())
        self.assertIn("Lyceum closed.[^late]\n", self.text())

    def test_a_note_is_written_after_the_comments_of_its_paragraph(self):
        raw = self.text().replace("two sentences.", "two sentences.[^k]")
        self.ch().write_text(raw, encoding="utf-8")
        ck = next(x for x in IS.collect(self.root, "01-first")["checks"] if x["kind"] == "note_missing")
        self.act("01-first", action="fn_define", n=ck["n"], sig=ck["sig"], key="k", text="Note.")
        t = self.text()
        self.assertTrue(t.index("-->") < t.index("[^k]: Note."))

    def test_anchor_fix_and_undo(self):
        raw = self.text().replace("says something about Plato and", "says something else and")
        self.ch().write_text(raw, encoding="utf-8")
        ck = next(x for x in IS.collect(self.root, "01-first")["checks"] if x["kind"] == "anchor")
        r = self.act("01-first", action="anchor_fix", idx=ck["idx"], sig=ck["sig"])
        self.assertTrue(r["ok"], r)
        self.assertIn('anchored to: "sentences"', self.text())
        self.assertEqual([x for x in IS.collect(self.root, "01-first")["checks"] if x["kind"] == "anchor"], [])
        ok, _ = UN.undo(self.root, r["undo"])
        self.assertTrue(ok)
        self.assertEqual(self.text(), raw)

    def test_unknown_action(self):
        h = IS.collect(self.root, "02-second")["highlights"][0]
        self.assertFalse(self.act(action="bogus", n=h["n"], k=h["k"], sig=h["sig"])["ok"])


class IssuesGit(VolumeCase):
    git = True

    def test_commit_option(self):
        import subprocess
        v = {"path": str(self.root), "name": "t"}
        r = IS.act(FakeS, v, form(chapter="02-second", action="todo_add", text="Later", commit="1"))
        self.assertTrue(r["ok"] and r.get("commit"), r)
        out = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=self.root, capture_output=True, text=True).stdout
        self.assertIn("TODO added", out)


if __name__ == "__main__":
    unittest.main()
