import unittest

from helpers import VolumeCase, FakeS, needs_pandoc3
import reader as RD
import undo as UN


def form(**kw):
    return {k: [str(v)] for k, v in kw.items()}


class ReaderEdits(VolumeCase):
    def setUp(self):
        super().setUp()
        self.v = {"path": str(self.root), "name": "t"}

    def block_index(self, needle):
        import reviewunits as RU
        return next(i for i, b in enumerate(RU.parse_blocks(self.text())) if needle in b.body)

    def test_editing_a_paragraph_moves_its_comment_anchor(self):
        n = self.block_index("first paragraph says")
        got = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(n)]})
        self.assertTrue(got["ok"])
        new = got["body"].replace("something about Plato", "something about Socrates")
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=n, sig=got["sig"], body=new))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["moved"], [{"from": "something about Plato", "to": "something about Socrates"}])
        self.assertIn('anchored to: "something about Socrates"', self.text())

    def test_deleting_the_anchored_words_moves_it_to_the_last_word(self):
        n = self.block_index("first paragraph says")
        got = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(n)]})
        new = got["body"].replace(" says something about Plato and the Academy", "")
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=n, sig=got["sig"], body=new))
        self.assertTrue(r["ok"], r)
        self.assertIn('anchored to: "sentences"', self.text())

    def test_rewriting_the_anchored_words_makes_the_anchor_follow(self):
        n = self.block_index("first paragraph says")
        got = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(n)]})
        new = got["body"].replace("says something about Plato and the Academy", "is brief")
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=n, sig=got["sig"], body=new))
        self.assertTrue(r["ok"], r)
        self.assertIn('anchored to: "is brief"', self.text())

    def test_the_edit_can_be_undone(self):
        before = self.text()
        n = self.block_index("first paragraph says")
        got = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(n)]})
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=n, sig=got["sig"], body=got["body"] + " More."))
        self.assertNotEqual(self.text(), before)
        UN.undo(self.root, r["undo"])
        self.assertEqual(self.text(), before)

    def test_stale_edit_is_refused(self):
        n = self.block_index("first paragraph says")
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=n, sig="0" * 32, body="x"))
        self.assertFalse(r["ok"])

    def test_footnote_keeps_its_label(self):
        n = self.block_index("[^n1]:")
        got = RD.block_get(FakeS, self.v, {"chapter": ["01-first"], "n": [str(n)]})
        r = RD.block_save(FakeS, self.v, form(chapter="01-first", n=n, sig=got["sig"], body="No label here."))
        self.assertFalse(r["ok"])

    def test_highlight_from_a_selection(self):
        n = self.block_index("first paragraph says")
        r = RD.highlight_save(FakeS, self.v, form(chapter="01-first", n=n, text="the Academy"))
        self.assertTrue(r["ok"], r)
        self.assertIn("==the Academy==", self.text())

    @needs_pandoc3
    def test_reply_and_resolve(self):
        raw = self.text()
        _, comments = RD.parse_comments(raw)
        c = comments[0]
        r = RD.comment_action(FakeS, self.v, form(chapter="01-first", idx=c["idx"], sig=c["sig"], action="reply", text="The Republic."))
        self.assertTrue(r["ok"], r)
        self.assertIn("The Republic.", self.text())
        r2 = RD.comment_action(FakeS, self.v, form(chapter="01-first", idx=c["idx"], sig=r["sig"], action="resolve"))
        self.assertTrue(r2["ok"], r2)
        self.assertIn("[RESOLVED]", self.text())
        self.assertEqual(self.text().count("[RESOLVED]"), 1)              # the thread's first comment, not the reply
        block = self.text().split("<!-- REVIEW", 1)[1].split("-->", 1)[0]
        self.assertIn("[RESOLVED]", block.split("\n")[1])
        _, cs = RD.parse_comments(self.text())
        self.assertTrue(cs[0]["resolved"])
        r3 = RD.comment_action(FakeS, self.v, form(chapter="01-first", idx=c["idx"], sig=r2["sig"], action="unresolve"))
        self.assertTrue(r3["ok"], r3)
        self.assertNotIn("[RESOLVED]", self.text())

    def test_delete_a_comment_thread_and_undo(self):
        import undo as UN
        before = self.text()
        _, comments = RD.parse_comments(before)
        c = comments[0]
        r = RD.comment_action(FakeS, self.v, form(chapter="01-first", idx=c["idx"], sig=c["sig"], action="delete"))
        self.assertTrue(r["ok"], r)
        t = self.text()
        self.assertNotIn("REVIEW", t)
        self.assertNotIn("\n\n\n", t)
        self.assertIn("It has two sentences.\n\nThe second paragraph", t)
        UN.undo(self.root, r["undo"])
        self.assertEqual(self.text(), before)

    RES = '<!-- REVIEW anchored to: "x"\n- **A** (2026-01-01) [RESOLVED]: done\n    - **B** (2026-01-02): thanks\n-->'
    OPEN = '<!-- REVIEW-AUTHOR anchored to: "x"\n- **A** (2026-01-01): open\n    - **B** (2026-01-02) [RESOLVED]: hm\n-->'

    def test_drop_resolved_leaves_the_rest_as_it_was(self):
        R, O = self.RES, self.OPEN
        ind = "\n".join("    " + ln for ln in R.split("\n"))
        for with_, without in (
                (f"One.\n\n{R}\n\nTwo.\n", "One.\n\nTwo.\n"),
                (f"One.\n\n{R}\n\n{O}\n\n{R}\n\nTwo.\n", f"One.\n\n{O}\n\nTwo.\n"),
                (f"{R}\n\nOne.\n", "One.\n"),                                                 # at the top
                (f"One.\n\n{R}\n", "One.\n"),                                                 # at the end
                (f"One.\n{R}\n\nTwo.\n", "One.\n\nTwo.\n"),                                  # no blank line above
                (f"::: {{#1}}\nOne.\n\n{R}\n:::\n\n::: {{#2}}\nTwo.\n:::\n", "::: {#1}\nOne.\n:::\n\n::: {#2}\nTwo.\n:::\n"),
                (f"One.\n\n{R}\n\n::: {{#refs}}\n:::\n", "One.\n\n::: {#refs}\n:::\n"),     # an opening fence keeps its blank line
                (f"[^1]: Note.\n\n{ind}\n\n    More.\n\n[^2]: B.\n", "[^1]: Note.\n\n    More.\n\n[^2]: B.\n"),
                (f"One.\n\n{O}\n", f"One.\n\n{O}\n")):
            self.assertEqual(RD.drop_resolved(with_)[0], without)

    def test_remove_all_resolved_and_undo(self):
        p = self.root / "chapters" / "01-first.md"
        p.write_text(self.text() + "\n" + self.RES + "\n\n" + self.RES + "\n", encoding="utf-8")
        before = self.text()
        C = lambda **kw: RD.comment_action(FakeS, self.v, form(chapter="01-first", action="purge", **kw))      # noqa: E731
        c = C(dry="1")
        self.assertEqual((c["n"], self.text()), (2, before))                       # counting writes nothing
        self.assertFalse(C(sig="old")["ok"])
        self.assertEqual(self.text(), before)
        r = C(sig=c["sig"])
        self.assertEqual((r["ok"], r["n"]), (True, 2))
        self.assertNotIn("[RESOLVED]", self.text())
        self.assertIn("Which dialogue do you mean?", self.text())
        self.assertEqual(C(dry="1")["n"], 0)
        self.assertTrue(UN.undo(self.root, r["undo"])[0])
        self.assertEqual(self.text(), before)

    def test_delete_with_a_stale_sig_is_refused(self):
        r = RD.comment_action(FakeS, self.v, form(chapter="01-first", idx=0, sig="0" * 32, action="delete"))
        self.assertFalse(r["ok"])
        self.assertIn("REVIEW", self.text())


if __name__ == "__main__":
    unittest.main()


class ListsInComments(unittest.TestCase):
    def test_list_lines_under_a_sentence_become_a_list(self):
        t = RD._lists_apart("Intro sentence:\n- one\n- two\n\nAfter.\n* a\n* b\n1. x")
        self.assertEqual(t, "Intro sentence:\n\n- one\n- two\n\nAfter.\n\n* a\n* b\n1. x")

    def test_plain_text_is_left_alone(self):
        s = "One line.\nSecond line, not a list - really."
        self.assertEqual(RD._lists_apart(s), s)
