import subprocess
import unittest

from helpers import VolumeCase
import versions as VS


class Versions(VolumeCase):
    git = True

    def commit(self, msg):
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-q", "-m", msg], cwd=self.root, check=True)

    def test_timeline_and_load(self):
        old = self.text("02-second")
        (self.root / "chapters" / ".baselines").mkdir()
        (self.root / "chapters" / ".baselines" / "02-second.md").write_text(old, encoding="utf-8")
        (self.root / "sent" / "02-second").mkdir(parents=True)
        (self.root / "sent" / "02-second" / "20260101-1200-ab-cd.md").write_text("sent text\n", encoding="utf-8")
        self.ch("02-second").write_text(old + "\nAn addition.\n", encoding="utf-8")
        self.commit("Add something")
        tl = VS.timeline(self.root, "02-second")
        kinds = [t["kind"] for t in tl]
        self.assertEqual(kinds.count("now"), 1)
        for k in ("baseline", "sent", "git"):
            self.assertIn(k, kinds)
        git_id = next(t["id"] for t in tl if t["kind"] == "git" and t["title"] == "Add something")
        self.assertIn("An addition.", VS.load(self.root, "02-second", git_id)[0])
        self.assertEqual(VS.load(self.root, "02-second", "baseline")[0], old)
        self.assertEqual(VS.load(self.root, "02-second", "sent:20260101-1200-ab-cd.md")[0], "sent text\n")

    def test_export_a_saved_version_as_markdown(self):
        from helpers import FakeS
        old = self.text("02-second")
        self.ch("02-second").write_text(old + "\nLater words.\n", encoding="utf-8")
        sha = next(t["id"] for t in VS.timeline(self.root, "02-second") if t["kind"] == "git")
        r = VS.export(FakeS, {"path": str(self.root), "name": "t"}, {"chapter": ["02-second"], "vid": [sha], "fmt": ["md"]})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["path"].startswith("build/versions/02-second@"))
        self.assertEqual((self.root / r["path"]).read_text(encoding="utf-8"), old)
        self.assertIn("Later words.", self.text("02-second"))       # the chapter itself is not touched
        self.assertFalse(VS.export(FakeS, {"path": str(self.root), "name": "t"}, {"chapter": ["02-second"], "vid": ["git:zz"], "fmt": ["md"]})["ok"])

    def test_save_a_version_commits_content_only(self):
        from helpers import FakeS
        V = {"path": str(self.root), "name": "t"}
        self.assertTrue(VS.save(FakeS, V, {"label": ["x"]}).get("nothing"))      # nothing changed yet
        self.ch("02-second").write_text(self.text("02-second") + "\nNew words.\n", encoding="utf-8")
        (self.root / "stray-notes.txt").write_text("x", encoding="utf-8")
        (self.root / "TODO.md").write_text("# To do\n\n- [ ] Ask the press\n", encoding="utf-8")
        r = VS.save(FakeS, V, {"label": ["Before the second round"]})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["files"], 2)                                            # the chapter and TODO.md
        titles = [t["title"] for t in VS.timeline(self.root, "02-second") if t["kind"] == "git"]
        self.assertIn("Before the second round", titles)
        st = subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True, text=True).stdout
        self.assertIn("stray-notes.txt", st)                                       # stray files are left out

    def test_bad_ids_are_refused(self):
        for vid in ("sent:../../project.yaml", "git:not-a-sha", "baseline", "nonsense"):
            with self.assertRaises(LookupError):
                VS.load(self.root, "02-second", vid)

    def test_restore_is_undoable(self):
        import undo as UN
        from helpers import FakeS

        class S(FakeS):
            nav = staticmethod(lambda v, h: "")
            page = staticmethod(lambda t, b: b.encode())
        before = self.text("02-second")
        self.ch("02-second").write_text(before + "\nTemporary.\n", encoding="utf-8")
        self.commit("Temp")
        sha = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=self.root, capture_output=True, text=True).stdout.strip()
        v = {"path": str(self.root), "name": "t"}
        VS.restore(S, v, {"chapter": ["02-second"], "vid": [f"git:{sha}"]})
        self.assertEqual(self.text("02-second"), before)
        ent = UN.recent(self.root)[0]
        UN.undo(self.root, ent["id"])
        self.assertIn("Temporary.", self.text("02-second"))


if __name__ == "__main__":
    unittest.main()


class ImportReviewPage(VolumeCase):
    def test_a_ready_import_opens(self):
        """Regression: the review page once failed at once (a local name hid the paths module), so Changes never loaded."""
        import imports as IM
        from helpers import FakeS

        class S(FakeS):
            nav = staticmethod(lambda v, h: "")
            page = staticmethod(lambda t, b: b.encode())
        d = IM.base(self.root) / "02-second" / "x1"
        d.mkdir(parents=True)
        (d / "reviewed.md").write_text(self.text("02-second"), encoding="utf-8")
        IM.save_log(self.root, [{"id": "x1", "chapter": "02-second", "file": "back.docx", "dir": d.relative_to(self.root).as_posix(),
                                 "state": "ready", "base_md5": IM.md5(self.ch("02-second"))}])
        code, body = IM.review_page(S, {"path": str(self.root), "name": "t"}, "x1")
        self.assertEqual(code, 200)
        self.assertIn(b"nothing to apply", body)


class ChangesMarkup(unittest.TestCase):
    def test_a_paragraph_made_a_quote_stays_a_quote(self):
        """Regression: the added "> " went inside the change markup and showed as a literal ">"."""
        import reader as RD
        import reviewunits as RU
        P = RU.plan("Before.\n\nDe natura deorum, 1, 6: many.\n", "Before.\n\n> *De natura deorum*, 1, 6: many.\n")
        old = RD._inline
        RD._inline = lambda t, r, e: t
        try:
            md = RD.marked_texts(P, None, None)[0]
        finally:
            RD._inline = old
        self.assertIn("\n\n> ", md)
        self.assertIn("[*De natura deorum*]{.ins}", md)


class RestoreOriginal(VolumeCase):
    def test_restore_one_change_and_undo(self):
        import reader as RD
        import reviewunits as RU
        import undo as UN
        old = self.text("02-second")
        base = self.root / "chapters" / ".baselines"
        base.mkdir()
        (base / "02-second.md").write_text(old, encoding="utf-8")
        paras = [p for p in old.split("\n\n") if p and p[0].isalpha()]
        a, b = paras[0], paras[1]
        new = old.replace(a, a.replace(a.split()[0], "CHANGED", 1), 1).replace(b, b + " Added words.", 1)
        self.ch("02-second").write_text(new, encoding="utf-8")
        PL = RU.plan(old, new)
        first = next(u for u in PL.units if "CHANGED" in u.new)
        self.assertFalse(RD.restore_changes(self.root, "02-second", "baseline", [first.id], "stale")["ok"])
        r = RD.restore_changes(self.root, "02-second", "baseline", [first.id], RD.md5(new))
        self.assertTrue(r["ok"], r)
        now = self.text("02-second")
        self.assertNotIn("CHANGED", now)
        self.assertIn("Added words.", now)
        self.assertTrue(UN.undo(self.root, r["undo"])[0])
        self.assertEqual(self.text("02-second"), new)
