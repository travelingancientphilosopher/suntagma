"""The Send panel (send.py) and the Overview's Exchanges: the builds for each choice, the round count, and the stage change."""
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import overview as OV  # noqa: E402
import send as SD  # noqa: E402
import server  # noqa: E402


class FakeS:
    ID_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")


class Send(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.root = Path(self.tmp.name)
        (r / "chapters").mkdir()
        (r / "style" / "defaults").mkdir(parents=True)
        (r / "project.yaml").write_text("name: Test\nchapters: chapters\n", encoding="utf-8")
        (r / "chapters" / "01-a.md").write_text("---\ntitle: A\nstatus: editor-review-needed\nauthor:\n  - name: Ann Smith\n    email: ann@example.org\n---\n\nText.\n", encoding="utf-8")
        self.v = {"path": str(r), "name": "Test"}

    def tearDown(self):
        self.tmp.cleanup()

    def form(self, **k):
        return {a: [b] for a, b in k.items()}

    def test_builds_follow_the_choices(self):
        outs = lambda *a: [b[1] for b in SD.builds(server, self.root, "01-a", *a)]  # noqa: E731
        self.assertEqual(outs("author", "docx", True, True), ["build/docx/01-a-author.docx", "build/pdf/01-a.pdf"])
        self.assertEqual(outs("author", "docx", False, False), ["build/docx/01-a-clean.docx"])
        self.assertEqual(outs("editors", "docx", False, True), ["build/docx/01-a-internal.docx"])
        self.assertEqual(outs("press", "pdf", True, True), ["build/pdf/01-a.pdf", "build/docx/01-a-clean.docx"])
        with self.assertRaises(ValueError):
            SD.builds(server, self.root, "01-a", "press", "docx", False, False, {"csl": ["../x.csl"]})

    def test_layout_options_reach_the_files_that_are_sent(self):
        form = {"noabstract": ["1"], "bib": ["none"]}
        for c in SD.builds(server, self.root, "01-a", "author", "docx", True, True, form):
            self.assertIn("NOABSTRACT=1", " ".join(c[0]).upper().replace("TRUE", "1").replace("YES", "1"))

    def test_what_was_sent_is_kept_and_can_be_opened_again(self):
        f = self.root / "build" / "send" / "01-a" / "A, round 1.docx"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"first")
        rel = f.relative_to(self.root).as_posix()
        j = SD.done(FakeS, self.v, self.form(chapter="01-a", to="author", files=json.dumps([rel])))
        f.write_bytes(b"made again")
        got = SD.sent_files(self.root, SD.last(self.root, "01-a"))
        self.assertEqual([(x["path"], x["kind"]) for x in got], [("exports/sent/A, round 1.docx", "Word file")])
        self.assertEqual((self.root / got[0]["path"]).read_bytes(), b"first")
        SD.done(FakeS, self.v, self.form(chapter="01-a", to="author", undo=j["id"]))
        self.assertFalse((self.root / got[0]["path"]).exists())
        # a record from before copies were kept: its file counts only when it was not made again
        self.assertEqual(SD.sent_files(self.root, {"files": [rel], "ts": f.stat().st_mtime + 5})[0]["path"], rel)
        self.assertEqual(SD.sent_files(self.root, {"files": [rel], "ts": f.stat().st_mtime - 60}), [])

    def test_the_email_says_only_what_is_in_the_file(self):
        m = lambda f, **k: SD.email(self.root, "01-a", "author", 1, [f], **k)["body"]  # noqa: E731
        self.assertNotIn("comments", m("a.docx", comments=True))          # there are none in the text yet
        self.comment("REVIEW-AUTHOR")
        self.assertIn("with my comments", m("a.docx", comments=True))
        self.assertNotIn("comments", m("a.docx", comments=False))
        self.assertIn("marked with tracked changes", m("a.docx", tracked=True))
        self.assertNotIn("Word", m("a.pdf", comments=True, tracked=True))

    def comment(self, kind="REVIEW", more=""):
        f = self.root / "chapters" / "01-a.md"
        f.write_text(f.read_text(encoding="utf-8") + f'\n<!-- {kind} anchored to: "Text"\n- **Jo** (2026-01-01T10:00:00Z): why?\n-->\n' + more, encoding="utf-8")

    def people(self, *names):
        """The panel's choices for a paper with these authors, the user being Jo Me."""
        r = self.root / "p"
        r.mkdir(exist_ok=True)
        (r / "project.yaml").write_text("name: P\ntype: paper\n", encoding="utf-8")
        (r / "paper.md").write_text("---\ntitle: A\nauthor:\n" + "".join(f"  - name: {n}\n" for n in names) + "---\n\nText.\n\n"
                                    '<!-- REVIEW anchored to: "Text"\n- **Jo** (2026-01-01T10:00:00Z): why?\n-->\n', encoding="utf-8")
        pt = mock.patch("seen.me", lambda root: {"jo me"})
        pt.start()
        self.addCleanup(pt.stop)
        return r, SD.offer(r, "paper"), lambda to, **k: SD.email(r, "paper", to, 1, ["a.docx"], **k)["body"]

    def test_a_paper_offers_co_authors_only_when_it_has_some(self):
        for alone in (["Jo Me"], ["Jo M. Me"], []):                       # the only author is not a co-author, however the name is written
            _r, offer, mail = self.people(*alone)
            self.assertEqual(offer, ["colleague", "press"])
            self.assertIn("my paper", mail("colleague", comments=False))
            self.assertNotIn("comments so far", mail("colleague", comments=False))
            self.assertIn("comments so far", mail("colleague", comments=True))
        r, offer, mail = self.people("Jo Me", "Ann Smith", "Bo Lee")
        self.assertEqual(offer, ["coauthors", "colleague", "press"])
        self.assertTrue(mail("coauthors").startswith("Dear Ann and Bo,"))
        self.assertIn("our paper", mail("coauthors"))
        self.assertIn("our paper", mail("colleague"))
        self.assertNotIn("comments", mail("press"))
        self.assertEqual(SD.data(FakeS, {"path": str(r)}, {"chapter": ["paper"], "to": ["coauthors"]})["offer"], offer)

    def test_a_chapter_offers_its_author_and_other_editors(self):
        toc = self.root / "chapters" / "_toc.yaml"
        for me, editors, want in (("jo me", '"Jo Me"', ["author", "press"]), ("jo me", '"Jo Me", "Ann Bee"', ["author", "editors", "press"]),
                                  ("ann smith", '"Ann Smith"', ["press"])):
            toc.write_text(f"volume:\n  title: V\n  editors: [{editors}]\ncontents:\n  - 01-a\n", encoding="utf-8")
            with mock.patch("seen.me", lambda root, me=me: {me}):
                self.assertEqual(SD.offer(self.root, "01-a"), want)

    def test_what_a_word_file_carries_is_counted(self):
        self.comment()
        self.comment("REVIEW-AUTHOR", "\nA {++new++}{>>@Jo 2026-01-01<<} word {>>loose<<}.\n")
        m = SD.marks(self.root, "01-a")
        self.assertEqual((m["all"], m["author"], m["suggestions"], m["highlights"]), (3, 2, 1, 0))
        self.assertEqual(SD.marks(self.root, "01-a", True)["suggestions"], 0)
        self.comment(more="\nA ==marked== word.[^1]\n\n[^1]: And ==another==.\n\n<!-- ==not this== -->\n")
        self.assertEqual(SD.marks(self.root, "01-a")["highlights"], 2)

    def test_a_clean_word_file_has_no_loose_comments_either(self):
        self.comment(more="\nA word {>>loose<<}.\n")
        cmd = SD.builds(server, self.root, "01-a", "press", "docx", False, False)[0][0]
        self.assertEqual(cmd[1], "build/layout/01-a-clean.md")
        self.assertNotIn("loose", (self.root / cmd[1]).read_text(encoding="utf-8"))
        self.assertIn("loose", (self.root / "chapters" / "01-a.md").read_text(encoding="utf-8"))

    def test_rounds_count_and_the_stage_moves_to_the_author(self):
        self.assertEqual(SD.next_round(self.root, "01-a"), 1)
        (self.root / "sent" / "01-a").mkdir(parents=True)
        (self.root / "sent" / "01-a" / "20261101-120000-aaaaaaaa-bbbbbbbb.md").write_text("x", encoding="utf-8")
        self.assertEqual(SD.next_round(self.root, "01-a"), 2)             # sent once before the log existed
        j = SD.done(FakeS, self.v, self.form(chapter="01-a", to="author", **{"as": "word"}, files='["build/docx/01-a-author.docx"]'))
        self.assertTrue(j["ok"])
        self.assertEqual(j["round"], 2)
        self.assertEqual(j["stage"], "With author")
        self.assertIn("status: author-review", (self.root / "chapters" / "01-a.md").read_text())
        self.assertEqual(SD.next_round(self.root, "01-a"), 3)

    def test_a_mark_can_be_taken_back(self):
        f = self.root / "chapters" / "01-a.md"
        before = f.read_text()
        j = SD.done(FakeS, self.v, self.form(chapter="01-a", to="author", files="[]", round="1"))
        self.assertEqual((j["to"], j["round"]), ("Ann Smith", 1))
        self.assertTrue(SD.done(FakeS, self.v, self.form(chapter="01-a", to="author", undo=j["id"]))["ok"])
        self.assertEqual((SD.load_log(self.root), f.read_text()), ([], before))
        self.assertFalse(SD.done(FakeS, self.v, self.form(chapter="01-a", to="author", undo=j["id"]))["ok"])

    def test_the_attachments_have_names_a_person_understands(self):
        self.assertEqual(SD.file_stem(self.root, "01-a", "author", 2), "A, round 2")
        self.assertEqual(SD.file_stem(self.root, "01-a", "press", 1), "A")
        self.assertEqual(SD.file_stem(self.root, "01-a", "author", 2, "{author}: {title} ({round})"), "Smith A (2)")
        f = self.root / "build" / "docx" / "01-a-author.docx"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"x")
        j = SD.name(FakeS, self.v, self.form(chapter="01-a", to="author", round="2", files='["build/docx/01-a-author.docx"]'))
        self.assertEqual(j["files"], ["build/send/01-a/A, round 2.docx"])
        self.assertTrue((self.root / j["files"][0]).exists())

    def test_a_returned_file_is_known_by_its_title(self):
        import imports as IM
        (self.root / "chapters" / "02-b.md").write_text("---\ntitle: 'Damascius: On Being'\n---\n\nText.\n", encoding="utf-8")
        self.assertEqual(IM.guess_chapter(self.root, "Damascius On Being, round 1 [LV].docx", ["01-a", "02-b"]), ["02-b"])

    def test_the_email_names_the_author(self):
        m = SD.email(self.root, "01-a", "author", 2, ["build/docx/01-a-author.docx"])
        self.assertEqual(m["to"], [{"name": "Ann Smith", "email": "ann@example.org"}])
        self.assertIn("round 2", m["subject"])
        self.assertTrue(m["body"].startswith("Dear Ann,"))

    def test_exchanges(self):
        rows = [{"id": "01-a", "status": "editor-review-needed", "missing": False, "new": False}]
        x = OV.exchanges(self.root, rows)["01-a"]
        self.assertEqual((x["who"], x["wait"], x["act"]), ("You", "Your edit pass", "Send to…"))
        SD.done(FakeS, self.v, self.form(chapter="01-a", to="author", files="[]"))
        rows[0]["status"] = "author-review"
        x = OV.exchanges(self.root, rows)["01-a"]
        self.assertTrue(x["who"].startswith("The author, since "))
        self.assertEqual(x["act"], "Remind")
        self.assertTrue(x["last"].startswith("Sent ") and "round 1" in x["last"])
        self.assertLess(abs(SD.load_log(self.root)[-1]["ts"] - time.time()), 60)

    def test_a_returned_file_no_longer_needed_can_be_set_aside_and_back(self):
        import imports as IM
        IM.base(self.root).mkdir(parents=True, exist_ok=True)
        IM.save_log(self.root, [{"id": "e1", "chapter": "01-a", "state": "ready", "ts": time.time()},
                                {"id": "e2", "chapter": "01-a", "state": "applied", "ts": time.time()}])
        rows = [{"id": "01-a", "status": "editor-review-needed", "missing": False, "new": False}]
        self.assertEqual(OV.exchanges(self.root, rows)["01-a"]["act"], "Bring in")
        j = IM.dismiss(FakeS, self.v, self.form(chapter="01-a"))
        self.assertEqual(j["ids"], ["e1"])
        x = OV.exchanges(self.root, rows)["01-a"]
        self.assertEqual((x["wait"], x["act"], x["ready"]), ("Your edit pass", "Send to…", 0))
        IM.dismiss(FakeS, self.v, self.form(undo="1", ids="e1"))
        self.assertEqual(IM.entry(self.root, "e1")["state"], "ready")
        self.assertEqual(IM.entry(self.root, "e2")["state"], "applied")


if __name__ == "__main__":
    unittest.main()
