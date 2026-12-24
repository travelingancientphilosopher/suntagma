import unittest

from helpers import APP  # noqa: F401
import anchors as AN
import reviewunits as RU

PARA = "Plato’s *Republic* is *the* founding text of political philosophy, and it shaped the later tradition for centuries.[^n]"


class Anchors(unittest.TestCase):
    def test_finds_through_markup_and_quotes(self):
        self.assertIsNotNone(AN.find(PARA, "Plato's Republic is the founding text"))
        self.assertIsNotNone(AN.find(PARA, "the later tradition for centuries..."))
        self.assertIsNone(AN.find(PARA, "the earlier tradition"))

    def test_a_phrase_containing_a_citation_is_still_found(self):
        # the page draws "(Marchand 1994)"; the file only has [@marchand1994]
        body = "Recently both [@marchand1994] and Vogel [@vogel2024] have shown that even the early texts agree."
        self.assertIsNotNone(AN.find(body, "both Marchand (1994) and Vogel (2024) have shown that even"))
        # ... and an edit elsewhere in the paragraph does not rewrite its anchor
        self.assertIsNone(AN.moved_anchor(body, body + " More.", "both Marchand (1994) and Vogel (2024) have shown that even"))

    def test_last_word(self):
        self.assertEqual(AN.last_word(PARA), "centuries")
        self.assertEqual(AN.last_word("Ends with a note.[^a] "), "note")
        self.assertEqual(AN.last_word("   "), "")

    def test_anchor_follows_a_word_replaced_inside_it(self):
        old = "He wrote about the founding text of political philosophy in his youth."
        new = "He wrote about the founding work of political philosophy in his youth."
        self.assertEqual(AN.moved_anchor(old, new, "the founding text of political philosophy"), "the founding work of political philosophy")

    def test_anchor_unchanged_when_still_found_or_never_found(self):
        old = "He wrote about the founding text of political philosophy in his youth."
        self.assertIsNone(AN.moved_anchor(old, old + " More.", "founding text"))
        self.assertIsNone(AN.moved_anchor(old, "Quite different.", "words that were never there"))

    def test_deleted_anchor_goes_to_the_last_word(self):
        old = "Alpha beta gamma delta epsilon. Zeta eta theta."
        new = "Alpha beta zeta eta theta."
        self.assertEqual(AN.moved_anchor(old, new, "gamma delta epsilon"), "theta")

    def test_follow_edit_updates_the_comment_after_the_paragraph(self):
        raw = ('Alpha beta gamma delta epsilon.\n\n<!-- REVIEW anchored to: "gamma delta"\n- **A** (2026-01-01T00:00:00Z): Why?\n-->\n\nNext paragraph.\n')
        B = RU.parse_blocks(raw)
        old = B[0].body
        B[0] = RU.Block("Alpha beta gamma sigma epsilon.", B[0].tail)
        done = AN.follow_edit(B, 0, old, B[0].body)
        self.assertEqual(done, [("gamma delta", "gamma sigma")])
        self.assertIn('anchored to: "gamma sigma"', B[1].body)
        self.assertTrue(B[1].body.endswith("-->"))

    def test_check_and_fix(self):
        raw = ('A paragraph that was rewritten completely.\n\n<!-- REVIEW anchored to: "the old phrase"\n- **A** (2026-01-01T00:00:00Z): Why?\n-->\n\n'
               '<!-- REVIEW anchored to: "rewritten"\n- **A** (2026-01-01T00:00:00Z): fine\n-->\n')
        found = AN.check(raw)
        self.assertEqual([(f["idx"], f["last"]) for f in found], [(0, "completely")])
        new, old_a, new_a = AN.fix(raw, 0)
        self.assertEqual((old_a, new_a), ("the old phrase", "completely"))
        self.assertEqual(AN.check(new), [])

    def test_resolved_and_footnote_comments_are_not_checked(self):
        raw = ('Some text.\n\n<!-- REVIEW anchored to: "gone"\n- **A** (2026-01-01T00:00:00Z) [RESOLVED]: done\n-->\n\n'
               '<!-- REVIEW on [^n] anchored to: "gone"\n- **A** (2026-01-01T00:00:00Z): x\n-->\n')
        self.assertEqual(AN.check(raw), [])


if __name__ == "__main__":
    unittest.main()


class Occurrence(unittest.TestCase):
    """A comment on the second time a word occurs in its paragraph: `anchored to: "Plethon" (2)`."""
    B = "Gemistos Plethon (ca. 1355). Plethon and Scholarios may be familiar; Plethon’s attacks."

    def test_head_and_counting(self):
        self.assertEqual(AN.HEAD.search('anchored to: "Plethon" (2)').group("a", "n"), ("Plethon", "2"))
        self.assertEqual(AN.HEAD.search('anchored to: "Plethon"').group("a", "n"), ("Plethon", None))
        self.assertEqual(AN.occurrence(self.B, "plethon", self.B.index("Plethon and")), 2)
        self.assertEqual(AN.head_suffix(1), "")
        self.assertEqual(AN.head_suffix(3), " (3)")

    def test_find_picks_the_nth(self):
        first, second = AN.find(self.B, "Plethon"), AN.find(self.B, "Plethon", occ=2)
        self.assertNotEqual(first, second)
        self.assertEqual(AN.find(self.B, "Plethon", occ=9), first)        # gone: the first one, as before

    def test_count_follows_an_edit_before_it(self):
        info = {}
        new = self.B.replace("Gemistos Plethon", "Gemistos")
        self.assertEqual(AN.moved_anchor(self.B, new, "Plethon", info, 2), "Plethon")
        self.assertEqual(info["occ"], 1)
        self.assertIsNone(AN.moved_anchor(self.B, self.B.replace("familiar", "well known"), "Plethon", {}, 2))
