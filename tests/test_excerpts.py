"""The passages on the cards of "To do and comments": drawn as they print, within their own note, cut between words."""
from __future__ import annotations

import re
import unittest
from unittest import mock

from helpers import FakeS, VolumeCase
import excerpts as X
import issues as IS
import todo as TD

TEXT = """---
title: T
---

A text[^plethonbg] here.^[In place ==hl here== see [@plato2000, 3].] More "quoted" words[^harmons] and[^nope].

[^plethonbg]: On Plethon, see [@plato2000, esp. 123--392]; and ==Fabio Pagani's chapter in this volume==.
[^harmons]: On pro- and anti-harmonist views, see [@zz2006]; TODO: check *this* "one" [@plato2000].

    A second ==paragraph== of it.

<!-- REVIEW anchored to: "second paragraph"
- **Anna** (2026-01-01T10:00:00Z): Isn't "this" *odd*, @Bea? See [@plato2000] -- and more.[^harmons]
-->

- one ==a== item
- two **==b==** items, H~2~O, x^2^, 5 * 3, snake_case

An ==open mark, and [@gone1999, 4].
"""


def hits(T):
    return [T.around(b.body, *m.span(), n) for n, b in enumerate(T.B) for m in IS.hl_hits(b.body)]


class Excerpts(VolumeCase):
    def setUp(self):
        super().setUp()
        self.ch().write_text(TEXT, encoding="utf-8")
        self.T = X.Text(self.root, TEXT)

    def test_numbers_as_printed(self):
        names, inplace = self.T.numbers
        self.assertEqual(names, {"plethonbg": 1, "harmons": 3})          # the note in place is 2, a mark without a note is none
        self.assertEqual(list(inplace.values()), [2])

    def test_an_excerpt_stays_in_its_note(self):
        h = hits(self.T)
        self.assertEqual(h[0], ("In place <mark class=hit>hl here</mark> see <span class=cite>(Plato 2000, 3)</span>.", "Note 2"))
        self.assertEqual(h[1], ("On Plethon, see <span class=cite>(Plato 2000, esp. 123–392)</span>; and "
                                "<mark class=hit>Fabio Pagani’s chapter in this volume</mark>.", "Note 1"))
        self.assertEqual(h[2], ("A second <mark class=hit>paragraph</mark> of it.", "Note 3"))
        self.assertEqual(h[3], ("one <mark class=hit>a</mark> item", ""))
        self.assertEqual(h[4][0], "two <mark class=hit><b>b</b></mark> items, H<sub>2</sub>O, x<sup class=x>2</sup>, 5 * 3, snake_case")

    def test_drawn_not_markdown(self):
        def one(b, **kw):
            m = IS.hl_hits(b)[0]
            return X.Text(None, b).around(b, *m.span(), 0, **kw)[0]
        s = one("Some *claim*.[^1] See [@bartsch2023, 12]; ==\\[other refs\\]== and <b>x</b> & more.\n\n[^1]: N.")
        self.assertEqual(s, "Some <i>claim</i>.<sup>1</sup> See <span class=cite>(bartsch2023, 12)</span>; <mark class=hit>[other refs]</mark> and x &amp; more.")
        self.assertEqual(one("| a | b |\n+====+====+\n| x | ==hl== |\n"), "a · b x · <mark class=hit>hl</mark>")
        self.assertEqual(one("A {++new ==x== ++}{--old--}."), "A new <mark class=hit>x</mark> .")
        self.assertEqual(one("==*a* and b== c"), "<mark class=hit><i>a</i> and b</mark> c")
        self.assertEqual(one("==*a *b* c*=="), "<mark class=hit><i>a </i>b<i> c</i></mark>")
        self.assertNotIn("<script", one("==<script>alert(1)</script>== &lt;script&gt;"))

    def test_cut_between_words_never_in_a_citation(self):
        b = "word " * 60 + "[@one2000, with a long tail; @two2001] ==hit== and [@three2002, 5; @four2003] " + "more " * 60
        m = IS.hl_hits(b)[0]
        for w in range(1, 120):
            s = X.Text(None, b).around(b, *m.span(), 0, w, w)[0]
            t = re.sub(r"<[^>]+>", "", s)
            self.assertRegex(t, r"^… .* …$")
            self.assertEqual(t.count("("), t.count(")"), t)
            self.assertLessEqual(set(re.findall(r"[a-z]+", re.sub(r"\([^)]*\)", "", t))), {"word", "hit", "and", "more"})

    def test_comment_words(self):
        c = IS.collect(self.root, "01-first")["comments"][0]
        self.assertEqual(IS.comment_place(self.T, c), "Note 3")
        self.assertEqual(X.line(c["entries"][0]["lines"][0], self.T),
                         "Isn’t “this” <i>odd</i>, @Bea? See <span class=cite>(Plato 2000)</span> – and more.<sup>3</sup>")

    def test_a_link_to_a_note_shows_its_number(self):
        raw = "A[^a] b[^b].\n\n[^a]: See n. [xxx](#fn-b), ==here==.\n\n[^b]: Text."
        self.assertEqual(hits(X.Text(None, raw)), [("See n. 2, <mark class=hit>here</mark>.", "Note 1")])

    def test_a_comment_after_the_notes_of_its_paragraph(self):
        raw = 'Of Plato.[^a]\n\n[^a]: Plato and Aristotle.\n\n<!-- REVIEW anchored to: "%s"\n- **A** (2026-01-01): x\n-->\n'
        import reader as RD
        for words, want in (("Plato", ""), ("Aristotle", "Note 1"), ("Zeno", "")):
            t = raw % words
            self.assertEqual(IS.comment_place(X.Text(None, t), RD.parse_comments(t)[1][0]), want, words)

    def test_mistakes_show_their_passage(self):
        it = IS.collect(self.root, "01-first", keys={"plato2000", "zz2006"})
        got = {c["kind"]: IS.check_passage(it["text"], c) for c in it["checks"]}
        self.assertIn("<mark class=hit>[^nope]</mark>.", got["note_missing"][0])
        self.assertIn("<mark class=hit><span class=cite>(gone1999, 4)</span></mark>", got["cite_missing"][0])
        self.assertIn("An <mark class=hit>==</mark>open mark", got["highlight_open"][0])

    def test_todo_line(self):
        t = TD._chapter_scan(self.root, "01-first", ["me"])
        self.assertEqual([(x["text"], x["where"]) for x in t["todos"]], [("check this “one” (Plato 2000).", "Note 3")])
        self.assertEqual(t["answer"][0]["text"], "Isn’t “this” odd, @Bea? See (Plato 2000) – and more.")

    def test_page(self):
        import types
        import imports as IM
        import server as SV
        with mock.patch.object(IM, "chapters_of", lambda S, root: [{"id": "01-first"}]), mock.patch.object(TD, "count", lambda S, v: 0):
            code, page = IS.page(SV.me if hasattr(SV, "me") else types.SimpleNamespace(**vars(SV)), {"path": str(self.root), "name": "t"}, {"kind": ["highlight"]})
        page = page.decode("utf-8")
        self.assertIn("<div class=k>Note 1</div>", page)
        self.assertIn("Note 3 · on “second paragraph”", page)
        self.assertNotIn("plethonbg", page)


if __name__ == "__main__":
    unittest.main()
