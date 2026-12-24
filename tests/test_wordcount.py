"""Word counts: text and notes in the sidebar, the bibliography as it prints (refcount.py, status_report.split_text)."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import VolumeCase, needs_pandoc3

import engine as E
import reader as RD
import refcount as RC

SPLIT = ("import sys,json;sys.path[:0]=[%r,%r];import status_report as R;print(json.dumps(R.split_text(sys.stdin.read())))"
         % (str(E.ENGINE / "scripts/checks"), str(E.ENGINE / "scripts/common")))


class Counts(VolumeCase):
    def test_notes_after_the_bibliography_are_notes(self):
        md = "Text here.[^1]\n\n# Bibliography\n\nPlato, Republic.\n\n[^1]: A short note.\n"
        r = subprocess.run([sys.executable, "-c", SPLIT], input=md, capture_output=True, text=True, cwd=self.root)
        text, notes, typed = json.loads(r.stdout)
        self.assertEqual((text.strip(), [n.strip() for n in notes]), ("Text here.[^1]", ["A short note."]))
        self.assertIn("Plato, Republic.", typed)
        self.assertNotIn("short note", typed)

    @needs_pandoc3
    def test_a_work_counts_in_every_chapter_that_lists_it(self):
        a = RC.counts(self.root)
        self.assertTrue(a["ok"], a)
        self.assertGreaterEqual(a["chapters"]["01-first"], 3)
        self.assertEqual(a["chapters"]["02-second"], 0)
        p = self.ch("02-second")
        p.write_text(p.read_text(encoding="utf-8").replace("status: stub\n", "status: stub\nnocite: '@*'\n"), encoding="utf-8")
        b = RC.counts(self.root)["chapters"]
        self.assertEqual(b["02-second"], b["01-first"])

    @needs_pandoc3
    def test_a_translation_prints_one_list(self):
        r = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, r, ignore_errors=True)
        (r / "text").mkdir()
        (r / "project.yaml").write_text("type: facing\nleft: grc\nright: en\nbibliography: library.bib\n", encoding="utf-8")
        (r / "library.bib").write_text("@book{plato2000,\n  author = {Plato},\n  title = {Republic},\n  year = {2000}\n}\n", encoding="utf-8")
        (r / "text/01-a.grc.md").write_text("::: {#1}\nlogos\n:::\n", encoding="utf-8")
        (r / "text/01-a.en.md").write_text("::: {#1}\nreason [@plato2000]\n:::\n", encoding="utf-8")
        (r / "contents.yaml").write_text("- facing: text/01-a\n", encoding="utf-8")
        self.assertEqual(RC.counts(r)["total"], 0)
        (r / "contents.yaml").write_text("- facing: text/01-a\n- generate: bibliography\n", encoding="utf-8")
        self.assertGreaterEqual(RC.counts(r)["total"], 3)


@unittest.skipUnless(shutil.which("node"), "needs node")
class Rule(unittest.TestCase):
    def test_the_page_finds_split_lists_and_counts_accents_in_their_word(self):
        src = RD.PAGE[RD.PAGE.index("function wcounts()"):]
        for sel in ("div#refs", 'div[id^="refs_"]', "div#contents"):
            self.assertIn(sel, src)
        rx = re.search(r"t\.match\((/.*?/gu)\)", src).group(1)
        js = "const n=t=>(t.match(%s)||[]).length;console.log([n('κατα\\u0300 λόγον'),n('neo-Platonic don\\u2019t'),n('– . –')].join())" % rx
        self.assertEqual(subprocess.run(["node", "-e", js], capture_output=True, text=True).stdout.strip(), "2,2,0")


if __name__ == "__main__":
    unittest.main()
