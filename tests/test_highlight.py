"""What stopped the PDF of a real entry (Dec 24): a horizontal rule in Typst (pandoc 3.15 writes #divider()), and highlights
that LaTeX's soul package cannot take (filters/highlight.lua). And a comment between two reference lists (keywordbib.lua)."""
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import templates as TP

PS = TP.page_setup()
STYLE = Path(__file__).resolve().parents[1] / "engine" / "style-default"
FLT = STYLE / "filters"


def pandoc(text, *args):
    r = subprocess.run(["pandoc", "-f", "markdown+mark", "--wrap=none", *args], input=text, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout


@unittest.skipUnless(shutil.which("pandoc"), "pandoc")
class Highlights(unittest.TestCase):
    def tex(self, text):
        return pandoc(text, "-t", "latex", "-L", str(FLT / "script-switch.lua"), "-L", str(FLT / "highlight.lua"))

    def test_plain_ones_stay_yellow(self):
        self.assertIn("\\hl{", self.tex("==[xxx] and *so* on=="))
        self.assertIn("\\st{", self.tex("~~plain words~~"))

    def test_invisible_character_is_dropped(self):
        out = self.tex("a; ==\u200c[others?]==)")
        self.assertIn("\\hl{", out)
        self.assertNotIn("\u200c", out)

    def test_what_soul_cannot_take(self):
        for t in ("==ὁ θεός==", "==see [@x]==", "==ṣ and ā==", "==H~2~O==", "==a[^1]==\n\n[^1]: n", "~~ὁ θεός x~~", "~~a ==θ== b~~"):
            out = self.tex(t)
            self.assertNotIn("\\hl{", out, t)
            self.assertNotIn("\\st{", out, t)
        self.assertNotIn("\\hl{", self.tex("==a ~~b~~ c=="))          # \\st alone is fine, inside \\hl it is not
        self.assertIn("\\rlap{\\rule", self.tex("~~ὁ θεός x~~"))

    def test_other_formats_untouched(self):
        t = "==ὁ θεός== ~~a\u200cb~~"
        for to in ("html", "typst", "docx"):
            args = ["-t", to if to != "docx" else "native"]
            self.assertEqual(pandoc(t, *args), pandoc(t, *args, "-L", str(FLT / "highlight.lua")))


class Defaults(unittest.TestCase):
    def test_added_once_after_script_switch(self):
        old = "to: pdf\nfilters:\n  - style/filters/comments.lua\n  - style/filters/script-switch.lua\n  - style/filters/fnref.lua\n"
        new = PS.highlight_filter(old)
        lines = new.splitlines()
        self.assertIn("highlight.lua", lines[lines.index("  - style/filters/script-switch.lua") + 1])
        self.assertEqual(PS.highlight_filter(new), new)
        house = (STYLE / "defaults" / "pdf.yaml").read_text(encoding="utf-8")
        self.assertEqual(PS.highlight_filter(house), house)

    def test_older_project_without_page_settings(self):
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.object(PS, "typst_available", lambda: False):
            root = Path(d)
            (root / "style" / "defaults").mkdir(parents=True)
            (root / "project.yaml").write_text("type: paper\n")
            (root / "style" / "defaults" / "pdf.yaml").write_text("to: pdf\nfilters:\n  - style/filters/script-switch.lua\n")
            out = PS.prepare(root, "style/defaults", "build/_page/defaults")
            self.assertIn("highlight.lua", (root / out / "pdf.yaml").read_text())


@unittest.skipUnless(shutil.which("pandoc"), "pandoc")
class Rules(unittest.TestCase):
    def test_both_names_for_a_rule(self):
        out = pandoc("a\n\n---\n\nb", "-t", "typst", "--template", str(STYLE / "typst" / "house.typst"), "-L", str(FLT / "typst-house.lua"))
        self.assertIn("#let horizontalrule =", out)
        self.assertIn("#let divider() =", out)
        if shutil.which("typst"):
            for rule in ("#divider()", "#horizontalrule"):
                src = out.replace("#divider()", rule).replace("#horizontalrule", rule)
                r = subprocess.run(["typst", "compile", "-", "-", "--format", "pdf"], input=src.encode(), capture_output=True)
                self.assertEqual(r.returncode, 0, r.stderr.decode())


@unittest.skipUnless(shutil.which("pandoc"), "pandoc")
class ReferenceLists(unittest.TestCase):
    def test_comment_between_the_lists(self):
        text = """---
references:
- {id: old, type: book, title: Oldwork, keyword: primary, author: [{family: Aa}], issued: 1900}
- {id: new, type: book, title: Newwork, author: [{family: Bb}], issued: 2000}
nocite: '@old'
---

See @new.

# Primary

::: {#refs_primary}
:::

<!-- a note -->

# Secondary

::: {#refs_secondary .rest}
:::
"""
        out = pandoc(text, "-t", "plain", "-L", str(FLT / "keywordbib.lua"))
        self.assertEqual((out.count("Oldwork"), out.count("Newwork")), (1, 1), out)
        self.assertLess(out.index("Secondary"), out.index("Newwork"))


if __name__ == "__main__":
    unittest.main()
