"""BibLaTeX text shown plainly: accents and markup in citation labels (texchars.py), and the friendly Fields view of
the entry editor (bibedit.js, run under Node)."""
import shutil
import subprocess
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import richapi as RA
import texchars as TX

HERE = Path(__file__).resolve().parent


class Labels(unittest.TestCase):
    def test_accents_every_spelling(self):
        for tex, want in [(r"Lind\'en", "Lindén"), (r"Lind{\'e}n", "Lindén"), (r"Lind\'{e}n", "Lindén"), (r'G{\"o}ran', "Göran"),
                          (r"{\L}ukasz", "Łukasz"), (r"\c{C}elik", "Çelik"), (r"\v Sm\'{\i}d", "Šmíd"), (r"\o{}stergaard", "østergaard"),
                          (r"Stra\ss e", "Straße"), (r"Hladk\'y", "Hladký")]:
            self.assertEqual(TX.to_unicode(tex), want, tex)

    def test_markup_and_specials(self):
        self.assertEqual(TX.to_unicode(r"Review of {{V. Hladk\'y}}, \emph{{The Philosophy}}"), "Review of V. Hladký, The Philosophy")
        self.assertEqual(TX.to_unicode(r"A \& B --- 120--45"), "A & B — 120–45")

    def test_label(self):
        e = {"key": "k", "author": RA._clean(r"Lind{\'e}n, G{\"o}ran"), "year": "2016"}
        self.assertEqual(RA.short_label(e), "Lindén 2016")


@unittest.skipUnless(shutil.which("node"), "needs Node to run bibedit.js")
class FieldsView(unittest.TestCase):
    def test_decode_encode(self):
        r = subprocess.run(["node", str(HERE / "bibedit.test.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
