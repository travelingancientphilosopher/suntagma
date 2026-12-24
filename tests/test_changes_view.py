"""The Changes view: a source change that reads the same is not marked in the text (the Markdown view still marks it)."""
import unittest

import helpers  # noqa: F401  (puts the app on the path)
import reader as RD
import reviewunits as RU


class LooksSame(unittest.TestCase):
    def test_span_attributes_escapes_and_quotes(self):
        self.assertTrue(RD._looks_same('["]{dir="rtl"}', '"'))
        self.assertTrue(RD._looks_same("[']{dir=\"rtl\"}", "’"))
        self.assertTrue(RD._looks_same("Plethon\\'s", "Plethon's"))
        self.assertFalse(RD._looks_same("*Timaeus*", "Timaeus"))
        self.assertFalse(RD._looks_same("cause", "causes"))

    def test_not_marked_in_text_but_in_source(self):
        a = 'Thus, considering ["]{dir="rtl"}Platonism" in this sense.\n'
        b = 'Thus, considering "Platonism" in this sense.\n'
        md, src = RD.marked_texts(RU.plan(a, b), None, None)
        self.assertNotIn("<del", md)
        self.assertIn('dir="rtl"', src)


if __name__ == "__main__":
    unittest.main()
