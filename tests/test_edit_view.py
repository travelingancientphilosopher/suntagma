import unittest

from helpers import VolumeCase, FakeS
import reader as RD
import writer as WR


class NoteCrossReferences(unittest.TestCase):
    def test_a_link_to_a_note_gets_its_number(self):
        md = "A.[^a] B.[^b]\n\n[^a]: x\n[^b]: See n. [xxx](#fn-a), [N]{#fn-b} and [q](#fn-missing).\n"
        out = RD.resolve_fnrefs(md)
        self.assertIn("See n. 1, 2 and [q](#fn-missing).", out)
        self.assertEqual(RD.resolve_fnrefs("No links here."), "No links here.")

    def test_numbers_follow_the_first_reference_not_the_definitions(self):
        md = "One.[^z] Two.[^a] Again.[^z]\n\n[^a]: a\n[^z]: z\n<!-- [^b] -->\n"
        self.assertEqual(RD.fnref_numbers(md), {"z": 1, "a": 2})


class ReferenceLists(VolumeCase):
    def test_what_each_reference_list_will_hold(self):
        (self.root / "bib" / "volume.bib").write_text(
            "@book{plato2000,\n  author = {Plato},\n  title = {Republic},\n  year = {2000},\n  keywords = {primary}\n}\n"
            "@book{fairley2018,\n  author = {Fairley-Brooks, George},\n  title = {Academic Philosophy},\n  year = {2018}\n}\n"
            "@book{never2001,\n  author = {Nobody},\n  title = {Uncited},\n  year = {2001},\n  keywords = {primary}\n}\n", encoding="utf-8")
        self.ch().write_text("---\ntitle: T\n---\n\nText [@plato2000; @fairley2018].\n\n# Bibliography\n\n## Primary\n\n"
                             "::: {#refs_primary}\n:::\n\n## Secondary\n\n::: {#refs_secondary .rest}\n:::\n", encoding="utf-8")
        d = WR.data(FakeS, {"path": str(self.root)}, {"chapter": ["01-first"]})
        bibs = [b["bib"] for b in d["blocks"] if b.get("bib")]
        self.assertEqual(bibs, [{"kind": "keyword", "keyword": "primary", "count": 1},
                                {"kind": "rest", "keyword": "secondary", "count": 1}])


class CitationLabels(unittest.TestCase):
    def test_biblatex_extended_names_give_the_family_name(self):
        import richapi as RA
        self.assertEqual(RA.short_label({"key": "k", "author": "family=Grant, given=AA, given-i=AA and Whitcombe, David", "year": "1987"}),
                         "Grant & Whitcombe 1987")
        self.assertEqual(RA.short_label({"key": "k", "author": "family=Arnim, given=Hans, prefix=von, useprefix=true", "year": "1905"}),
                         "von Arnim 1905")


class WhoChangedWhat(VolumeCase):
    git = True

    def test_each_change_gets_the_version_that_made_it(self):
        import subprocess
        import reviewunits as RU
        run = lambda *a, **k: subprocess.run(["git", *a], cwd=self.root, capture_output=True, check=True, **k)  # noqa: E731
        before = self.text()
        self.ch().write_text(before + "\nA new paragraph by Anna.\n", encoding="utf-8")
        run("-c", "user.name=Nora Halvorsen", "-c", "user.email=a@example.org", "commit", "-qam", "Anna's paragraph")
        now = self.text().replace("A new paragraph by Anna.", "A new paragraph by Anna.\n\nAnd one not saved yet.")
        self.ch().write_text(now, encoding="utf-8")
        PL = RU.plan(before, now)
        got = RD.blame_units(self.root, "01-first", now, PL.units)
        by = {u.new.strip(): got.get(u.id) for u in PL.units}
        self.assertEqual(by["A new paragraph by Anna."]["who"], "Nora Halvorsen")
        self.assertEqual(by["A new paragraph by Anna."]["msg"], "Anna's paragraph")
        self.assertEqual(by["And one not saved yet."]["sha"], "")


if __name__ == "__main__":
    unittest.main()
