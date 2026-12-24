import unittest

import critic as CR


class CriticMarkup(unittest.TestCase):
    MD = ("One {++new words++}{>>@Nora Halvorsen 2026-12-05<<} and {--old--} and {~~this~>that~~}.\n\n"
          "<!-- REVIEW: {++not a suggestion++} -->\n")

    def test_finds_each_suggestion_and_its_signature(self):
        s = CR.suggestions(self.MD)
        self.assertEqual([(x["kind"], x["old"], x["new"]) for x in s], [("ins", "", "new words"), ("del", "old", ""), ("sub", "this", "that")])
        self.assertEqual((s[0]["author"], s[0]["date"]), ("Nora Halvorsen", "2026-12-05"))

    def test_accept_and_reject(self):
        self.assertTrue(CR.decide(self.MD, 0, True).startswith("One new words and {--old--}"))
        self.assertTrue(CR.decide(self.MD, 2, False).startswith("One {++new words++}{>>@Nora Halvorsen 2026-12-05<<} and {--old--} and this."))
        self.assertTrue(CR.decide_all(self.MD, True).startswith("One new words and  and that."))
        self.assertTrue(CR.decide_all(self.MD, False).startswith("One  and old and this."))
        self.assertIn("{++not a suggestion++}", CR.decide_all(self.MD, True))

    def test_spans_for_drawing(self):
        out = CR.to_spans(self.MD)
        self.assertIn('[new words]{.tracked-ins data-i="0" author="Nora Halvorsen" date="2026-12-05"}', out)
        self.assertIn('[this]{.tracked-del data-i="2"}[that]{.tracked-ins data-i="2"}', out)

    def test_split_paragraphs(self):
        md = "A.\n\n{++**Abstract.** one\n\n## Index\n\nthree++}{>>why<<}\n\nB {--x--}."
        out = CR.split_paragraphs(md)
        self.assertEqual(out, "A.\n\n{++**Abstract.** one++}\n\n## {++Index++}\n\n{++three++}{>>why<<}\n\nB {--x--}.")
        self.assertEqual(CR.split_paragraphs(out), out)
        self.assertEqual(CR.suggestions(out)[2]["note"], "why")
        self.assertEqual(CR.split_paragraphs("{~~# Old~># New name~~}"), "# {~~Old~>New name~~}")
        self.assertEqual(CR.suggestions("a {~~b~>c~~} {>>why<<} d")[0]["note"], "why")
        signed = CR.split_paragraphs("{--a\n\nb--}{>>@Anna 2026-12-05<<}")
        self.assertEqual(signed, "{--a--}{>>@Anna 2026-12-05<<}\n\n{--b--}{>>@Anna 2026-12-05<<}")


class Keywords(unittest.TestCase):
    def test_forms(self):
        import volmeta as V
        import yamledit as Y
        for text, want in [('keywords: [Plethon, "Plato, reception of"]', "Plethon; Plato, reception of"),
                           ("keywords: a; b", "a; b"), ('keywords:\n  - x\n  - "y, z"', "x; y, z")]:
            L = text.split("\n")
            self.assertEqual(V._keywords(L, Y.entries(L)[0]), want)
        self.assertEqual(V._keyword_line(V.keyword_list("Plethon; Plato, reception of")), 'keywords: [Plethon, "Plato, reception of"]')


if __name__ == "__main__":
    unittest.main()
