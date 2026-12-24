"""A chapter that goes out to Word and comes back: nothing edited, a few words edited, and its own suggestions (which go
out as tracked changes) still open, settled in Word, or edited by the co-editor."""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engine as E  # noqa: E402
import volumes as V  # noqa: E402

BODY = """# Intro

This is a longer paragraph about Plotinus {++in the city of Rome++}{>>@Anna Smith 2026-12-01<<} which taught \
{~~old~>new~~} things to {--many--} students there.[^1]

{++A whole new paragraph.

And another one.++}

{~~## Old name~>## New name~~}

The last paragraph stays as it was. {>>why?<<}

[^1]: A note {++with words added++} here.
"""


CITED = """# Intro

Plotinus says that "the One" is *beyond* being [@whitfield1984, 45--47].[^1] He was read in 263 and later.

As @whitfield1984 argues, water is H~2~O and 5 * 3 is fifteen; see [n. 2](#fn-two) and [@missing2020] on this.

The third paragraph has nothing special in it but is long enough to be matched well.

> A quotation from the *Enneads* [@whitfield1984, 3]
> over two lines of text here.

The last paragraph closes the argument with a few general remarks about the soul.[^two]

[^1]: First note with [@whitfield1984, 9] and more.

[^two]: See [@whitfield1984, 4] for the details.
"""
BIB = """@book{whitfield1984, author = {Whitfield, A. H.}, title = {Plotinus}, date = {1984}, publisher = {Harvard}, location = {Cambridge}}
"""


class Roundtrip:
    body = BODY
    front = ""          # the paper's own front matter, when not the new project's

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(V.create(cls.tmp.name, "RT", "paper")["path"])
        cls.md = cls.root / "paper.md"
        front = re.match(r"---\n.*?\n---\n", cls.md.read_text(encoding="utf-8"), re.S).group(0)
        front = cls.front or front
        cls.md.write_text(front + "\n" + cls.body, encoding="utf-8")
        (cls.root / "paper-library.bib").write_text(BIB, encoding="utf-8")
        r = subprocess.run(["make", f"ENGINE={E.ENGINE}", "docx-author"], cwd=cls.root, capture_output=True, text=True)
        cls.docx = cls.root / "build/docx/paper-author.docx"
        if not cls.docx.exists():
            raise unittest.SkipTest("the Word file could not be made here: " + r.stderr[-300:])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def back(self, change=lambda s: s) -> str:
        """The markdown body after the docx, changed by `change`, has come back."""
        docx, out = self.root / "back.docx", self.root / "out.md"
        with zipfile.ZipFile(self.docx) as z, zipfile.ZipFile(docx, "w", zipfile.ZIP_DEFLATED) as zo:
            for i in z.infolist():
                d = z.read(i)
                if i.filename in ("word/document.xml", "word/footnotes.xml"):
                    d = change(d.decode("utf-8")).encode("utf-8")
                zo.writestr(i.filename, d)
        # the same command as the app's Import: the engine's scripts, since a new project has none of its own
        r = subprocess.run(E.fix_cmd(self.root, [sys.executable, "scripts/roundtrip/extract_comments.py", "--docx",
                           str(docx), "--md", "paper.md", "--out", str(out), "--untracked", "apply"]),
                           cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return re.sub(r"\A---\n.*?\n---\n\n", "", out.read_text(encoding="utf-8"), flags=re.S)

    def test_untouched(self):
        self.assertEqual(self.back(), self.body)


@unittest.skipUnless(shutil.which("pandoc") and shutil.which("make"), "needs pandoc and make")
class CitationRoundtrip(Roundtrip, unittest.TestCase):
    body = CITED

    def test_words_typed_over_without_track_changes(self):
        t = self.back(lambda s: s.replace("in 263", "in 265").replace("general remarks", "broad remarks")
                      .replace("for the details", "for all details"))
        self.assertEqual(t, CITED.replace("263", "265").replace("general", "broad").replace("the details", "all details"))

    def test_a_page_number_changed_in_a_citation_is_reported(self):
        t = self.back(lambda s: s.replace("45\u201347", "45\u201349"))
        self.assertIn("[@whitfield1984, 45--47]", t)
        self.assertRegex(t, r'CHANGE not applied \(the edit is inside a citation.*delete "7" insert "9"')


@unittest.skipUnless(shutil.which("pandoc") and shutil.which("make"), "needs pandoc and make")
class SuggestionRoundtrip(Roundtrip, unittest.TestCase):

    def test_all_accepted(self):
        def accept(s):
            return re.sub(r"<w:del [^>]*>.*?</w:del>", "", re.sub(r"<w:ins [^>]*>(.*?)</w:ins>", r"\1", s, flags=re.S),
                          flags=re.S)
        t = self.back(accept)
        self.assertIn("about Plotinus in the city of Rome which taught new things to students there.[^1]", t)
        self.assertIn("\nA whole new paragraph.\n\nAnd another one.\n\n## New name\n", t)
        self.assertIn("[^1]: A note with words added here.", t)
        self.assertNotIn("CHANGE", t)

    def test_all_rejected(self):
        def reject(s):
            s = re.sub(r"<w:ins [^>]*>.*?</w:ins>", "", s, flags=re.S)
            return re.sub(r"<w:del [^>]*>(.*?)</w:del>", r"\1", s, flags=re.S).replace("w:delText", "w:t")
        t = self.back(reject)
        self.assertIn("about Plotinus which taught old things to many students there.[^1]\n\n## Old name\n", t)
        self.assertIn("[^1]: A note here.", t)
        self.assertNotIn("CHANGE", t)

    def test_edit_inside_a_suggestion(self):
        bob = 'w:author="Bob" w:date="2026-12-20T10:00:00Z"'

        def edit(s):
            return s.replace("in the city of Rome</w:t></w:r>",
                             f'in the </w:t></w:r><w:del w:id="1" {bob}><w:r><w:delText>city</w:delText></w:r></w:del>'
                             f'</w:ins><w:ins w:id="2" {bob}><w:r><w:t>town</w:t></w:r></w:ins>'
                             '<w:ins w:id="3" w:author="Anna Smith" w:date="2026-12-01T00:00:00Z"><w:r>'
                             '<w:t xml:space="preserve"> of Rome</w:t></w:r>')
        self.assertEqual(self.back(edit), BODY.replace("city", "town"))


@unittest.skipUnless(shutil.which("pandoc") and shutil.which("make"), "needs pandoc and make")
class OpeningRoundtrip(Roundtrip, unittest.TestCase):
    """Three authors, two opening paragraphs, a contents list: the title block and the list are not the text's own."""
    front = ("---\ntitle: An Invented Title\nauthor:\n  - name: Mara Ellison\n    affiliation: Eastbrook College\n"
             "  - name: Tomas Ferreira-Lund\n    affiliation: Northfield University\n"
             "  - name: Ida Quill\n    affiliation: Westmere Institute\n---\n")
    body = ("The first opening paragraph says what the paper is about.\n\nThe second opening paragraph goes on from there.\n\n"
            "::: {#contents}\n:::\n\n# Early Years\n\nThe first years were spent by the river.\n\nThe later years were spent in the hills.\n\n"
            "> A quotation of some length about the river and the hills.\n\nWhat follows the quotation explains it.\n\n"
            "Another paragraph then closes the section.\n")

    def test_untouched(self):
        self.assertEqual(self.back(), self.body)

    def test_a_change_in_the_second_paragraph(self):
        for old, new in (("goes on from there", "goes on from here"), ("explains it", "explains this")):
            self.assertEqual(self.back(lambda s: s.replace(old, new)), self.body.replace(old, new))


if __name__ == "__main__":
    unittest.main()
