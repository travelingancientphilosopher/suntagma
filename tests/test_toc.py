import unittest

from helpers import VolumeCase
import toced as TC
import overview as OV


class ContentsEditor(VolumeCase):
    def test_parts_order_short_titles_and_titles(self):
        r = TC.read(self.root)
        self.assertTrue(r["ok"], r)
        self.assertEqual([[c["id"] for c in g["chapters"]] for g in r["groups"]], [["01-first", "02-second"]])
        data = {"sig": r["sig"], "groups": [{"part": None, "chapters": [{"id": "02-second"}]},
                                            {"part": "I. A part", "chapters": [{"id": "01-first", "short": "First, short"}]}],
                "titles": {"01-first": "A New Title"}}
        s = TC.save(self.root, data)
        self.assertTrue(s["ok"], s)
        toc = (self.root / "chapters" / "_toc.yaml").read_text(encoding="utf-8")
        self.assertIn('contents:\n  - 02-second\n  - part: "I. A part"\n    chapters:\n      - {id: 01-first, short-title: "First, short"}\n', toc)
        self.assertIn('title: "Test volume"', toc)                         # the volume block is untouched
        self.assertIn("title: A New Title", self.text("01-first").split("---")[1])
        again = TC.read(self.root)
        self.assertEqual(again["groups"][1]["chapters"][0]["short"], "First, short")
        self.assertFalse(TC.save(self.root, data)["ok"])                   # an old signature is refused

    def test_a_round_trip_changes_nothing(self):
        p = self.root / "chapters" / "_toc.yaml"
        p.write_text(p.read_text().replace("contents:\n  - 01-first\n  - 02-second\n",
                     'contents:\n  - 01-first\n  - part: "II"\n    chapters:\n      - {id: 02-second, short-title: "Two, b"}      # note\n'), encoding="utf-8")
        before = p.read_text()
        r = TC.read(self.root)
        TC.save(self.root, {"sig": r["sig"], "groups": r["groups"]})
        self.assertEqual(p.read_text(), before)


class Stages(VolumeCase):
    def test_renamed_and_added_stages(self):
        self.assertEqual(OV.stage("in-progress", self.root)[0], "Editing")
        r = OV.save_stages(self.root, [{"id": "stub", "label": "Not started"}, {"id": "in-progress", "label": "Copyediting"}, {"id": "proofs", "label": "Proofs"}])
        self.assertTrue(r["ok"], r)
        self.assertEqual(OV.stage("in-progress", self.root)[0], "Copyediting")
        self.assertEqual(OV.stage("proofs", self.root)[0], "Proofs")
        self.assertEqual([s["id"] for s in OV.stages_of(self.root)], ["stub", "in-progress", "proofs"])
        self.assertFalse(OV.save_stages(self.root, [{"id": "bad id", "label": "x"}])["ok"])

    def test_colors_waits_and_old_files(self):
        r = OV.save_stages(self.root, [{"id": "stub", "label": "Not started"}, {"id": "in-progress", "label": "A, b: “c” # d", "color": "teal", "waits": "me"}])
        self.assertTrue(r["ok"], r)
        s = OV.stages_of(self.root)[1]
        self.assertEqual((s["label"], s["color"], s["waits"]), ("A, b: “c” # d", "teal", "me"))
        (self.root / "stages.yaml").write_text('# old form\nstub: "Not begun"\nauthor-review: Out   # note\nproofs:\nin-progress: {label: Typing, color: nope}\n', encoding="utf-8")
        got = [(x["id"], x["label"], x["color"], x["waits"]) for x in OV.stages_of(self.root)]
        self.assertEqual(got, [("stub", "Not begun", "gray", "nobody"), ("author-review", "Out", "blue", "other"), ("proofs", "Proofs", "purple", "nobody"), ("in-progress", "Typing", "amber", "nobody")])

    def test_a_stage_in_use_asks_where_its_chapters_go(self):
        keep = [{"id": "stub", "label": "Not started"}, {"id": "done", "label": "Done"}]
        before = self.text("01-first")
        r = OV.save_stages(self.root, keep)
        self.assertFalse(r["ok"])
        self.assertEqual([(x["id"], x["n"]) for x in r["inuse"]], [("in-progress", 1)])
        self.assertFalse((self.root / "stages.yaml").exists())             # refused: nothing was written
        r = OV.save_stages(self.root, keep, {"in-progress": "done"})
        self.assertEqual(r["moved"], ["01-first"])
        self.assertEqual(self.text("01-first"), before.replace("status: in-progress", "status: done"))
        self.assertIn("status: stub", self.text("02-second"))
        self.assertFalse(OV.save_stages(self.root, keep + [{"id": "x", "label": "done"}])["ok"])      # the same name twice

    def test_defaults_by_type(self):
        self.assertEqual([s["label"] for s in OV.default_stages("paper")], ["Drafting", "Revising", "With co-author", "Submitted", "Revisions", "Accepted"])
        self.assertEqual([s["label"] for s in OV.default_stages("facing")], ["Not started", "Translating", "Revising", "Checking", "Done"])
        self.assertEqual([s["id"] for s in OV.stages_of(self.root)], ["stub", "ingested", "in-progress", "editor-review-needed", "author-review", "editor-final", "done"])
        self.assertEqual(OV.stage_of("editor-review-needed", self.root)["waits"], "me")


if __name__ == "__main__":
    unittest.main()
