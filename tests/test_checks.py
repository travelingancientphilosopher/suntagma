import unittest

from helpers import VolumeCase
import checks as CK


def kinds(items):
    return sorted(x["kind"] for x in items)


class Checks(VolumeCase):
    def test_a_clean_chapter(self):
        self.assertEqual(CK.run_chapter(self.root, "01-first", keys=CK.bib_keys(self.root)), [])

    def test_missing_note(self):
        self.ch().write_text(self.text().replace("Lyceum closed.", "Lyceum closed.[^ph-bg]"), encoding="utf-8")
        found = CK.run_chapter(self.root, "01-first")
        self.assertEqual(kinds(found), ["note_missing"])
        self.assertEqual(found[0]["key"], "ph-bg")

    def test_unused_and_duplicate_notes(self):
        self.ch().write_text(self.text() + "\n[^extra]: Nobody refers to me.\n\n[^n1]: A second n1.\n", encoding="utf-8")
        self.assertEqual(kinds(CK.run_chapter(self.root, "01-first")), ["note_twice", "note_unused"])

    def test_missing_citation_key(self):
        self.ch().write_text(self.text().replace("[@plato2000]", "[@plato2000; @nobody1999, p. 4]"), encoding="utf-8")
        found = CK.run_chapter(self.root, "01-first", keys=CK.bib_keys(self.root))
        self.assertEqual([(x["kind"], x["key"]) for x in found], [("cite_missing", "nobody1999")])

    def test_notes_without_blank_lines_between_them(self):
        t = self.text().replace("Lyceum closed.", "Lyceum closed.[^b][^c]").replace("[^n1]: A note on the Academy [@plato2000].", "[^n1]: A note on the Academy [@plato2000].\n[^b]: Second.\n[^c]: Third.")
        self.ch().write_text(t, encoding="utf-8")
        self.assertEqual(CK.run_chapter(self.root, "01-first", keys=CK.bib_keys(self.root)), [])

    def test_escaped_brackets_and_at_signs_are_not_citations(self):
        self.ch().write_text(self.text().replace("two sentences.", "two sentences. ==\\[other refs; \\@Tomas, any ideas?\\]=="), encoding="utf-8")
        self.assertEqual(CK.run_chapter(self.root, "01-first", keys=CK.bib_keys(self.root)), [])

    def test_open_highlight(self):
        self.ch().write_text(self.text().replace("second paragraph is longer", "==second paragraph is longer"), encoding="utf-8")
        self.assertEqual(kinds(CK.run_chapter(self.root, "01-first")), ["highlight_open"])

    def test_comments_and_code_are_not_read_as_text(self):
        extra = "\n<!-- REVIEW anchored to: \"Plato\"\n- **A** (2026-01-01T00:00:00Z): see [^zzz]\n-->\n\n```\n[^notanote] and [@nokey]\n```\n"
        self.ch().write_text(self.text() + extra, encoding="utf-8")
        self.assertEqual(CK.run_chapter(self.root, "01-first", keys=CK.bib_keys(self.root)), [])

    def test_unclosed_front_matter(self):
        self.ch().write_text(self.text().replace("status: in-progress\n---\n", "status: in-progress\n"), encoding="utf-8")
        self.assertIn("frontmatter", kinds(CK.run_chapter(self.root, "01-first")))

    def test_conflict_marks_and_orphaned_anchor(self):
        raw = self.text().replace("something about Plato", "something about the Academy")
        raw = raw.replace("The second paragraph is longer.", "<<<<<<< yours\n\nA.\n\n=======\n\nB.\n\n>>>>>>> others\n\nThe second paragraph is longer.")
        self.ch().write_text(raw, encoding="utf-8")
        got = kinds(CK.run_chapter(self.root, "01-first"))
        self.assertIn("conflict", got)

    def test_summary_only_lists_chapters_with_problems(self):
        self.ch("02-second").write_text(self.text("02-second") + "\nOops.[^missing]\n", encoding="utf-8")
        self.assertEqual(CK.summary(self.root), {"02-second": 1})


if __name__ == "__main__":
    unittest.main()


class DuplicateComments(unittest.TestCase):
    A = ('<!-- REVIEW anchored to: "x y"\n- **Jo** (2026-11-23T13:09:00Z): General critique of this section:\n\nPerhaps I am focusing too much on one audience: should we address the generic people?\n* In any case, shorten it.\n-->')
    B = ('<!-- REVIEW anchored to: "x y"\n- **Jo** (2026-11-23T13:09:00Z): General critique of this section:Perhaps I am focusing too much on one audience: should we address the generic people? In any case, shorten it.\n-->')

    def test_the_copy_with_less_layout_is_flagged(self):
        raw = f"A paragraph x y z.\n\n{self.A}\n\nNext.\n\n{self.B}\n"
        d = CK.duplicate_comments(raw)
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]["idx"], 1)               # B has fewer line breaks
        self.assertEqual(d[0]["keep"], 0)

    def test_different_comments_are_not_flagged(self):
        other = self.B.replace("Perhaps I am focusing too much on one audience: should we address the generic people? In any case, shorten it.", "Please check the dates of the Lyceum closing in the second paragraph, they look wrong.")
        self.assertEqual(CK.duplicate_comments(f"P.\n\n{self.A}\n\n{other}\n"), [])

    def test_other_authors_are_not_flagged(self):
        self.assertEqual(CK.duplicate_comments(f"P.\n\n{self.A}\n\n{self.B.replace('Jo', 'Al')}\n"), [])
