"""The commentary tied to the text both ways (commentary.py), and cross-references across the book (xrefs.py)."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import commentary as CM               # noqa: E402
import volumes as VOLS                # noqa: E402
import xrefs as XR                    # noqa: E402

APP = Path(__file__).resolve().parent.parent


class Commentary(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "dl"
        VOLS.scaffold_facing(self.root, "Diogenes Laertius, Lives", {
            "left": "grc", "right": "en", "left-editor": "A", "right-editor": "B", "part": "01-prologue",
            "text": "Τὸ τῆς φιλοσοφίας ἔργον ἔνιοί φασιν.\n\nΑἰγύπτιοι μὲν γὰρ Νείλου γενέσθαι παῖδα Ἥφαιστον.\n\nἀπὸ δὲ τούτου εἰς Ἀλέξανδρον."})
        self.com = self.root / "chapters" / "commentary.md"
        self.com.write_text('---\ntitle: "Commentary"\n---\n\n## Prologue\n\n### [1](#1) Τὸ τῆς φιλοσοφίας ἔργον {.lemma}\n\nThe opening.\n\n'
                            '### [3](#3) ἀπὸ … Ἀλέξανδρον {.lemma}\n\nTo Alexander.\n', encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_words_found(self):
        self.assertTrue(CM.found("Τὸ τῆς *φιλοσοφίας*", "Τὸ τῆς φιλοσοφίας ἔργον"))
        self.assertTrue(CM.found("ἀπὸ … Ἀλέξανδρον", "ἀπὸ δὲ τούτου εἰς Ἀλέξανδρον."))
        self.assertFalse(CM.found("Ἀλέξανδρον … ἀπὸ", "ἀπὸ δὲ τούτου εἰς Ἀλέξανδρον."))
        self.assertTrue(CM.found("they’re", "they're here"))

    def test_for_part_and_problems(self):
        got = CM.for_part(self.root, "text/01-prologue")
        self.assertEqual(sorted(got), ["1", "3"])
        self.assertEqual(got["1"][0]["side"], "left")
        self.assertEqual(got["3"][0]["plain"], "To Alexander.")
        self.assertEqual(CM.problems(self.root), [])
        self.com.write_text(self.com.read_text(encoding="utf-8").replace("Ἀλέξανδρον {", "Φίλιππον {").replace("[1](#1)", "[9](#9)"), encoding="utf-8")
        self.assertEqual(sorted((x["id"], x["problem"]) for x in CM.problems(self.root)), [("3", "words"), ("9", "gone")])

    def test_new_project_has_no_problems(self):
        root = self.tmp / "new"
        VOLS.scaffold_facing(root, "New", {"left": "ar", "right": "en"})
        com, text = root / "chapters" / "commentary.md", root / "text" / "01-text.ar.md"
        self.assertEqual(len(CM.lemmata(root)), 1)                       # the example note is there
        self.assertEqual(CM.problems(root), [])
        s = CM.FM.status(root, "text/01-text")
        self.assertEqual((s["paras"], s["missing_left"], s["missing_right"]), (1, 0, 0))
        sample = com.read_text(encoding="utf-8")
        com.write_text(sample.replace("The note on it.", "My own note."), encoding="utf-8")
        self.assertEqual(CM.problems(root), [])                          # no text yet: still nothing to find it in
        text.write_text(text.read_text(encoding="utf-8").replace("::: {#1}\n", "::: {#1}\nقال الحكيم\n"), encoding="utf-8")
        self.assertEqual(CM.FM.status(root, "text/01-text")["missing_right"], 1)
        self.assertEqual([x["problem"] for x in CM.problems(root)], ["words"])   # worked on, but on the example's words
        com.write_text(sample, encoding="utf-8")
        self.assertEqual(CM.problems(root), [])                          # the untouched example, beside a real text
        com.write_text(sample.replace(VOLS.LEMMA_SAMPLE[0], "قال الحكيم"), encoding="utf-8")
        self.assertEqual(CM.problems(root), [])
        text.write_text(text.read_text(encoding="utf-8").replace("قال الحكيم", ""), encoding="utf-8")
        self.assertEqual([x["problem"] for x in CM.problems(root)], ["words"])   # a real note whose words went

    def test_add_goes_in_book_order(self):
        j = CM.add(self.root, "2", "Ἥφαιστον", "Hephaestus.")
        self.assertTrue(j["ok"], j)
        self.assertEqual(j["chapter"], "commentary")
        text = self.com.read_text(encoding="utf-8")
        a, b, c = text.index("[1](#1)"), text.index("[2](#2) Ἥφαιστον {.lemma}\n\nHephaestus."), text.index("[3](#3)")
        self.assertTrue(a < b < c)
        self.assertNotIn("\n\n\n", text)
        self.assertFalse(CM.add(self.root, "99", "x", "")["ok"])

    def test_save_body(self):
        line = next(x["line"] for x in CM.lemmata(self.root) if x["id"] == "1")
        self.assertTrue(CM.save_body(self.root, "commentary", line, "1", "A new note,\nin two lines.")["ok"])
        self.assertIn("{.lemma}\n\nA new note,\nin two lines.\n\n### [3]", self.com.read_text(encoding="utf-8"))
        self.assertFalse(CM.save_body(self.root, "commentary", line, "3", "wrong lemma")["ok"])

    def test_remove(self):
        import undo as UN
        before = self.com.read_text(encoding="utf-8")
        line = next(x["line"] for x in CM.lemmata(self.root) if x["id"] == "1")
        self.assertFalse(CM.remove(self.root, "commentary", line, "3")["ok"])
        j = CM.remove(self.root, "commentary", line, "1")
        self.assertTrue(j["ok"] and j["undo"], j)
        text = self.com.read_text(encoding="utf-8")
        self.assertEqual(text, '---\ntitle: "Commentary"\n---\n\n## Prologue\n\n### [3](#3) ἀπὸ … Ἀλέξανδρον {.lemma}\n\nTo Alexander.\n')
        line = next(x["line"] for x in CM.lemmata(self.root) if x["id"] == "3")
        self.assertTrue(CM.remove(self.root, "commentary", line, "3")["ok"])
        self.assertTrue(self.com.read_text(encoding="utf-8").endswith("## Prologue\n"))
        self.assertEqual(CM.lemmata(self.root), [])
        UN.undo(self.root, UN.recent(self.root)[0]["id"])
        UN.undo(self.root, j["undo"], force=True)
        self.assertEqual(self.com.read_text(encoding="utf-8"), before)

    def test_new_commentary_chapter_when_none(self):
        self.com.unlink()
        (self.root / "contents.yaml").write_text((self.root / "contents.yaml").read_text(encoding="utf-8").replace("- chapters/commentary.md\n", ""), encoding="utf-8")
        self.assertTrue(CM.add(self.root, "1", "Τὸ τῆς", "")["ok"])
        self.assertTrue(self.com.exists())
        lines = (self.root / "contents.yaml").read_text(encoding="utf-8").split("\n")
        self.assertLess(lines.index("- chapters/commentary.md"), lines.index("- generate: bibliography"))

    def test_xref_targets_and_peek(self):
        (self.root / "chapters" / "introduction.md").write_text('---\ntitle: "Introduction"\n---\n\n# The sources {#sources}\n\nSotion first.\n\n'
                                                                'Here []{#pg-sotion} it is.\n', encoding="utf-8")
        t = XR.targets(self.root)
        kinds = {(x["kind"], x["id"]) for x in t}
        self.assertIn(("sec", "1"), kinds)
        self.assertIn(("heading", "sources"), kinds)
        self.assertIn(("mark", "sotion"), kinds)
        self.assertNotIn(("heading", "1-τὸ-τῆς-φιλοσοφίας-ἔργον"), kinds)          # a lemma's heading is not offered
        p = XR.peek(self.root, "1")
        self.assertEqual((p["kind"], p["part"]), ("sec", "text/01-prologue"))
        self.assertIn("φιλοσοφίας", p["left"])
        h = XR.peek(self.root, "pg-sources")
        self.assertEqual((h["kind"], h["chapter"], h["snippet"]), ("heading", "introduction", "Sotion first."))
        self.assertFalse(XR.peek(self.root, "nothing")["ok"])

    def test_auto_id(self):
        self.assertEqual(XR.auto_id("Prologue (1.1–5)"), "prologue-1.15")
        self.assertEqual(XR.auto_id("1. *The* Sources"), "the-sources")


class Pages(unittest.TestCase):
    """What the pages are given: the facing page's commentary pieces, the Edit view's peek and table editor."""
    def test_facing_page(self):
        src = (APP / "facing.py").read_text(encoding="utf-8")
        for k in ("data-f=lem", "function paintLem", "/commentary/add", "Add commentary note", "function xrefHere", "embed=1"):
            self.assertIn(k, src)

    def test_writer_page(self):
        import writer as WR
        for k in ("/xref/peek", "function sbsOpen", "/commentary/check", "/static/tabled.js", "TabEd.mount", "book:CFG.paper?null:A('/xref/targets')"):
            self.assertIn(k, WR.PAGE)

    def test_read_page(self):
        import reader as RD
        for k in ("/static/xpeek.js", "XPeek.init", "function rsideDraw", "place:'side'", "Side panel"):
            self.assertIn(k, RD.PAGE)
        js = (APP / "xpeek.js").read_text(encoding="utf-8")
        for k in ("/xref/peek", "/commentary/check", "Side by side", "Open in the text"):
            self.assertIn(k, js)
        self.assertIn('"/static/xpeek.js"', (APP / "server.py").read_text(encoding="utf-8"))

    def test_tabled_shape(self):
        js = (APP / "tabled.js").read_text(encoding="utf-8")
        for k in ("function parse", "function serialize", "Row below", "Column to the right", "First row is a header", "Edit as Markdown"):
            self.assertIn(k, js)

    def test_tables_at_the_cursor_and_undo(self):
        import writer as WR
        js = (APP / "tabled.js").read_text(encoding="utf-8")
        for k in ("Select the whole table", "Delete the table", "function select()", "goTo(old)"):
            self.assertIn(k, js)
        for k in ("function tableAt(md)", "function caretKeep()", "function tableCut(w)", "function tablePaste(e)", "function histAway(e)", "md:ns.map(mdNow)"):
            self.assertIn(k, WR.PAGE)
        body = WR.PAGE.split("function table(){", 1)[1].split("</script>", 1)[0]
        self.assertNotIn("load())", body)            # reading the page again would empty the undo history


JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")


@unittest.skipUnless(JSC.exists(), "needs macOS's JavaScriptCore shell")
class TableEditor(unittest.TestCase):
    """tabled.js's Markdown side, run in macOS's own JavaScript shell (no Node needed)."""
    def run_js(self, body: str) -> str:
        import subprocess
        f = Path(tempfile.mkdtemp()) / "t.js"
        self.addCleanup(shutil.rmtree, f.parent, ignore_errors=True)
        f.write_text("var window={};var document={getElementById:()=>null};load(" + repr(str(APP / "tabled.js")) + ");var T=window.TabEd;" + body, encoding="utf-8")
        return subprocess.run([str(JSC), str(f)], capture_output=True, text=True, timeout=30).stdout

    def test_round_trip_and_edits(self):
        out = self.run_js(r"""var t=T.parse("| A | B |\n|:--|--:|\n| x \\| y | 2 |");print(JSON.stringify([t.hdr,t.align,t.rows]));
t.rows[1][0]='new | pipe';t.rows.push(['','3']);print(T.serialize(t));
print(T.parse('just words'));var h=T.parse('|   |   |\n|---|---|\n| a | b |');print(h.hdr+' '+h.rows.length);print(T.serialize(h));""")
        lines = out.split("\n")
        self.assertEqual(lines[0], '[true,["l","r"],[["A","B"],["x \\\\| y","2"]]]')
        self.assertEqual(lines[1:5], ["| A           | B   |", "|:------------|----:|", "| new \\| pipe | 2   |", "|             | 3   |"])
        self.assertEqual(lines[5], "null")
        self.assertEqual(lines[6], "false 1")
        self.assertEqual(lines[7:10], ["|     |     |", "|-----|-----|", "| a   | b   |"])


if __name__ == "__main__":
    unittest.main()
