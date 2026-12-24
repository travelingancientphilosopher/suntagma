"""The To do screen: TODO.md as a checklist, and the items the app finds by itself."""
import time
import unittest
from unittest import mock

from helpers import VolumeCase, FakeS
import todo as TD


class S(FakeS):
    ROOT_OVERRIDE = True


REPORT = {"chapters": [
    {"id": "01-first", "number": 1, "title": "First chapter", "status": "editor-review-needed", "authors": ["A. Author"], "unlinked_citations": 2},
    {"id": "02-second", "number": 2, "title": "Second chapter", "status": "author-review", "authors": ["Bea Bauer"], "last_sent": "2026-11-28"},
    {"id": "03-third", "number": 3, "title": "Third chapter", "status": "missing", "authors": ["Carl Cato"]},
]}


class Checklist(VolumeCase):
    def test_add_creates_the_file_and_parses_tags(self):
        TD.add(self.root, "Ask CUP about running heads @1 #anna", today="2026-11-28")
        t = (self.root / "TODO.md").read_text(encoding="utf-8")
        self.assertTrue(t.startswith("# To do\n"))
        self.assertIn("- [ ] Ask CUP about running heads @1 #anna (added 2026-11-28)\n", t)
        [it] = TD.read_items(self.root)
        self.assertEqual((it["text"], it["people"], it["at"], it["added"], it["done"]),
                         ("Ask CUP about running heads @1 #anna", ["anna"], ["1"], "2026-11-28", False))

    def test_new_items_go_after_the_last_item_and_keep_other_text(self):
        (self.root / "TODO.md").write_text("# Ours\n\nSome notes.\n\n- [x] old one\n\n## Later\n\nprose\n", encoding="utf-8")
        TD.add(self.root, "new one", today="2026-12-01")
        t = (self.root / "TODO.md").read_text(encoding="utf-8")
        self.assertIn("- [x] old one\n- [ ] new one (added 2026-12-01)\n\n## Later\n\nprose\n", t)

    def test_toggle_remove_clear(self):
        TD.add(self.root, "one")
        TD.add(self.root, "two")
        a, b = TD.read_items(self.root)
        self.assertTrue(TD.toggle(self.root, a["line"], a["sig"])["ok"])
        self.assertTrue(TD.read_items(self.root)[0]["done"])
        self.assertTrue(TD.remove(self.root, b["line"], b["sig"])["ok"])
        self.assertEqual(len(TD.read_items(self.root)), 1)
        self.assertEqual(TD.clear_done(self.root)["removed"], 1)
        self.assertEqual(TD.read_items(self.root), [])

    def test_a_changed_line_is_refused(self):
        TD.add(self.root, "one")
        [a] = TD.read_items(self.root)
        p = self.root / "TODO.md"
        p.write_text(p.read_text(encoding="utf-8").replace("one", "one, edited elsewhere"), encoding="utf-8")
        self.assertFalse(TD.toggle(self.root, a["line"], a["sig"])["ok"])

    def test_the_line_is_found_again_after_lines_moved(self):
        TD.add(self.root, "one")
        [a] = TD.read_items(self.root)
        p = self.root / "TODO.md"
        p.write_text("Intro line\n\n" + p.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertTrue(TD.toggle(self.root, a["line"], a["sig"])["ok"])
        self.assertTrue(TD.read_items(self.root)[0]["done"])

    def test_tags_are_not_headings_or_urls(self):
        [it] = TD.parse("- [ ] see https://x.org/a#frag and # heading and #bob, also mail@host.org\n")
        self.assertEqual((it["people"], it["at"]), (["bob"], []))


class Automatic(VolumeCase):
    def setUp(self):
        super().setUp()
        self.v = {"path": str(self.root), "name": "t"}
        p = mock.patch.object(TD, "report", lambda S_, root, fresh=False: REPORT)
        p.start()
        self.addCleanup(p.stop)
        m = mock.patch.object(TD, "me", lambda root: ["me", "tester", "tester", "tester"])
        m.start()
        self.addCleanup(m.stop)

    def items(self):
        return TD.items(S, self.v)

    def test_what_needs_you_and_what_waits(self):
        d = self.items()
        you = {x["kind"] for x in d["items"] if x["group"] == "you"}
        self.assertTrue({"stage", "comment", "citation", "todo", "highlight"} <= you, you)
        texts = [x["text"] for x in d["items"]]
        self.assertIn("Answer Anna: “Which dialogue do you mean?”", texts)
        self.assertIn("TODO in the text: “check the dates.”", texts)
        wait = [x for x in d["items"] if x["group"] == "wait"]
        self.assertEqual([x["kind"] for x in wait], ["author", "missing"])
        self.assertTrue(wait[0]["text"].startswith("Bauer: author review of Second chapter"), wait[0])
        self.assertTrue(wait[0]["src"].startswith("Sent 28 Nov · "), wait[0])
        self.assertEqual(wait[1]["text"], "Cato: Third chapter")
        # comments, highlights and citations have tabs of their own: not counted here
        self.assertEqual(d["count"], len([x for x in d["items"] if x["group"] == "you" and x["kind"] not in TD.ELSEWHERE]))

    def test_a_todo_mark_can_be_taken_out_of_the_text(self):
        import issues as IS
        m = next(x for x in self.items()["items"] if x["kind"] == "todo")["mark"]
        r = IS.act(S, self.v, {"action": ["todo_done"], **{k: [str(x)] for k, x in m.items()}})
        self.assertTrue(r["ok"], r)
        self.assertNotIn("todo", {x["kind"] for x in self.items()["items"]})

    def test_a_thread_you_answered_last_is_not_for_you(self):
        ch = self.ch()
        ch.write_text(ch.read_text(encoding="utf-8").replace(
            "Which dialogue do you mean?\n", "Which dialogue do you mean?\n  - **Tester** (2026-01-02T10:00:00Z): The Phaedo.\n"), encoding="utf-8")
        self.assertNotIn("comment", {x["kind"] for x in self.items()["items"]})

    def test_checklist_items_mine_and_others(self):
        TD.add(self.root, "Check the index @2")
        TD.add(self.root, "Proofread the front matter #anna")
        d = self.items()
        man = {x["text"]: x for x in d["items"] if x["manual"]}
        self.assertEqual(man["Check the index"]["cid"], "02-second")
        self.assertEqual(man["Check the index"]["who"], "me")
        self.assertEqual(man["Proofread the front matter #anna"]["who"], "anna")
        self.assertEqual(d["people"], ["anna"])

    def test_everyone_on_the_project_is_offered(self):
        e = {p["name"]: p["tag"] for p in TD.items(S, self.v, everyone=True)["everyone"]}
        self.assertEqual(e, {"Ed Itor": "EdItor", "A. Author": "A.Author", "B. Author": "B.Author", "Carl Cato": "CarlCato"})
        self.assertEqual(self.items()["everyone"], [])

    def test_what_is_given_to_someone_else_waits_on_them(self):
        for t in ("one #EdItor", "two #cato", "three #author", "four #me #EdItor", "five #tester"):
            TD.add(self.root, t)
        ch = self.ch()
        ch.write_text(ch.read_text(encoding="utf-8") + "\nTODO: look this up #CarlCato\n", encoding="utf-8")
        d = self.items()
        man = {x["text"].split()[0]: (x["group"], x["who"]) for x in d["items"] if x["manual"]}
        self.assertEqual(man, {"one": ("wait", "editor"), "two": ("wait", "carlcato"), "three": ("wait", "author"),      # two Authors: nobody's
                               "four": ("you", "me"), "five": ("you", "me")})
        self.assertIn(("wait", "carlcato"), [(x["group"], x["who"]) for x in d["items"] if x["kind"] == "todo"])
        self.assertEqual(d["labels"]["carlcato"], "Carl Cato")

    def test_me_is_saved_as_your_name(self):
        def add(t):
            self.assertTrue(TD.act(S, self.v, {"op": ["add"], "text": [t]})["ok"])
            return TD.read_items(self.root)[-1]["text"]
        with mock.patch.object(TD, "roster", lambda root, rep: [{"name": "Ed Itor", "tag": "EdItor", "me": True}]):
            self.assertEqual(add("mine #me, not #meg"), "mine #EdItor, not #meg")
            x = [x for x in self.items()["items"] if x["manual"]][-1]
            self.assertEqual((x["group"], x["who"]), ("you", "me"))
        with mock.patch.object(TD, "roster", lambda root, rep: []):
            self.assertEqual(add("mine #me"), "mine #Tester")
            with mock.patch.object(TD, "me", lambda root: ["me"]):          # no name known yet
                self.assertEqual(add("mine #me"), "mine #me")

    def test_ticking_an_automatic_item_hides_it_until_it_changes(self):
        x = next(i for i in self.items()["items"] if i["kind"] == "citation")
        TD.set_hidden(self.root, x["key"], x["sig"], True)
        y = next(i for i in self.items()["items"] if i["key"] == x["key"])
        self.assertTrue(y["done"])
        REPORT["chapters"][0]["unlinked_citations"] = 3
        try:
            z = next(i for i in self.items()["items"] if i["key"] == x["key"])
            self.assertFalse(z["done"])
        finally:
            REPORT["chapters"][0]["unlinked_citations"] = 2

    def test_a_returned_word_file_shows_until_imported(self):
        rd = self.root / "_reference" / "Author-Returns"
        rd.mkdir(parents=True)
        (rd / "02-second_Bauer.docx").write_bytes(b"PK fake")
        d = self.items()
        ret = [x for x in d["items"] if x["key"].startswith("ret:")]
        self.assertEqual(len(ret), 1)
        self.assertEqual(ret[0]["cid"], "02-second")
        import imports as IM
        IM.save_log(self.root, [{"id": "ab12", "chapter": "02-second", "file": "02-second_Bauer.docx", "size": 7, "ts": time.time(), "state": "applied"}])
        self.assertFalse([x for x in self.items()["items"] if x["key"].startswith("ret:")])


if __name__ == "__main__":
    unittest.main()
