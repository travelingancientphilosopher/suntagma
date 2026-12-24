import unittest

from helpers import APP  # noqa: F401
import reviewunits as RU

BEFORE = """First paragraph about Plato and Aristotle.

Second paragraph that will change a little.

[^a]: A footnote.

Last paragraph stays.
"""
AFTER = """First paragraph about Plato and Proclus.

Second paragraph that will change a lot, in fact.

[^a]: A footnote, revised.

A brand new paragraph.

Last paragraph stays.
"""


class Units(unittest.TestCase):
    def test_blocks_round_trip(self):
        for t in (BEFORE, AFTER, "", "no newline at end", "<!-- REVIEW\n\nblank inside\n-->\n\nText.\n"):
            self.assertEqual("".join(b.body + b.tail for b in RU.parse_blocks(t)), t)

    def test_classes(self):
        self.assertEqual(RU._cls("<!-- REVIEW anchored to: \"x\"\n-->"), "comment")
        self.assertEqual(RU._cls("<!-- some other note -->"), "flag")
        self.assertEqual(RU._cls("[^a]: note"), "footnote")
        self.assertEqual(RU._cls("## Heading"), "heading")
        self.assertEqual(RU._cls("---\ntitle: x\n---"), "heading")
        self.assertEqual(RU._cls("Plain."), "text")

    def test_accept_all_gives_the_new_text_and_reject_all_the_old(self):
        P = RU.plan(BEFORE, AFTER)
        self.assertTrue(P.units)
        self.assertEqual(RU.compose(P, {u.id: True for u in P.units}), AFTER)
        self.assertEqual(RU.compose(P, {u.id: False for u in P.units}), BEFORE)

    def test_one_change_at_a_time(self):
        P = RU.plan(BEFORE, AFTER)
        first = P.units[0]
        out = RU.compose(P, {u.id: (u.id == first.id) for u in P.units})
        self.assertIn("Proclus", out)
        self.assertNotIn("a lot", out)

    def test_a_text_override_replaces_the_proposal(self):
        P = RU.plan(BEFORE, AFTER)
        u = next(x for x in P.units if x.kind == "insert")
        out = RU.compose(P, {x.id: True for x in P.units}, {u.id: "Written by the editor."})
        self.assertIn("Written by the editor.", out)
        self.assertNotIn("A brand new paragraph.", out)

    def test_an_escape_or_a_dash_is_never_cut_in_two(self):
        before = 'He said \\"no.\\" \\"Yes,\\" I replied, pages 4-6 of the book.\n'
        after = 'He said "no." "Yes," I replied, pages 4--6 of the book.\n'
        P = RU.plan(before, after)
        for u in P.units:
            self.assertFalse(u.old.endswith("\\"), u.old)          # a lone backslash prints a line break
        self.assertTrue(any(u.old == "-" and u.new == "--" for u in P.units), [(u.old, u.new) for u in P.units])
        self.assertEqual(RU.compose(P, {u.id: True for u in P.units}), after)
        self.assertEqual(RU.compose(P, {u.id: False for u in P.units}), before)

    def test_a_note_in_a_rewritten_paragraph_is_printed_once(self):
        import re
        from pathlib import Path
        import reader as RD
        before = "Quite another sentence altogether, short.[^1]\n\n[^1]: The note.\n"
        after = "This paragraph was written again from the beginning to the end.[^1]\n\n[^1]: The note.\n"
        md, _ = RD.marked_texts(RU.plan(before, after), Path("."), None, False, True)
        self.assertEqual(len(re.findall(r"\[\^1\](?!:)", md)), 1, md)   # pandoc would print the note twice


if __name__ == "__main__":
    unittest.main()
