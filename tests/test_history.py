"""Saved versions: the timeline, an opened row, and restoring without losing anything."""
import subprocess
import tempfile
import shutil
import time
import unittest
from pathlib import Path

from helpers import FakeS, VolumeCase, needs_pandoc3
import facing as FC
import history as HI
import safesave as SV
import undo as UN
import versions as VS
import volumes as VOLS


class S(FakeS):
    ROOT_OVERRIDE = True
    nav = staticmethod(lambda v, h: "")
    page = staticmethod(lambda t, b: b.encode())


def commit(root, msg):
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-q", "-m", msg], cwd=root, check=True)


def q(**kw):
    return {k: [x] for k, x in kw.items()}


class Words(unittest.TestCase):
    def test_plain_words(self):
        for a, c, want in (("edited commentary in Write", "commentary", "Edited"), ("rejected a suggestion in commentary", "commentary", "Rejected a suggestion"),
                           ("edited 01-p.en.md", "01-p.en", "Edited"), ("page and type settings", "", "Changed page and type"),
                           ("started section 4 in 01-p.en.md", "01-p.en", "Started section 4"), ("undo: edited 01-first in Write", "01-first", "Took back: edited"),
                           ("undo: undo: edited 01-first in Write", "01-first", "Put back again: edited"), ("restored 01-first to commit abc (x)", "01-first", "Restored an earlier version"),
                           ("edited a paragraph of 01-first", "01-first", "Edited a paragraph")):
            self.assertEqual(HI.words(a, c), want)


class Journal(VolumeCase):
    def test_the_text_a_change_left_survives_a_change_from_outside(self):
        p = self.ch()
        one = UN.write(self.root, p, b"one\n", "a", "01-first")
        p.write_bytes(b"from outside\n")
        UN.write(self.root, p, b"two\n", "b", "01-first")
        ents = {e["id"]: e for e in UN.recent(self.root)}
        self.assertEqual(UN.text_after(self.root, ents[one]), (b"one\n", True))

    def test_an_older_journal_without_that_copy_says_so(self):
        p = self.ch()
        one = UN.write(self.root, p, b"one\n", "a", "01-first")
        shutil.rmtree(self.root / "build" / "undo" / "last")
        p.write_bytes(b"from outside\n")
        UN.write(self.root, p, b"two\n", "b", "01-first")
        ent = next(e for e in UN.recent(self.root) if e["id"] == one)
        self.assertEqual(UN.text_after(self.root, ent), (b"from outside\n", False))
        self.assertFalse(HI.restore(S, {"path": str(self.root), "name": "t"}, q(id="edit:" + one))["ok"])

    def test_undoing_a_new_file_takes_it_away_again(self):
        p = self.ch("09-new")
        uid = UN.write(self.root, p, b"x\n", "a", "09-new")
        self.assertTrue(UN.undo(self.root, uid)[0])
        self.assertFalse(p.exists())
        self.assertTrue(UN.undo(self.root, UN.recent(self.root)[0]["id"])[0])
        self.assertEqual(p.read_bytes(), b"x\n")


class Volume(VolumeCase):
    git = True

    def setUp(self):
        super().setUp()
        self.v = {"path": str(self.root), "name": "t"}

    def back_in_time(self, uid, secs):
        ents = UN._load(self.root)
        for e in ents:
            if e["id"] == uid:
                e["ts"] -= secs
        UN._save(self.root, ents)

    def test_edits_stand_under_the_version_they_went_into(self):
        subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-q", "--amend", "--no-edit", "--date=2026-01-01T10:00:00"], cwd=self.root, check=True,
                       env={"GIT_COMMITTER_DATE": "2026-01-01T10:00:00", "PATH": __import__("os").environ["PATH"]})
        t = self.text()
        a = UN.write(self.root, self.ch(), (t + "\nOne.\n").encode(), "edited 01-first in Write", "01-first")
        self.back_in_time(a, 100)
        commit(self.root, "Second round")
        b = UN.write(self.root, self.ch(), (t + "\nTwo.\n").encode(), "edited 01-first in Write", "01-first")
        ents = UN._load(self.root)
        ents[-1]["ts"] += 5
        UN._save(self.root, ents)
        g = HI.timeline(self.root)["groups"]
        self.assertEqual([(x["version"] or {}).get("title") for x in g], [None, "Second round", "start"])
        self.assertEqual([[e["id"] for e in x["edits"]] for x in g], [[b], [a], []])
        self.assertEqual([e["act"] for x in g for e in x["edits"]], ["undo", "restore"])
        self.assertEqual(g[1]["version"]["text"], "First chapter")
        self.assertEqual(HI.timeline(self.root, "c:02-second")["groups"][0]["edits"], [])

    def test_restore_keeps_what_was_there(self):
        first = self.text()
        a = UN.write(self.root, self.ch(), (first + "\nOne.\n").encode(), "edited", "01-first")
        UN.write(self.root, self.ch(), (first + "\nTwo.\n").encode(), "edited more", "01-first")
        self.ch().write_text(first + "\nTyped in another program.\n", encoding="utf-8")
        r = HI.restore(S, self.v, q(id="edit:" + a, which="before"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.text(), first)
        self.assertTrue(UN.undo(self.root, r["undo"])[0])
        self.assertIn("Typed in another program.", self.text())
        self.assertTrue(HI.restore(S, self.v, q(id="edit:" + a))["ok"])
        self.assertIn("One.", self.text())

    def test_a_window_open_on_the_older_text_saves_into_the_restored_one(self):
        first = self.text()
        a = UN.write(self.root, self.ch(), first.replace("It has two sentences.", "It has many sentences.").encode(), "edited", "01-first")
        shown = self.text()                                 # what the other window has
        HI.restore(S, self.v, q(id="edit:" + a, which="before"))
        text, merged = SV.merge(shown, shown.replace("came after the Lyceum closed", "came later"), self.text())
        self.assertTrue(merged)
        self.assertIn("It has two sentences.", text)
        self.assertIn("came later", text)

    def test_not_while_there_are_conflicts_to_settle(self):
        a = UN.write(self.root, self.ch(), b"x\n", "edited", "01-first")
        self.ch().write_bytes(b"<<<<<<< yours\na\n=======\nb\n>>>>>>> theirs\n")
        self.assertFalse(HI.restore(S, self.v, q(id="edit:" + a, which="before"))["ok"])

    def test_a_version_of_a_renamed_file(self):
        subprocess.run(["git", "mv", "chapters/01-first.md", "chapters/01-prima.md"], cwd=self.root, check=True)
        commit(self.root, "Renamed")
        start = HI.commits(self.root, HI.Names(self.root))[-1]
        self.assertIn("chapters/01-prima.md", [f[0] for f in start["files"]])
        f = HI.find(self.root, "git:" + start["sha"], "c:01-prima")
        self.assertIn(b"Plato", f["files"]["chapters/01-prima.md"][1])

    def test_a_change_can_be_loaded_and_exported_like_a_version(self):
        first = self.text()
        a = UN.write(self.root, self.ch(), (first + "\nOne.\n").encode(), "edited", "01-first")
        self.assertEqual(VS.load(self.root, "01-first", f"edit:{a}:before")[0], first)
        self.assertIn("One.", VS.load(self.root, "01-first", f"edit:{a}:after")[0])
        with self.assertRaises(LookupError):
            VS.load(self.root, "02-second", f"edit:{a}:after")

    def test_settings_show_old_and_new_values(self):
        p = self.root / "project.yaml"
        t = p.read_text(encoding="utf-8")
        a = UN.write(self.root, p, (t + "page:\n  size: 12pt   # a note\n").encode(), "page and type settings")
        code, body = HI.entry(S, self.v, q(id="edit:" + a))
        self.assertEqual(code, 200)
        self.assertIn("Page and type › Text size", body.decode())
        self.assertIn("<td>12pt</td>", body.decode())

    def test_bibliography_entries(self):
        p = self.root / "bib" / "volume.bib"
        a = UN.write(self.root, p, p.read_text().replace("{2000}", "{2004}").encode() + b"\n@book{new1,\n  author = {New, A.},\n  title = {More},\n  year = {2020}\n}\n", "added new1 from Zotero")
        body = HI.entry(S, self.v, q(id="edit:" + a))[1].decode()
        self.assertIn("<td>2000</td><td>2004</td>", body)
        self.assertIn("@new1", body)

    @needs_pandoc3
    def test_an_opened_chapter(self):
        a = UN.write(self.root, self.ch(), self.text().replace("two sentences", "three sentences").encode(), "edited", "01-first")
        for view, has in (("changes", 'class="ins"'), ("before", "two sentences"), ("after", "three sentences")):
            code, body = HI.entry(S, self.v, q(id="edit:" + a, view=view))
            self.assertEqual(code, 200)
            self.assertIn(has, body.decode())
        self.assertEqual(HI.entry(S, self.v, q(id="edit:gone"))[0], 404)

    def test_a_rejected_suggestion_shows_what_went(self):
        self.assertEqual(HI.settled("A {++new ++}word.\n", "A word.\n"), "A new word.\n")
        self.assertEqual(HI.settled("A {++new ++}word.\n", "A new word.\n"), "A word.\n")


class Translation(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "p"
        VOLS.scaffold_facing(self.root, "Psellos", {"left": "grc", "right": "en", "part": "01-p", "text": "Α λόγος.\n\nΒ λόγος."})
        self.lf, self.rf = FC.FM.part_files(self.root, "text/01-p", FC.FM.settings(self.root))
        self.rf.write_text(self.rf.read_text(encoding="utf-8") + "\n::: {#1}\nWord one.\n:::\n\n::: {#2}\nWord two.\n:::\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        commit(self.root, "Start")
        self.v = {"path": str(self.root), "name": "p"}

    def test_edits_of_a_translation_are_listed_with_their_sections(self):
        r = FC.save(S, self.v, q(part="01-p", side="right", id="2", text="Another word."))
        self.assertTrue(r["ok"], r)
        e = HI.timeline(self.root)["groups"]
        e = next(x for g in e for x in g["edits"])
        self.assertEqual((e["secs"], e["what"], e["act"]), ("§ 2", "Edited", "undo"))
        self.assertTrue(e["text"].endswith(", English"))

    def test_the_contents_are_recorded_too(self):
        ents = FC.FM.read_contents(self.root)
        FC._put_contents(self.root, ents[:-1])
        ent = UN.recent(self.root)[0]
        body = HI.entry(S, self.v, q(id="edit:" + ent["id"]))[1].decode()
        self.assertIn("<del>Index locorum</del>", body)
        self.assertTrue(HI.restore(S, self.v, q(id="edit:" + ent["id"], which="before"))["ok"])
        self.assertEqual(len(FC.FM.read_contents(self.root)), len(ents))

    @needs_pandoc3
    def test_a_version_restores_both_sides(self):
        was = self.lf.read_bytes(), self.rf.read_bytes()
        sha = HI.commits(self.root, HI.Names(self.root))[0]["sha"]
        self.lf.write_text(self.lf.read_text(encoding="utf-8").replace("Β λόγος", "Γ λόγος"), encoding="utf-8")
        self.rf.write_text(self.rf.read_text(encoding="utf-8").replace("Word two", "Word three"), encoding="utf-8")
        commit(self.root, "Both")
        new = HI.commits(self.root, HI.Names(self.root))[0]["sha"]
        rows = HI.facing_rows(S, self.v, q(id="git:" + new, view="changes"))
        self.assertEqual([r["id"] for r in rows["rows"] if r["n"]], ["2"])
        self.assertEqual(rows["only"], "")
        r = HI.restore(S, self.v, q(id="git:" + sha, t="f:01-p"))
        self.assertEqual(len(r["undo"].split(",")), 2)
        self.assertEqual((self.lf.read_bytes(), self.rf.read_bytes()), was)


if __name__ == "__main__":
    unittest.main()
