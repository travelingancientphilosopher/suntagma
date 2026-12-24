"""Markdown as plain words, for the popups (plainmd.py), and the Side by side text's own width."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import commentary as CM               # noqa: E402
import plainmd as PM                  # noqa: E402
import volumes as VOLS                # noqa: E402
import xrefs as XR                    # noqa: E402

APP = Path(__file__).resolve().parent.parent
REVIEW = '<!-- REVIEW anchored to: "ὁ ἥλιος"\n- **Anna** (2026-12-01T10:00:00Z): Check -- this?\n  - **J** (2026-12-02): *Yes*\n-->'


def lit(bl):
    return "|".join(t for b in bl for t, m in b["r"] if m)


class Blocks(unittest.TestCase):
    def ts(self, md, **kw):
        return [(b["h"], b["t"]) for b in PM.blocks(md, **kw)]

    def test_heading_and_comment(self):
        self.assertEqual(self.ts(f"## 15. Τίς ὁ θεός {{#x}}\n\nΟὔτε *ὁ οὐρανὸς* θεός,[^a] οὔτε\nὁ ἥλιος.\n\n{REVIEW}\n\n[^a]: A note,\nmore of it.\n\n    And more.\n\nLast."),
                         [(2, "15. Τίς ὁ θεός"), (0, "Οὔτε ὁ οὐρανὸς θεός, οὔτε ὁ ἥλιος."), (0, "Last.")])
        self.assertEqual(self.ts("**On God**\n\nText."), [(3, "On God"), (0, "Text.")])
        self.assertEqual(self.ts(REVIEW), [])

    def test_inline(self):
        for md, want in {
            "[W 24]{.ed} Τὸ τῆς [W 24.5]{.ed} ἔργον φιλο[W 25]{.ed}σοφίας.": "Τὸ τῆς ἔργον φιλοσοφίας.",
            "A {++new ++}word {--gone--}{>>@J 2026-12-01<<} {~~old~>fresh~~}{>>why<<}.": "A word gone old.",
            "**B** and *[i [x]{lang=grc}](#1.1)* and `c` and ~~s~~, H~2~O": "B and i x and c and s, H2O",
            r"\[lacuna\] 5 \* 3 snake_case _em_ 2 * 3": "[lacuna] 5 * 3 snake_case em 2 * 3",
            "Here []{#pg-x} it ---- is --- so -- 1--2 &amp; ==lit==": "Here it ---- is — so – 1–2 & lit",
            "A^[a note with [@k] in it] b<!-- c -->, d": "A b, d",
            "Raw \\index{God}`\\foo`{=latex}text": "Raw text",
        }.items():
            self.assertEqual(self.ts(md), [(0, want)], md)
        self.assertEqual(PM.plain("One --- two\n\nthree"), "One --- two three")

    def test_citations(self):
        lab = {"a": "Smith 2000", "b2": "Jones 1999"}
        self.assertEqual(self.ts("So [see @a, 12; @b2] and @a, @zz.", labels=lab), [(0, "So (see Smith 2000, 12; Jones 1999) and Smith 2000, zz.")])
        self.assertEqual(self.ts("mail a@b.org"), [(0, "mail a@b.org")])

    def test_lists_verse_divs(self):
        self.assertEqual(self.ts("::: {.note}\nIn a div\n:::\n\n- one\n- two\n\n1. first\n2. second\n\n> quoted\n> on\n\n| line a\n| line b\n\nx\\\ny"),
                         [(0, "In a div"), (0, "• one"), (0, "• two"), (0, "1. first"), (0, "2. second"), (0, "quoted on"), (0, "line a\nline b"), (0, "x\ny")])

    def test_marked(self):
        t = "## 15. Οὔτε θεός\n\nπρῶτον Οὔτε[^a] ὁ [W 3]{.ed} *οὐρανὸς* [@k, 3] θεός, οὔτε it’s"
        self.assertEqual(lit(PM.marked(t, "Οὔτε ὁ οὐρανὸς")), "Οὔτε ὁ οὐρανὸς")
        self.assertEqual(lit(PM.marked(t, "οὔτε ὁ … it's")), "Οὔτε ὁ οὐρανὸς (k, 3) θεός, οὔτε it’s")
        self.assertEqual(lit(PM.marked("a\n\nb <!-- REVIEW x\n- y\n--> c\n\nd", "b c")), "b c")
        self.assertEqual(lit(PM.marked("one two\n\nthree four", "two … three")), "two|three")
        for w in ("", "absent", "…"):
            self.assertEqual(lit(PM.marked(t, w)), "")
        self.assertEqual("".join(x for b in PM.marked(t, "ὁ οὐρανὸς") for x, _ in b["r"]), "".join(b["t"] for b in PM.blocks(t)))


class Popup(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "p"
        VOLS.scaffold_facing(self.root, "Psellos", {"left": "grc", "right": "en", "left-editor": "A", "right-editor": "B", "part": "01-a", "text": ""})
        for lang, text in (("grc", f"## 1. Τίς ὁ θεός\nΟὔτε {REVIEW} ὁ οὐρανὸς θεός."), ("en", "## 1. What is God?\n\nThe *sky* is not God.")):
            next(self.root.rglob(f"01-a.{lang}.md")).write_text(f"---\ntitle: A\nlang: {lang}\n---\n\n::: {{#1}}\n{text}\n:::\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_peek(self):
        j = XR.peek(self.root, "1", "Οὔτε ὁ οὐρανὸς")
        self.assertEqual(j["side"], "left")
        self.assertEqual([b["h"] for b in j["blocks"]["left"]], [2, 0])
        self.assertEqual(lit(j["blocks"]["left"]), "Οὔτε ὁ οὐρανὸς")
        self.assertEqual([b["t"] for b in j["blocks"]["right"]], ["1. What is God?", "The sky is not God."])
        j = XR.peek(self.root, "1", "the sky")
        self.assertEqual((lit(j["blocks"]["left"]), lit(j["blocks"]["right"])), ("", "The sky"))
        self.assertTrue(CM.found("sky new", "The sky {++new++} is"))

    def test_heading_snippet_skips_comments(self):
        (self.root / "chapters" / "introduction.md").write_text(f"---\ntitle: I\n---\n\n# Sources {{#src}}\n\n{REVIEW}\n\nSotion *first*.\n", encoding="utf-8")
        self.assertEqual(XR.peek(self.root, "src")["snippet"], "Sotion first.")


class SideBySide(unittest.TestCase):
    def test_own_width(self):
        import prefs as PF
        import server as SV
        self.assertIn("sidebyside", PF.UI_KEYS)
        self.assertIn(b"'ve-sbw':'--sbw'", SV.GRIP)
        for f in ("xpeek.js", "writer.py", "reader.py"):
            s = (APP / f).read_text(encoding="utf-8")
            self.assertIn("var(--sbx)", s)
            self.assertNotIn("48vw", s)


if __name__ == "__main__":
    unittest.main()
