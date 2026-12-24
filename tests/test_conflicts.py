import unittest

from helpers import VolumeCase, FakeS
import blockmerge as BM
import conflicts as CF

BASE = "Intro paragraph.\n\nMiddle paragraph here.\n\nLast paragraph.\n"


def conflicted():
    a = BASE.replace("Middle paragraph here.", "Middle paragraph, mine.")
    b = BASE.replace("Middle paragraph here.", "Middle paragraph, theirs.")
    return BM.merge3(BASE, a, b)[0]


class Conflicts(VolumeCase):
    def test_find_reads_the_drivers_output(self):
        cs = CF.find(conflicted())
        self.assertEqual(len(cs), 1)
        self.assertEqual((cs[0]["a"], cs[0]["b"]), ("Middle paragraph, mine.", "Middle paragraph, theirs."))
        self.assertEqual((cs[0]["la"], cs[0]["lb"]), ("yours", "others"))

    def test_find_reads_gits_own_marks(self):
        raw = "Before.\n<<<<<<< HEAD\nours line\n=======\ntheirs line\n>>>>>>> branch\nAfter.\n"
        cs = CF.find(raw)
        self.assertEqual((len(cs), cs[0]["a"], cs[0]["b"]), (1, "ours line", "theirs line"))
        self.assertEqual(CF.apply(raw, {0: ("b", "")}), "Before.\ntheirs line\nAfter.\n")

    def test_choices(self):
        raw = conflicted()
        self.assertEqual(CF.apply(raw, {0: ("a", "")}), "Intro paragraph.\n\nMiddle paragraph, mine.\n\nLast paragraph.\n")
        self.assertEqual(CF.apply(raw, {0: ("b", "")}), "Intro paragraph.\n\nMiddle paragraph, theirs.\n\nLast paragraph.\n")
        both = CF.apply(raw, {0: ("both", "")})
        self.assertIn("Middle paragraph, mine.\n\nMiddle paragraph, theirs.\n\nLast paragraph.", both)
        self.assertEqual(CF.apply(raw, {0: ("custom", "Written by hand.")}), "Intro paragraph.\n\nWritten by hand.\n\nLast paragraph.\n")
        self.assertEqual(CF.apply(raw, {0: ("none", "")}), "Intro paragraph.\n\nLast paragraph.\n")

    def test_undecided_stays(self):
        raw = conflicted()
        self.assertEqual(CF.apply(raw, {}), raw)

    def test_two_conflicts_one_decided(self):
        base = "A.\n\nB.\n\nC.\n"
        a = base.replace("A.", "A mine.").replace("C.", "C mine.")
        b = base.replace("A.", "A theirs.").replace("C.", "C theirs.")
        raw = BM.merge3(base, a, b)[0]
        self.assertEqual(len(CF.find(raw)), 2)
        out = CF.apply(raw, {1: ("a", "")})
        self.assertEqual(len(CF.find(out)), 1)
        self.assertIn("C mine.", out)

    def test_sides_depend_on_a_rebase(self):
        self.assertEqual(CF.which_side("ours", False), "yours")
        self.assertEqual(CF.which_side("ours", True), "others")
        self.assertEqual(CF.which_side("theirs", True), "yours")
        self.assertEqual(CF.which_side("yours", True), "yours")

    def test_counts(self):
        self.ch().write_text(conflicted(), encoding="utf-8")
        self.assertEqual(CF.counts(self.root), {"01-first": 1})

    def test_page_and_resolve(self):
        v = {"path": str(self.root), "name": "t"}
        self.ch().write_text(conflicted(), encoding="utf-8")
        code, body = CF.page(FakeSWithNav, v, {})
        self.assertEqual(code, 200)
        self.assertIn(b"Middle paragraph, mine.", body)
        raw = self.text()
        form = {"chapter": ["01-first"], "sig": [CF.md5(raw)], "d0": ["b"]}
        CF.resolve(FakeSWithNav, v, form)
        self.assertEqual(CF.find(self.text()), [])
        self.assertIn("theirs", self.text())

    def test_stale_page_refused(self):
        v = {"path": str(self.root), "name": "t"}
        self.ch().write_text(conflicted(), encoding="utf-8")
        form = {"chapter": ["01-first"], "sig": ["not-the-sum"], "d0": ["a"]}
        CF.resolve(FakeSWithNav, v, form)
        self.assertEqual(len(CF.find(self.text())), 1)


class FakeSWithNav(FakeS):
    @staticmethod
    def nav(v, here):
        return ""

    @staticmethod
    def page(title, body):
        return f"<title>{title}</title>{body}".encode("utf-8")


class GitFlow(VolumeCase):
    git = True

    def test_resolving_in_a_half_done_sync_continues_it(self):
        import subprocess
        import volume as V
        root = self.root
        g = lambda *a, cwd=root: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)  # noqa: E731
        (root / ".gitattributes").write_text("chapters/*.md merge=blocks\n", encoding="utf-8")
        V.ensure_merge_driver(root)
        g("add", "-A"); g("commit", "-q", "-m", "attrs")
        import tempfile
        remote = tempfile.mkdtemp(prefix="volapp-remote-")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True)
        g("remote", "add", "origin", remote); g("push", "-q", "-u", "origin", "main")
        other = tempfile.mkdtemp(prefix="volapp-other-")
        subprocess.run(["git", "clone", "-q", remote, other], check=True, capture_output=True)
        g("config", "user.name", "Other", cwd=other); g("config", "user.email", "o@example.org", cwd=other)
        V.ensure_merge_driver(Path_(other))
        target = "second paragraph is longer"
        p_o = Path_(other) / "chapters" / "01-first.md"
        p_o.write_text(p_o.read_text().replace(target, "second paragraph is theirs"), encoding="utf-8")
        g("commit", "-aq", "-m", "other edit", cwd=other); g("push", "-q", cwd=other)
        self.ch().write_text(self.text().replace(target, "second paragraph is mine"), encoding="utf-8")
        g("commit", "-aq", "-m", "my edit")
        r = g("pull", "--rebase", "--autostash")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(CF.state(root), "rebase")
        cs = CF.find(self.text())
        self.assertEqual(len(cs), 1)
        # during a rebase the marks say who is who
        self.assertEqual((cs[0]["la"], cs[0]["lb"]), ("others", "yours"))
        new = CF.apply(self.text(), {0: ("b", "")})      # keep yours (the second side)
        self.ch().write_text(new, encoding="utf-8")
        msgs = CF.finish(root, "01-first")
        self.assertEqual(CF.state(root), "", msgs)
        self.assertIn("second paragraph is mine", self.text())

    def test_giving_up(self):
        self.assertEqual(CF.give_up(self.root), "Nothing is half-done.")


from pathlib import Path as Path_  # noqa: E402

if __name__ == "__main__":
    unittest.main()
