"""`::: {#contents}`: the list made from the headings (engine/style-default/filters/contents.lua), in the exports, the Read
view (reader._body) and the Edit view (writer.render_blocks)."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import FakeS, VolumeCase
import exportfmt as X
import reader as RD
import writer as WR

FILTER = Path(__file__).resolve().parents[1] / "engine/style-default/filters/contents.lua"
TEXT = """::: {#contents}
- Academic Tools
- Friends
:::

# Life and *Works*[^1] {#life-and-works}

## Life

### Youth

# Soul {++and Body++}

# Bibliography {.unnumbered}

# Academic Tools {.unnumbered}

# Hidden {.unnumbered .unlisted}

[^1]: A note.
"""


def pandoc(md, *args):
    r = subprocess.run(["pandoc", "-f", RD.FROM, "--lua-filter", str(FILTER), "--wrap=none", *args], input=md, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def lines(html):
    """The list's lines as "level text -> target"."""
    out, lv = [], 0
    for m in re.finditer(r"<ul>|</ul>|<li>(?:<a[^>]*href=\"([^\"]*)\"[^>]*>)?(.*?)(?=</a>|</li>|\n)", html.split("</div>")[0]):
        if m.group(0) == "<ul>":
            lv += 1
        elif m.group(0) == "</ul>":
            lv -= 1
        else:
            out.append((lv, re.sub(r"<[^>]*>", "", m.group(2)), m.group(1) or ""))
    return out


@unittest.skipUnless(shutil.which("pandoc"), "needs pandoc")
class Filter(unittest.TestCase):
    def test_numbers_links_and_added_items(self):
        got = lines(pandoc(TEXT.replace(" {++and Body++}", ""), "-t", "html5", "--number-sections"))
        self.assertEqual(got, [(1, "1. Life and Works", "#life-and-works"), (2, "1.1 Life", "#life"), (1, "2. Soul", "#soul"),
                               (1, "Bibliography", "#bibliography"), (1, "Academic Tools", "#academic-tools"), (1, "Friends", "")])

    def test_depth_and_no_numbers(self):
        got = lines(pandoc(TEXT.replace("#contents", '#contents depth="3"'), "-t", "html5"))
        self.assertIn((3, "Youth", "#youth"), got)
        self.assertEqual(got[0][1], "Life and Works")

    def test_word_styles(self):
        with tempfile.TemporaryDirectory() as d:
            pandoc(TEXT, "-t", "docx", "-o", d + "/a.docx")
            x = zipfile.ZipFile(d + "/a.docx").read("word/document.xml").decode("utf-8")
        self.assertEqual(re.findall(r'w:pStyle w:val="(TOC\d)"', x), ["TOC1", "TOC2", "TOC1", "TOC1", "TOC1", "TOC1"])

    def test_word_paragraphs_first_and_running(self):
        """Only the first paragraph after a heading, quote or table is flush; what follows it is Body Text."""
        md = ("A1.\n\nA2.\n\n::: {#contents}\n:::\n\n# H\n\nB1.\n\nB2.\n\n> Q.\n\nC1.\n\nC2.\n\n- x\n\nD1.\n\nD2.\n\n"
              "| a |\n|---|\n| 1 |\n\nE1.\n\n<!-- n -->\n\nE2.\n\n## I\n\nF1.\n\n::: {lang=la}\nF2.\n:::\n\nF3.\n")
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["pandoc", "-f", "markdown", "-L", str(FILTER.with_name("first-paragraph.lua")), "-L", str(FILTER), "-t", "docx", "-o", d + "/a.docx"],
                           input=md, text=True, check=True)
            x = zipfile.ZipFile(d + "/a.docx").read("word/document.xml").decode("utf-8")
        got = {}
        for p in re.findall(r"<w:p>.*?</w:p>", x, re.S):
            t, s = "".join(re.findall(r"<w:t[^>]*>([^<]*)", p)), re.search(r'w:pStyle w:val="(\w+)"', p)
            got[t] = s and s.group(1)
        self.assertEqual({k: got[k + "."] for k in ("A1", "B1", "C1", "E1", "F1")},
                         {"A1": "FirstParagraph", "B1": "FirstParagraph", "C1": "AfterQuote", "E1": "AfterTable", "F1": "FirstParagraph"})
        self.assertEqual({got[k + "."] for k in ("A2", "B2", "C2", "D1", "D2", "E2", "F2", "F3")}, {"BodyText"})

    def test_a_chapter_of_a_volume_lists_its_own(self):
        md = '# One\n\n::: {#contents scope="chapter"}\n:::\n\n## A\n\n### B\n\n# Two\n\n## C\n'
        self.assertEqual([x[:2] for x in lines(pandoc(md, "-t", "html5"))], [(1, "A"), (2, "B")])

    def test_no_number_under_an_unnumbered_heading(self):
        md = "# One\n\n# Bibliography {.unnumbered}\n\n## Primary\n\n### Older\n\n# Two\n\n## Part\n"
        nums = lambda t: re.findall(r'data-number="([\d.]+)"', pandoc(t, "-t", "html5", "--number-sections"))  # noqa: E731
        self.assertEqual(sorted(set(nums(md))), ["1", "2", "2.1"])
        self.assertEqual([x[1] for x in lines(pandoc("::: {#contents}\n:::\n\n" + md, "-t", "html5", "--number-sections"))],
                         ["1. One", "Bibliography", "Primary", "2. Two", "2.1 Part"])
        # an assembled volume: a chapter's title is unnumbered, its sections are not
        self.assertEqual(len(nums("---\nassembled-volume: true\n---\n\n# Chapter {.unnumbered}\n\n## A\n\n## B {.unnumbered}\n\n### C\n")), 1)

    def test_text_without_the_block_is_left_alone(self):
        self.assertEqual(pandoc("# A\n\n- x\n", "-t", "markdown"), "# A\n\n- x\n")


class S(FakeS):
    ROOT_OVERRIDE = True


@unittest.skipUnless(shutil.which("pandoc"), "needs pandoc")
class Views(VolumeCase):
    def setUp(self):
        super().setUp()
        self.v = {"path": str(self.root), "name": "t"}

    def test_edit_view_gets_the_list_only(self):
        r = WR.render_blocks(S, self.v, {"chapter": ["01-first"], "items": [json.dumps(["::: {#contents}\n- More\n:::\n\n# One\n\n# Two"])]})
        self.assertTrue(r["ok"], r)
        self.assertEqual([x[1].split(". ")[-1] for x in lines(r["html"][0])], ["One", "Two", "More"])
        self.assertNotIn("<h1", r["html"][0])

    def test_read_view(self):
        h = RD._body(self.root, "---\ntitle: x\nnumbered-headings: false\n---\n\n" + TEXT, None)
        self.assertEqual(lines(h)[0][1:], ("Life and Works", "#life-and-works"))
        self.assertIn("Soul", h)

    def test_the_web_page_gets_no_second_list(self):
        self.assertFalse(X._has_contents(self.root, "chapters/01-first.md"))
        p = self.root / "chapters/01-first.md"
        p.write_text(p.read_text(encoding="utf-8") + "\n::: {#contents}\n:::\n", encoding="utf-8")
        self.assertTrue(X._has_contents(self.root, "chapters/01-first.md"))


if __name__ == "__main__":
    unittest.main()
