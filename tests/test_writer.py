"""Write mode: the chapter as blocks, splitting and adding paragraphs, removing one, saving the whole file."""
import json
import unittest

from helpers import VolumeCase, FakeS
import reader as RD
import writer as WR


class S(FakeS):
    ROOT_OVERRIDE = True


class Write(VolumeCase):
    def setUp(self):
        super().setUp()
        self.v = {"path": str(self.root), "name": "t"}

    def blocks(self):
        d = WR.data(S, self.v, {"chapter": ["01-first"]})
        self.assertTrue(d["ok"] and d["lossless"], d)
        return d

    def find(self, d, kind, start=""):
        return next(b for b in d["blocks"] if b["kind"] == kind and b["md"].startswith(start))

    def test_blocks_and_kinds(self):
        d = self.blocks()
        kinds = [b["kind"] for b in d["blocks"]]
        self.assertEqual(kinds, ["front", "heading", "para", "comment", "para", "note"])
        c = self.find(d, "comment")
        self.assertEqual((c["c"]["who"], c["c"]["text"], c["idx"]), ("Anna", "Which dialogue do you mean?", 0))
        self.assertEqual(self.find(d, "note")["key"], "n1")
        self.assertEqual(self.find(d, "heading")["level"], 1)

    def test_split_keeps_the_comment_with_the_first_half(self):
        d = self.blocks()
        p = self.find(d, "para", "The first")
        r = WR.split(S, self.v, {"chapter": ["01-first"], "n": [str(p["n"])], "sig": [p["sig"]],
                                 "first": ["The first paragraph says something about Plato and the Academy.[^n1]"],
                                 "second": ["It has two sentences."]})
        self.assertTrue(r["ok"], r)
        t = self.text()
        self.assertIn("the Academy.[^n1]\n\n<!-- REVIEW anchored to: \"something about Plato\"", t)
        self.assertIn("-->\n\nIt has two sentences.\n\nThe second paragraph", t)
        self.assertEqual(self.blocks()["blocks"][r["new"]]["md"], "It has two sentences.")

    def test_new_paragraph_after_the_last_one_keeps_the_file_ending(self):
        d = self.blocks()
        p = self.find(d, "para", "The second")
        r = WR.split(S, self.v, {"chapter": ["01-first"], "n": [str(p["n"])], "sig": [p["sig"]], "second": ["A new *last* paragraph."]})
        self.assertTrue(r["ok"], r)
        t = self.text()
        self.assertIn("Lyceum closed.\n\nA new *last* paragraph.\n\n[^n1]: A note", t)
        self.assertTrue(t.endswith("[@plato2000].\n"))

    def test_a_stale_paragraph_is_refused(self):
        d = self.blocks()
        p = self.find(d, "para", "The first")
        self.ch().write_text(self.text().replace("two sentences", "2 sentences"), encoding="utf-8")
        r = WR.split(S, self.v, {"chapter": ["01-first"], "n": [str(p["n"])], "sig": [p["sig"]], "second": ["x"]})
        self.assertFalse(r["ok"])

    def test_remove_takes_its_notes_along(self):
        d = self.blocks()
        p = self.find(d, "para", "The first")
        r = WR.delete(S, self.v, {"chapter": ["01-first"], "n": [str(p["n"])], "sig": [p["sig"]]})
        self.assertTrue(r["ok"], r)
        t = self.text()
        self.assertNotIn("The first paragraph", t)
        self.assertNotIn("[^n1]:", t)
        self.assertEqual(r["notes_dropped"], ["n1"])
        self.assertIn("Which dialogue do you mean?", t)          # comment threads are never removed with a paragraph
        self.assertTrue(r["undo"])

    def test_whole_file_save_is_guarded_and_counts_lost_comments(self):
        raw = WR.raw(S, self.v, {"chapter": ["01-first"]})
        r = WR.save_all(S, self.v, {"chapter": ["01-first"], "sig": ["nope"], "body": ["x"]})
        self.assertFalse(r["ok"])
        new = RD.REVIEW_RE.sub("", raw["body"])
        r = WR.save_all(S, self.v, {"chapter": ["01-first"], "sig": [raw["sig"]], "body": [new]})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["comments_lost"], 1)
        self.assertNotIn("REVIEW", self.text())

    def test_comment_on_selected_words(self):
        d = self.blocks()
        p = self.find(d, "para", "The second")
        r = WR.add_comment(S, self.v, {"chapter": ["01-first"], "n": [str(p["n"])], "sig": [p["sig"]], "phrase": ["of the   Lyceum"],
                                       "text": ["Which Lyceum?\nAristotle's, presumably."], "author": ["1"]})
        self.assertTrue(r["ok"], r)
        t = self.text()
        self.assertRegex(t, r'Lyceum closed\.\n\n<!-- REVIEW-AUTHOR anchored to: "of the Lyceum"\n- \*\*.+\*\* \(\d{4}-[^)]*\): Which Lyceum\?\n  Aristotle\'s, presumably\.\n-->\n\n\[\^n1\]')
        _, cs = RD.parse_comments(t)
        self.assertEqual([c["anchor"] for c in cs], ["something about Plato", "of the Lyceum"])
        self.assertTrue(cs[1]["author_facing"])
        self.assertEqual(self.blocks()["blocks"][p["n"] + 1]["kind"], "comment")

    def test_comment_on_a_later_occurrence_keeps_which_one(self):
        p = self.find(self.blocks(), "para", "The second")
        r = WR.add_comment(S, self.v, {"chapter": ["01-first"], "n": [str(p["n"])], "sig": [p["sig"]], "phrase": ["the"],
                                       "occ": ["2"], "text": ["This one."]})
        self.assertTrue(r["ok"], r)
        t = self.text()
        self.assertIn('<!-- REVIEW anchored to: "the" (2)\n', t)
        _, cs = RD.parse_comments(t)
        self.assertEqual([(c["anchor"], c["occ"]) for c in cs], [("something about Plato", 1), ("the", 2)])

    def test_comment_from_read_view(self):
        p = self.find(self.blocks(), "para", "The second")
        r = RD.comment_new(S, self.v, {"chapter": ["01-first"], "n": [str(p["n"])], "phrase": ["of the Lyceum"], "text": ["From Read."]})
        self.assertTrue(r["ok"], r)
        _, cs = RD.parse_comments(self.text())
        self.assertEqual([c["anchor"] for c in cs], ["something about Plato", "of the Lyceum"])
        n = self.find(self.blocks(), "note")
        self.assertFalse(RD.comment_new(S, self.v, {"chapter": ["01-first"], "n": [str(n["n"])], "phrase": ["x"], "text": ["y"]})["ok"])

    def test_thread_reply_and_resolve_from_write_mode(self):
        c = self.find(self.blocks(), "comment")
        self.assertEqual([e["text"] for e in c["c"]["entries"]], ["Which dialogue do you mean?"])
        r = RD.comment_action(S, self.v, {"chapter": ["01-first"], "idx": [str(c["idx"])], "sig": [c["c"]["csig"]], "action": ["reply"], "text": ["The Republic."]})
        self.assertTrue(r["ok"], r)
        c = self.find(self.blocks(), "comment")
        self.assertEqual(c["c"]["entries"][1]["text"], "The Republic.")
        r = RD.comment_action(S, self.v, {"chapter": ["01-first"], "idx": [str(c["idx"])], "sig": [c["c"]["csig"]], "action": ["resolve"]})
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.find(self.blocks(), "comment")["c"]["resolved"])

    # ---- the continuous document: the page sends every block in order
    def doc(self, items, sig=None):
        import json
        return WR.save_doc(S, self.v, {"chapter": ["01-first"], "sig": [sig or self.blocks()["sig"]], "items": [json.dumps(items)]})

    def test_doc_unchanged_is_left_alone(self):
        d, before = self.blocks(), self.text()
        r = self.doc([{"n": b["n"]} for b in d["blocks"] if b["kind"] != "hidden"])
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.text(), r["undo"]), (before, ""))

    def test_doc_new_paragraph_after_one_with_a_comment_and_a_style_change(self):
        d = self.blocks()
        items = []
        for b in d["blocks"]:
            items.append({"n": b["n"]})
            if b["md"].startswith("The first"):
                c = next(x for x in d["blocks"] if x["kind"] == "comment")
                items.append({"n": c["n"]})                     # the thread stays with its paragraph
                items.append({"md": "A paragraph typed after Return."})
            if b["kind"] == "heading":
                items[-1]["md"] = "## " + b["md"].lstrip("# ")  # Heading 1 made Heading 2
        items = [x for k, x in enumerate(items) if x not in items[:k]]
        r = self.doc(items)
        self.assertTrue(r["ok"], r)
        t = self.text()
        self.assertIn("\n## ", t)
        self.assertIn("-->\n\nA paragraph typed after Return.\n\nThe second paragraph", t)
        self.assertTrue(all(m and m["sig"] for m in r["map"]))
        new = self.blocks()["blocks"][r["map"][items.index({"md": "A paragraph typed after Return."})]["n"]]
        self.assertEqual(new["md"], "A paragraph typed after Return.")

    def test_doc_deleted_paragraph_keeps_its_comment_and_unsent_blocks_keep_their_place(self):
        d = self.blocks()
        first = self.find(d, "para", "The first")
        items = [{"n": b["n"]} for b in d["blocks"] if b["n"] != first["n"] and b["kind"] != "comment"]
        r = self.doc(items)
        self.assertTrue(r["ok"], r)
        t = self.text()
        self.assertNotIn("The first paragraph", t)
        self.assertIn("Which dialogue do you mean?", t)           # a comment thread is never dropped by typing
        self.assertTrue(t.endswith("[@plato2000].\n"))

    def test_doc_edit_moves_the_comment_anchor_and_stale_is_refused(self):
        d = self.blocks()
        first = self.find(d, "para", "The first")
        items = [{"n": b["n"]} if b["n"] != first["n"] else {"n": b["n"], "md": first["md"].replace("something about Plato", "a word on Plato")}
                 for b in d["blocks"]]
        r = self.doc(items, sig="nope")
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("stale"))
        r = self.doc(items)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["moved"])
        self.assertNotIn('anchored to: "something about Plato"', self.text())

    def test_page_renders(self):
        code, body = WR.page(S, self.v, "01-first")
        self.assertEqual(code, 200)
        self.assertIn(b'"chapter": "01-first"', body)
        self.assertEqual(WR.page(S, self.v, "../x")[0], 404)


class PlainCommentsAndBlocks(VolumeCase):
    """What the Edit view shows besides paragraphs: rules, plain <!-- comments -->, text right under one, pictures."""
    BODY = ("---\ntitle: T\n---\n\nWords by Athanassiadi<!-- or 200? -->, 19.\n\n<!-- what about Photius? -->\n- one\n    - two [x]\n\n"
            "---\n\n<!-- CHANGE untracked: new paragraph found -->\n\n<!-- a --> starts here.\n\n---\n## Under a rule\n\nLast.\n\n<!-- end -->\n")

    def setUp(self):
        super().setUp()
        self.ch().write_text(self.BODY, encoding="utf-8")
        self.v = {"path": str(self.root), "name": "t"}

    def blocks(self):
        return WR.data(FakeS, self.v, {"chapter": ["01-first"]})

    def post(self, f, **k):
        return f(FakeS, self.v, {a: [str(b)] for a, b in dict(k, chapter="01-first").items()})

    def test_kinds(self):
        got = [(b["kind"], b.get("what")) for b in self.blocks()["blocks"]]
        self.assertEqual(got, [("front", None), ("para", None), ("source", "comment"), ("source", "list"), ("source", "rule"), ("hidden", None),
                               ("para", None), ("source", "mixed"), ("para", None), ("source", "comment")])
        self.assertTrue(self.blocks()["lossless"])

    def test_saving_leaves_the_list_right_under_its_comment(self):
        d = self.blocks()
        items = [{"n": b["n"]} for b in d["blocks"] if b["kind"] != "hidden"]
        items[1]["md"] = "New words."
        self.assertTrue(self.post(WR.save_doc, sig=d["sig"], items=json.dumps(items))["ok"])
        self.assertEqual(self.text(), self.BODY.replace("Words by Athanassiadi<!-- or 200? -->, 19.", "New words."))

    def test_a_comment_in_a_sentence_becomes_a_thread(self):
        b = self.blocks()["blocks"][1]
        r = self.post(WR.add_comment, n=1, sig=b["sig"], phrase="Athanassiadi", text="or 200?", en=1, esig=b["sig"], ebody="Words by Athanassiadi, 19.")
        self.assertTrue(r["ok"], r)
        self.assertIn('Words by Athanassiadi, 19.\n\n<!-- REVIEW anchored to: "Athanassiadi"\n', self.text())
        self.assertNotIn("<!-- or 200? -->", self.text())

    def test_a_comment_between_paragraphs_becomes_a_thread(self):
        B = self.blocks()["blocks"]
        r = self.post(WR.add_comment, n=8, sig=B[8]["sig"], phrase="Last", text="end", en=9, esig=B[9]["sig"], ebody="")
        self.assertTrue(r["ok"], r)
        self.assertRegex(self.text(), r'Last\.\n\n<!-- REVIEW anchored to: "Last"\n[^\n]*: end\n-->\n$')
        self.assertFalse(self.post(WR.add_comment, n=1, sig=B[1]["sig"], phrase="x", text="x", en=2, esig="stale", ebody="")["ok"])

    def test_pictures_only_from_the_project(self):
        (self.root / "a.png").write_bytes(b"png")
        self.assertEqual(WR.picture(self.v, "a.png"), (b"png", "image/png"))
        out = self.root.parent / (self.root.name + "-out.png")
        out.write_bytes(b"x")
        self.addCleanup(out.unlink)
        for bad in ("../" + out.name, str(out), "project.yaml", "", "none.png"):
            self.assertIsNone(WR.picture(self.v, bad), bad)


if __name__ == "__main__":
    unittest.main()
