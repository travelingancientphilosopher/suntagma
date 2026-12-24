import unittest

from helpers import APP  # noqa: F401  (puts app/ on the path)
import blockmerge as BM


BASE = "First paragraph here.\n\nSecond paragraph, with two sentences. The second one is here.\n\nThird paragraph.\n"


class Merge(unittest.TestCase):
    def test_different_paragraphs(self):
        a = BASE.replace("First paragraph here.", "First paragraph, changed by me.")
        b = BASE.replace("Third paragraph.", "Third paragraph, changed by them.")
        text, n = BM.merge3(BASE, a, b)
        self.assertEqual(n, 0)
        self.assertIn("changed by me", text)
        self.assertIn("changed by them", text)

    def test_same_paragraph_different_sentences(self):
        a = BASE.replace("two sentences.", "two lovely sentences.")
        b = BASE.replace("The second one is here.", "The second one is there.")
        text, n = BM.merge3(BASE, a, b)
        self.assertEqual(n, 0)
        self.assertIn("two lovely sentences. The second one is there.", text)

    def test_same_word_conflicts(self):
        a = BASE.replace("Third paragraph.", "Third paragraph, mine.")
        b = BASE.replace("Third paragraph.", "Third paragraph, theirs.")
        text, n = BM.merge3(BASE, a, b)
        self.assertEqual(n, 1)
        self.assertIn("<<<<<<< yours", text)
        self.assertIn(">>>>>>> others", text)
        self.assertIn("Third paragraph, mine.", text)
        self.assertIn("Third paragraph, theirs.", text)

    def test_labels_for_a_rebase(self):
        a = BASE.replace("Third paragraph.", "Third A.")
        b = BASE.replace("Third paragraph.", "Third B.")
        text, n = BM.merge3(BASE, a, b, ("others", "yours"))
        self.assertTrue(text.index("<<<<<<< others") < text.index(">>>>>>> yours"))

    def test_edit_against_delete_conflicts(self):
        a = BASE.replace("Third paragraph.", "Third paragraph, edited.")
        b = BASE.replace("\n\nThird paragraph.\n", "\n")
        _, n = BM.merge3(BASE, a, b)
        self.assertEqual(n, 1)

    def test_identical_insertions_once(self):
        a = BASE + "\nA new closing paragraph.\n"
        text, n = BM.merge3(BASE, a, a)
        self.assertEqual((n, text.count("A new closing paragraph.")), (0, 1))

    def test_both_replies_to_one_comment_are_kept(self):
        c = '<!-- REVIEW anchored to: "x"\n- **Anna** (2026-01-01T10:00:00Z): A question?\n-->'
        base = f"Text.\n\n{c}\n"
        a = base.replace("-->", "    - **Jon** (2026-01-02T10:00:00Z): Reply one.\n-->")
        b = base.replace("-->", "    - **Wen** (2026-01-02T11:00:00Z): Reply two.\n-->")
        text, n = BM.merge3(base, a, b)
        self.assertEqual(n, 0)
        self.assertLess(text.index("Reply one."), text.index("Reply two."))

    def test_resolving_while_other_replies(self):
        c = '<!-- REVIEW anchored to: "x"\n- **Anna** (2026-01-01T10:00:00Z): A question?\n-->'
        base = f"Text.\n\n{c}\n"
        a = base.replace("(2026-01-01T10:00:00Z):", "(2026-01-01T10:00:00Z) [RESOLVED]:")
        b = base.replace("-->", "    - **Wen** (2026-01-02T11:00:00Z): Reply.\n-->")
        text, n = BM.merge3(base, a, b)
        self.assertEqual(n, 0)
        self.assertIn("[RESOLVED]", text)
        self.assertIn("Reply.", text)


if __name__ == "__main__":
    unittest.main()
