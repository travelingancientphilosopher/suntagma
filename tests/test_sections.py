"""The sections of a facing part for the sidebar: headings, opening words, what is not translated yet."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import sections as SEC

FM = SEC.FM


def rows(left: str, right: str) -> list:
    return SEC.rows(FM.parse_text(left), FM.parse_text(right))


def div(bid: str, text: str) -> str:
    return f"::: {{#{bid}}}\n{text}\n:::\n\n"


class Sections(unittest.TestCase):
    def test_translation_first_then_original(self):
        r = rows(div("1", "## 1. Περὶ πίστεως\n\nΠιστεύομεν.") + div("2", "**Περὶ νοῦ**\n\nΝοῦς."),
                 div("1", "## 1. On *Faith* \\[1\\]\n\nWe believe.") + div("2", ""))
        self.assertEqual((r[0]["t"], r[0]["o"], r[0]["s"], r[0].get("g")), ("On Faith [1]", "Περὶ πίστεως", "right", None))
        self.assertEqual((r[1]["t"], r[1]["s"], r[1]["g"]), ("Περὶ νοῦ", "left", 1))

    def test_heading_translated_but_text_not(self):
        r = rows(div("1", "Α."), div("1", "## 1. On intellect"))
        self.assertEqual((r[0]["t"], r[0]["g"]), ("On intellect", 1))

    def test_no_heading_shows_opening_words(self):
        r = rows(div("184a10", "Ἐπειδὴ τὸ εἰδέναι"), div("184a10", "When the objects of an inquiry[^1] " + "go on " * 30))
        self.assertTrue(r[0]["t"].startswith("When the objects of an inquiry go on") and r[0]["t"].endswith("…"))
        self.assertEqual(r[0]["w"], 1)
        self.assertEqual(rows(div("3", "Λόγος"), "")[0]["t"], "Λόγος")

    def test_headings_between_and_inside_sections(self):
        r = rows("# Α {#b1}\n\n" + div("1.3", "x"), "# Book I {#b1}\n\n" + div("1.3", "**3. On X**\n\ntext\n\n### First\n\ny\n\n#### Second\n\nz"))
        self.assertEqual((r[0]["k"], r[0]["lv"], r[0]["t"]), ("h", 1, "Book I"))
        self.assertEqual((r[1]["t"], r[1]["sub"]), ("On X", [(3, "First", "right"), (4, "Second", "right")]))

    def test_left_untranslated_on_purpose(self):
        self.assertNotIn("g", rows("::: {#1 .untranslated}\nα\n:::\n", "")[0])

    def test_number_only_when_it_is_the_sections(self):
        self.assertEqual(SEC.without_number("80. On X", "80"), "On X")
        self.assertEqual(SEC.without_number("12 Causes", "80"), "12 Causes")
        self.assertEqual(SEC.without_number("300 Spartans", "3"), "300 Spartans")

    def test_route(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "project.yaml").write_text("type: facing\nleft: la\nright: de\n", encoding="utf-8")
        (root / "contents.yaml").write_text("- facing: text/01-a\n", encoding="utf-8")
        (root / "text").mkdir()
        (root / "text/01-a.la.md").write_text(div("1", "Arma"), encoding="utf-8")
        j = SEC.route_get({"path": str(root)}, {"part": ["01-a"]})
        self.assertEqual((j["ok"], j["langs"], len(j["rows"])), (True, {"left": "la", "right": "de"}, 1))
        self.assertEqual(j["sig"], SEC.FC.sidebar(root)[0]["sig"])
        self.assertFalse(SEC.route_get({"path": str(root)}, {"part": ["nope"]})["ok"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_runs_still_to_do(self):
        js = next(x for x in SEC.FC.JS.split("\n") if x.startswith("const runs="))
        js += "console.log(JSON.stringify(runs(['1.1','1.2','2.1','2.2','2.3','App'],['1.1','2.1','2.2','2.3'])))"
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), '[["1.1"],["2.1","2.2","2.3"]]', r.stderr)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_fold_and_search(self):
        r = subprocess.run(["node", str(Path(__file__).with_name("sections.test.js"))], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
