"""The workspace window: a paper's outline, and the stage names the Overview shows."""
import shutil
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import overview as OV
import shell as SH


class Outline(unittest.TestCase):
    def test_paper_headings_and_ids(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "project.yaml").write_text("type: paper\nchapters: .\n", encoding="utf-8")
        (root / "paper.md").write_text("---\ntitle: X\n---\n\n# Plato's *Readers*\n\ntext\n\n<!-- REVIEW\n# not a heading\n-->\n\n"
                                       "## Plotinus {#plot}\n\n#### too deep\n\n# Bibliography {.unnumbered}\n", encoding="utf-8")
        self.assertEqual(SH._outline(root), [{"level": 1, "title": "Plato's Readers", "id": "platos-readers"},
                                             {"level": 2, "title": "Plotinus", "id": "plot"},
                                             {"level": 1, "title": "Bibliography", "id": "bibliography"}])

    def test_stage_labels(self):
        self.assertEqual(OV.stage("author-review")[0], "With author")
        self.assertEqual(OV.stage(None)[0], "Not started")
        self.assertEqual(OV.stage("odd-value")[0], "Odd value")


class OpenComments(unittest.TestCase):
    def test_resolved_threads_are_not_counted(self):
        import issues as IS
        p = Path(tempfile.mkdtemp()) / "c.md"
        self.addCleanup(shutil.rmtree, p.parent, ignore_errors=True)
        t = '<!-- REVIEW anchored to: "x"\n- **A** (2026-12-01){}: one\n-->\n\n'
        p.write_text("x\n\n" + t.format("") + t.format(" [RESOLVED]"), encoding="utf-8")
        self.assertEqual(IS.open_threads(p), 1)
        p.write_text("no comments", encoding="utf-8")
        self.assertEqual(IS.open_threads(p), 0)
        self.assertEqual(IS.open_threads(p.parent / "gone.md"), 0)


class CommentsPage(unittest.TestCase):
    """The sidebar's Comments: one list for every kind of project."""
    CM = '<!-- REVIEW anchored to: "%s"\n- **A** (2026-12-01): one\n-->\n\n'

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        from helpers import FakeS
        self.S = FakeS

    def test_a_comment_in_a_translation_names_its_section(self):
        import issues as IS
        r = self.root
        (r / "text").mkdir()
        (r / "project.yaml").write_text("type: facing\nleft: grc\nright: en\n", encoding="utf-8")
        (r / "contents.yaml").write_text("- facing: text/01-a\n", encoding="utf-8")
        cm = self.CM
        (r / "text/01-a.grc.md").write_text("::: {#1}\n## Alpha\n\nlogos\n\n" + cm % "logos" + ":::\n\n::: {#2}\nnous\n\n" + cm % "nous" + ":::\n", encoding="utf-8")
        (r / "text/01-a.en.md").write_text("::: {#1}\n## On reason\n\nreason\n:::\n\n::: {#2}\nmind\n\n" + cm % "mind" + ":::\n", encoding="utf-8")
        got = [(c["side"], c["sec"], c["sec_title"]) for c in IS.part_comments(r, "01-a")]
        self.assertEqual(got, [("left", "1", "On reason"), ("left", "2", ""), ("right", "2", "")])

    def test_one_row_for_both(self):
        self.assertIn("row('To do and comments','/todo',", SH.PAGE)
        self.assertNotIn("row('Comments'", SH.PAGE)
        self.assertNotIn("Open items", SH.PAGE)


if __name__ == "__main__":
    unittest.main()
