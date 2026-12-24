"""Help shows each kind of project only what concerns it, and text the app shows has its typed dashes as they print."""
import re
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import helppages as HP
from texchars import dashes


class S:                                                     # a stand-in for the server module
    TOKEN = "t"
    e = staticmethod(lambda s: str(s))
    page = staticmethod(lambda t, b: (t + b).encode())
    nav = staticmethod(lambda v, h: "")


class Help(unittest.TestCase):
    def project(self, kind):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        (Path(d.name) / "project.yaml").write_text(f"name: X\ntype: {kind}\n", encoding="utf-8")
        return {"name": "x", "path": d.name}

    def test_every_page_for_every_kind(self):
        for kind in ("volume", "paper", "facing"):
            v = self.project(kind)
            index = HP.help_page(S, v).decode()
            self.assertEqual("/help/translation" in index, kind == "facing")
            keys = re.findall(r"/help/(\w+)\?", index)
            self.assertEqual(keys[-1], "markdown")
            for k in keys:
                html = HP.guide_page(S, v, k).decode()
                self.assertNotRegex(html, r"\{(?:Q|the|The|bib|stages)\}|<!--/?if", (kind, k))
                self.assertNotRegex(re.sub(r"(?s)<(pre|code)>.*?</\1>|<style>.*?</style>|<!--.*?-->", "", html), r"---", (kind, k))

    def test_the_project_s_own_words(self):
        paper, volume = (HP.guide_page(S, self.project(k), "references").decode() for k in ("paper", "volume"))
        self.assertIn("paper-library.bib", paper)
        self.assertIn("bib/volume.bib", volume)
        self.assertNotIn("Asks for the author", HP.guide_page(S, self.project("paper"), "comments").decode())

    def test_without_a_project(self):
        self.assertIn("Getting started", HP.help_page(S, None).decode())


class Dashes(unittest.TestCase):
    def test_as_they_print(self):
        self.assertEqual(dashes("Being --- and time, 10--20, a-b"), "Being \u2014 and time, 10\u201320, a-b")

    def test_marks_are_left_alone(self):
        for t in ("<!-- a -->", "&lt;!-- a --&gt;", "{--gone--}", "-----", "", None):
            self.assertEqual(dashes(t), t or "")


if __name__ == "__main__":
    unittest.main()
