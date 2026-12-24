"""An edit from a returned file can be left for later: it goes into the chapter as a CriticMarkup suggestion, signed by
whoever sent the file back, and accepting or rejecting it there gives exactly their text or yours."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import critic as CR  # noqa: E402
import imports as IM  # noqa: E402
import reviewunits as RU  # noqa: E402

BEFORE = ("By fideism I mean, roughly, the view that faith is sufficient guides to flourishing.\n\n"
          "In this context, the philosophers is depicted as two sorts.[^1]\n\n"
          "[^1]: See hermetic sources.\n")
AFTER = ("By fideism I mean, roughly, the view that faith is a sufficient guide to flourishing.\n\n"
         "In this context, the philosophers are depicted as two sorts.[^1]\n\n"
         "[^1]: See Hermetic sources.\n")


class Later(unittest.TestCase):
    def setUp(self):
        self.P = RU.plan(BEFORE, AFTER)
        self.edits = [u for u in self.P.units if u.kind == "edit"]

    def compose(self, later_ids, accept_rest=True):
        accept, override = {}, {}
        for u in self.P.units:
            if u.id in later_ids:
                override[u.id] = CR.markup(u.old, u.new, "Daniel Ostrander", "2026-12-02")
                accept[u.id] = True
            else:
                accept[u.id] = accept_rest
        return RU.compose(self.P, accept, override)

    def test_every_edit_here_can_wait(self):
        self.assertGreaterEqual(len(self.edits), 3)
        self.assertTrue(all(IM.can_later(u) for u in self.edits))

    def test_all_left_for_later_reads_back_as_signed_suggestions(self):
        text = self.compose({u.id for u in self.edits})
        sugs = CR.suggestions(text)
        self.assertEqual(len(sugs), len(self.edits))
        self.assertTrue(all(s["author"] == "Daniel Ostrander" and s["date"] == "2026-12-02" for s in sugs))
        self.assertIn("{~~is~>are~~}{>>@Daniel Ostrander 2026-12-02<<}", text)
        self.assertIn("[^1]: See {~~hermetic~>Hermetic~~}", text)
        self.assertEqual(CR.decide_all(text, True), AFTER)
        self.assertEqual(CR.decide_all(text, False), BEFORE)

    def test_one_for_later_the_others_accepted(self):
        one = next(u for u in self.edits if u.old.strip() == "is")
        text = self.compose({one.id})
        self.assertIn("a sufficient guide", text)
        self.assertIn("Hermetic", text)
        self.assertEqual(len(CR.suggestions(text)), 1)
        self.assertEqual(CR.decide_all(text, True), AFTER)

    def test_markup_in_the_words_cannot_wait(self):
        self.assertFalse(CR.can_markup("a {++b++}", "c"))
        u = RU.Unit("x", "edit", "text", "", "old ~> new", "new")
        self.assertFalse(IM.can_later(u))
        self.assertFalse(IM.can_later(RU.Unit("y", "insert", "para", "", "", "A new paragraph.")))


if __name__ == "__main__":
    unittest.main()
