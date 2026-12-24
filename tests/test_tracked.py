"""Word with tracked changes (tracked.py): the versions offered, the two files' texts, and saving the compared file."""
import io
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import send as SD  # noqa: E402
import tracked as TK  # noqa: E402
from tests.test_send import FakeS  # noqa: E402

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def docx(body: str, notes: str = "") -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", f"<w:document {NS}><w:body>{body}</w:body></w:document>")
        z.writestr("word/footnotes.xml", f"<w:footnotes {NS}>{notes}</w:footnotes>")
    return b.getvalue()


T = lambda s, t="t": f"<w:r><w:{t}>{s}</w:{t}></w:r>"  # noqa: E731
NOTE = '<w:footnote w:id="2"><w:p>{}</w:p></w:footnote>'
REF = '<w:r><w:footnoteReference w:id="2"/></w:r>'


class Tracked(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        r = self.root = Path(self.tmp.name)
        (r / "chapters").mkdir()
        (r / "sent" / "01-a").mkdir(parents=True)
        (r / "build" / "docx").mkdir(parents=True)
        (r / "style" / "defaults").mkdir(parents=True)
        (r / "project.yaml").write_text("name: Test\nchapters: chapters\n", encoding="utf-8")
        (r / "chapters" / "01-a.md").write_text("---\ntitle: A\n---\n\nThe {~~old~>new~~}{>>@Ann 2026-12-01<<} text.\n", encoding="utf-8")
        self.v = {"path": str(r), "name": "Test"}

    def sent(self, day: str, sha: str) -> str:
        n = f"202611{day}-120000-{sha}-bbbbbbbb.md"
        (self.root / "sent" / "01-a" / n).write_text("An {++extra ++}older{>>why<<} text.\n", encoding="utf-8")
        return "sent:" + n

    def test_the_version_marked_as_sent_comes_first(self):
        one, two = self.sent("01", "aaaaaaaa"), self.sent("20", "cccccccc")
        self.assertEqual(TK.choices(self.root, "01-a", "author", [])["since"], two)
        mark = time.mktime((2026, 11, 5, 12, 0, 0, 0, 0, -1))
        c = TK.choices(self.root, "01-a", "author", [{"ts": mark, "round": 1}])
        self.assertEqual((c["since"], c["versions"][0]["group"]), (one, "Last sent"))
        self.assertIn("round 1", c["versions"][0]["label"])

    def test_a_new_stage_is_not_a_change(self):
        f = self.root / "chapters" / "01-a.md"
        n = self.sent("20", "cccccccc")
        (self.root / "sent" / "01-a" / n[5:]).write_text(f.read_text().replace("title: A\n", "title: A\nstatus: x\n"))
        old = self.sent("01", "aaaaaaaa")
        f.write_text(f.read_text().replace("title: A\n", "title: A\nstatus: y\n"))
        c = TK.choices(self.root, "01-a", "author", [{"ts": time.time(), "round": 2}])
        self.assertEqual((c["since"], [v["group"] for v in c["versions"]]), (old, ["Files made to send"]))

    def test_a_version_with_the_same_text_is_not_offered(self):
        import hashlib
        self.sent("20", hashlib.sha1((self.root / "chapters" / "01-a.md").read_bytes()).hexdigest()[:8])
        self.assertEqual(TK.choices(self.root, "01-a", "author", []), {"versions": [], "since": ""})
        j = SD.build(FakeS, self.v, {k: [x] for k, x in {"chapter": "01-a", "to": "author", "fmt": "docx", "tracked": "1", "since": ""}.items()})
        self.assertFalse(j["ok"])

    def test_suggestions_are_out_of_the_old_text_and_in_the_new(self):
        cmd = TK.prepare(self.root, "01-a", self.sent("20", "cccccccc"), "author")
        self.assertEqual((self.root / "build/_since/01-a.md").read_text(), "An older text.\n")
        self.assertIn("The new text.", Path(cmd[cmd.index("--now") + 1]).read_text())
        self.assertTrue(os.path.exists(cmd[1]))
        with self.assertRaises(LookupError):
            TK.prepare(self.root, "01-a", "sent:../../x.md", "author")

    def test_the_names_of_changes_mode_work_too(self):
        n = self.sent("20", "cccccccc")
        text, vid, when = TK.resolve(self.root, "01-a", "sent")
        self.assertEqual(vid, n)
        self.assertIn("older", text)
        self.assertTrue(when)
        cmd = TK.prepare(self.root, "01-a", "sent", "clean", "x.csl", True)
        self.assertEqual(cmd[cmd.index("--csl") + 1], "x.csl")
        self.assertIn("--no-abstract", cmd)
        for v in ("seen", "baseline", "git:abcdef1"):
            with self.assertRaises(LookupError):
                TK.resolve(self.root, "01-a", v)

    def test_the_compared_file_is_tidied_and_checked(self):
        d = self.root / "build" / "docx"
        (d / "01-a-old.docx").write_bytes(docx(f"<w:p>{T('An old text.')}{REF}</w:p>", NOTE.format(T("See Plato."))))
        (d / "01-a-now.docx").write_bytes(docx(f"<w:p>{T('A new text.')}{REF}</w:p>", NOTE.format(T("See Proclus."))))
        body = (f'<w:ins w:id="9"><w:bookmarkStart w:id="1" w:name="x"/></w:ins><w:p><w:ins w:id="1">{T("A new")}</w:ins>'
                f'<w:del w:id="2">{T("An old", "delText")}</w:del>{T(" text.")}{REF}</w:p>')
        note = NOTE.format(f'{T("See ")}<w:ins w:id="3">{T("Proclus")}</w:ins><w:del w:id="4">{T("Plato", "delText")}</w:del>{T(".")}')
        j = TK.finish(self.root, "01-a", docx(body, note))
        self.assertEqual((j["ok"], j["exact"], j["changes"]), (True, True, 4))
        x = zipfile.ZipFile(self.root / j["output"]).read("word/document.xml").decode()
        self.assertLess(x.index("An old"), x.index("A new"))
        self.assertNotIn("<w:ins w:id=\"9\"", x)
        # a change in a note that is not marked is noticed
        self.assertFalse(TK.finish(self.root, "01-a", docx(body, NOTE.format(T("See Proclus."))))["exact"])
        self.assertFalse(TK.finish(self.root, "01-a", b"not a file")["ok"])
        self.assertEqual(len(TK.pair(self.root, "01-a", "A, round 1")), 2)

    def test_the_comparison_files_are_served(self):
        self.assertEqual(TK.static("_framework/dotnet.native.wasm")[1:], ("application/wasm", {"Content-Encoding": "gzip"}))
        self.assertIsNone(TK.static("_framework/../compare.js"))
        self.assertIsNotNone(TK.static("compare.js"))


if __name__ == "__main__":
    unittest.main()
