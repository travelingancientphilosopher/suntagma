"""The round-trip importer (scripts/roundtrip/extract_comments.py): tracked changes that delete footnotes, replace text
and add notes, typo-and-fix at the end of a paragraph, deletions the markdown already made, whole paragraphs deleted.
A tiny .docx is written by hand, so no Word is needed."""
from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import APP

for sub in ("roundtrip", "common", "bibliography"):
    sys.path.insert(0, str(APP / "engine" / "scripts" / sub))      # the importer the app ships

try:
    import extract_comments as ec
except Exception:                       # the volume repo has no scripts (tests run against a bare folder)
    ec = None

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"')
A = 'w:author="Co Editor" w:date="2026-12-01T10:00:00Z"'


def r(t):
    return f'<w:r><w:t xml:space="preserve">{t}</w:t></w:r>'


def ins(t, i=1):
    return f'<w:ins w:id="{i}" {A}><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:ins>'


def dele(t, i=1):
    return f'<w:del w:id="{i}" {A}><w:r><w:delText xml:space="preserve">{t}</w:delText></w:r></w:del>'


def ref(n, tracked=None):
    run = f'<w:r><w:footnoteReference w:id="{n}"/></w:r>'
    if tracked == "del":
        return f'<w:del w:id="9{n}" {A}><w:r><w:footnoteReference w:id="{n}"/></w:r></w:del>'
    if tracked == "ins":
        return f'<w:ins w:id="9{n}" {A}><w:r><w:footnoteReference w:id="{n}"/></w:r></w:ins>'
    return run


def p(*parts, mark_del=False):
    ppr = f'<w:pPr><w:rPr><w:del w:id="77" {A}/></w:rPr></w:pPr>' if mark_del else ""
    return f"<w:p>{ppr}{''.join(parts)}</w:p>"


def fn(n, text):
    return f'<w:footnote w:id="{n}"><w:p><w:r><w:footnoteRef/></w:r>{r(" " + text)}</w:p></w:footnote>'


def make_docx(path: Path, body: str, notes: str):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {NS}><w:body>{body}</w:body></w:document>')
        z.writestr("word/footnotes.xml", f'<?xml version="1.0"?><w:footnotes {NS}>'
                   '<w:footnote w:type="separator" w:id="-1"><w:p/></w:footnote><w:footnote w:type="continuationSeparator" w:id="0"><w:p/></w:footnote>'
                   f'{notes}</w:footnotes>')


MD = """---
title: 'T'
---

The first paragraph says something about Plato and the Academy.[^a] Then it adds a sentence that will be struck out again.[^b] The end of that paragraph stays.

The second paragraph keeps its words and gains a note where its middle was reworded in the returned file.

The third paragraph ends with this sentence, and the co-editor wrote a clumsy ending that she then fixed.

The fourth paragraph has a sentence the markdown already dropped after the file was sent out to review.

The fifth paragraph will be deleted as a whole by the co-editor in the returned file today.

[^a]: See [@plato2000] on the Academy.

[^b]: A note that dies with its sentence.
"""


@unittest.skipIf(ec is None, "scripts/roundtrip not present")
class TrackedChanges(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        body = "".join([
            p(r("The first paragraph says something about Plato and the Academy."), ref(1), r(" "),
              dele("Then it adds a sentence that will be struck out again."), ref(2, "del"), dele(" "),
              r("The end of that paragraph stays.")),
            p(r("The second paragraph keeps its words and gains a note where its "), dele("middle was reworded"),
              ins("middle was changed"), ref(3, "ins"), r(" in the returned file.")),
            p(r("The third paragraph ends with this sentence, and the co-editor wrote a clumsy ending that she then fixed"),
              ins(", and it reads better now."), dele("concertn"), dele(".")),
            p(r("The fourth paragraph has a sentence the markdown already dropped, and the rest of it is long enough to match. "),
              dele("This sentence was struck out in Word but is gone from the markdown already.")),
            p(dele("The fifth paragraph will be deleted as a whole by the co-editor in the returned file today."), mark_del=True),
        ])
        notes = fn(1, "See Plato on the Academy.") + fn(2, "A note that dies with its sentence.") + fn(3, "A brand new note.")
        self.docx = self.tmp / "in.docx"
        make_docx(self.docx, body, notes)
        self.md = MD.replace("The fourth paragraph has a sentence the markdown already dropped after the file was sent out to review.",
                             "The fourth paragraph has a sentence the markdown already dropped, and the rest of it is long enough to match.")
        self.res = ec.merge_docx_into_text(self.docx, self.md, apply_changes=True, untracked=None, stem="t")

    def test_deleted_sentence_takes_its_note_with_it(self):
        t = self.res.text
        self.assertNotIn("struck out again", t)
        self.assertNotIn("[^b]", t)
        self.assertNotIn("A note that dies", t)
        self.assertIn("[^a]: See [@plato2000]", t)               # the other note is untouched
        self.assertIn("The end of that paragraph stays.", t)

    def test_replacement_that_adds_a_note(self):
        t = self.res.text
        self.assertIn("middle was changed[^ins1] in the returned file", t)
        self.assertIn("[^ins1]: A brand new note.", t)

    def test_typo_fixed_in_word_is_applied_at_paragraph_end(self):
        t = self.res.text
        self.assertIn("that she then fixed, and it reads better now.", t)
        self.assertNotIn("concertn", t)

    def test_deletion_the_markdown_already_made_is_not_an_error(self):
        self.assertNotIn("CHANGE not applied", self.res.text)

    def test_deleted_paragraph_is_dropped(self):
        self.assertNotIn("fifth paragraph", self.res.text)


@unittest.skipIf(ec is None, "scripts/roundtrip not present")
class CitationText(unittest.TestCase):
    def test_short_citations_become_keys(self):
        ec.CITE_MAP.clear()
        ec.CITE_REV.clear()
        ec.set_cite_map([{"key": "delorme1981", "author": "Delorme, Pierre", "year": "1981"},
                         {"key": "vv1972", "author": "Moreau, Jean-Pierre and Vidal-Lacroix, Pierre", "year": "1972"}])
        try:
            self.assertEqual(ec.to_md("Delorme, 1981; Moreau and Vidal-Lacroix, 1972, esp. 3."),
                             "[@delorme1981]; [@vv1972], esp. 3.")
            self.assertEqual(ec.to_md("Delorme, 1981a"), "Delorme, 1981a")      # a different work, left alone
        finally:
            ec.CITE_MAP.clear()
            ec.CITE_REV.clear()


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(ec is None, "scripts/roundtrip not present")
class UntrackedAndOwn(unittest.TestCase):
    def test_insertion_after_word_has_no_stray_space(self):
        import untracked_edits as ue
        md = "Each built Plato into a structure of their own."
        dx = "Each built Plato into a structure of their own, with little concern."
        hunks = ue.diff_paragraph(md, dx)
        self.assertEqual(len(hunks), 1)
        self.assertEqual(hunks[0]["deleted"], "")
        self.assertTrue(hunks[0]["inserted"].startswith(", with"))

    def test_own_revisions_are_detected(self):
        tmp = Path(tempfile.mkdtemp())
        mine = 'w:author="Me" w:date="2026-12-01T10:00:00Z"'
        dels = "".join(
            f'<w:p>{r("Kept text number %d. " % i)}<w:del w:id="{i}" {mine}><w:r><w:delText xml:space="preserve">'
            f'A sentence I deleted myself, number {i}, long enough.</w:delText></w:r></w:del></w:p>' for i in range(1, 8))
        docx = tmp / "own.docx"
        make_docx(docx, dels, "")
        md = "\n\n".join("Kept text number %d." % i for i in range(1, 8))
        own = ec.detect_own_revisions(docx, md)
        self.assertIn("Me", own)


@unittest.skipIf(ec is None, "scripts/roundtrip not present")
class CiteprocRendering(unittest.TestCase):
    def test_citeproc_rendering_differences_are_not_edits(self):
        import untracked_edits as ue
        md = "with Ferreira-Lund, 2025c, 277; and Corbett, 2014 and Corbett, 2017, 30--32."
        dx = "with Ferreira-Lund, 2025b, pp. 277; and Corbett, 2014 and 2017, pp. 30-32."
        spans = [(5, 29), (35, 77)]
        hunks = ue.diff_paragraph(md, dx, spans)
        self.assertEqual([h for h in hunks if "2025" in h["deleted"] + h["inserted"] or "pp." in h["inserted"]], [])

    def test_range_added_after_a_citation_is_an_edit(self):
        import untracked_edits as ue
        hunks = ue.diff_paragraph("see Bellandi, 1993.", "see Bellandi, 1993-2022.", [(4, 18)])
        self.assertTrue(any("2022" in h["inserted"] for h in hunks))


@unittest.skipIf(ec is None, "scripts/roundtrip not present")
class BiblatexNames(unittest.TestCase):
    def test_family_prefix_names(self):
        self.assertEqual(ec._surnames("family=Berg, given=R.M., prefix=van den, useprefix=true"), ["van den Berg"])
        self.assertEqual(ec._surnames("family=Grant, given=AA, given-i=AA and Whitcombe, David"), ["Grant", "Whitcombe"])

    def test_braced_name_is_one_name(self):
        """{Clement of Alexandria} is a whole (ancient/corporate) name, not the surname "Alexandria": the short
        citation renders "Clement of Alexandria, 1960", as citeproc prints it, so no edit is invented."""
        self.assertEqual(ec._surnames("{Clement of Alexandria}"), ["Clement of Alexandria"])
        self.assertEqual(ec._surnames("Smith, J. and {Springer and Co}"), ["Smith", "Springer and Co"])
        ec.set_cite_map([{"key": "Clem1960", "author": "{Clement of Alexandria}", "year": "1960"}])
        self.assertEqual(ec.CITE_REV["Clem1960"], "Clement of Alexandria, 1960")


@unittest.skipIf(ec is None, "scripts/roundtrip not present")
class AppendedText(unittest.TestCase):
    def test_sentence_added_at_the_end_keeps_its_space(self):
        import untracked_edits as ue
        md = "See esp. Plotinus, V.1.8 (trans. Whitfield, modified)."
        h = ue.diff_paragraph(md, md + " See on this Ferreira-Lund.")
        para = ue.synth_para("note", 1, md, h)
        text = "".join(t for k, t, _, _ in para.segments if k in ("eq", "ins"))
        self.assertTrue(text.endswith("modified). See on this Ferreira-Lund."), text)
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["s"], len(md))


@unittest.skipIf(ec is None, "scripts/roundtrip not present")
class MarkRevisionsAndRanges(unittest.TestCase):
    def test_old_properties_in_rprchange_are_not_a_deleted_paragraph_mark(self):
        tmp = Path(tempfile.mkdtemp())
        W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        body = ('<w:p><w:pPr><w:rPr><w:rPrChange w:id="1" w:author="Me" w:date="2026-12-01T10:00:00Z"><w:rPr>'
                '<w:del w:id="2" w:author="Me" w:date="2026-11-01T10:00:00Z"/></w:rPr></w:rPrChange></w:rPr></w:pPr>'
                '<w:r><w:t>First paragraph.</w:t></w:r></w:p><w:p><w:r><w:t>Second paragraph.</w:t></w:r></w:p>')
        docx = tmp / "m.docx"
        make_docx(docx, body, "")
        (tmp / "o").mkdir()
        out, _ = ec.accept_revisions_by(docx, ["Me"], tmp / "o")
        import zipfile, re
        x = zipfile.ZipFile(out).read("word/document.xml").decode()
        self.assertEqual(len(re.findall(r"<w:p[ >]", x)), 2)

    def test_date_range_prints_as_range(self):
        ec.set_cite_map([{"key": "bellandi1993", "author": "Bellandi, Giovanni and Rossetto, Gregorio", "year": "1993/2022"}])
        self.assertEqual(ec.CITE_REV["bellandi1993"], "Bellandi and Rossetto, 1993–2022")


class CommentOnALaterOccurrence(unittest.TestCase):
    """A Word comment on the second "Plethon" of a paragraph comes back as `anchored to: "Plethon" (2)`
    (the app's own importer, engine/scripts/roundtrip)."""

    def test_occurrence_suffix(self):
        import importlib.util
        here = Path(__file__).resolve().parent.parent / "engine" / "scripts"
        saved = list(sys.path)
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), saved))
        for sub in ("common", "bibliography", "roundtrip"):
            sys.path.insert(0, str(here / sub))
        spec = importlib.util.spec_from_file_location("ec_engine", here / "roundtrip" / "extract_comments.py")
        E = importlib.util.module_from_spec(spec)
        sys.modules["ec_engine"] = E
        spec.loader.exec_module(E)
        tmp = Path(tempfile.mkdtemp())
        body = p(r("Gemistos Plethon wrote. "), '<w:commentRangeStart w:id="5"/>', r("Plethon"), '<w:commentRangeEnd w:id="5"/>',
                 '<w:r><w:commentReference w:id="5"/></w:r>', r(" was read later."))
        docx = tmp / "c.docx"
        make_docx(docx, body, "")
        with zipfile.ZipFile(docx, "a") as z:
            z.writestr("word/comments.xml", f'<?xml version="1.0"?><w:comments {NS}><w:comment w:id="5" {A} w:initials="CE">'
                       f'<w:p>{r("Which one?")}</w:p></w:comment></w:comments>')
        md = "---\ntitle: 'T'\n---\n\nGemistos Plethon wrote. Plethon was read later.\n"
        res = E.merge_docx_into_text(docx, md, apply_changes=False, untracked=None, stem="t")
        self.assertIn('anchored to: "Plethon" (2)', res.text)
        self.assertEqual(E._occurrence("", "Plethon"), 1)
