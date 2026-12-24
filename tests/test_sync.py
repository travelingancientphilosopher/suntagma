"""The Sync button (sync.py): bring in first, never push then; share only the ticked files; never offer build output,
drafts, merged copies or untracked sent/ snapshots; a renamed text is one change; few plain rows, sorted by default."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sync as SY  # noqa: E402


def git(cwd, *a):
    env = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@x")
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, env=env, check=True).stdout


class Sync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.remote = t / "remote.git"
        git(t, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.me, self.other = t / "me", t / "other"
        git(t, "clone", "-q", str(self.remote), str(self.me))
        for d in (self.me,):
            git(d, "config", "user.name", "Me")
            git(d, "config", "user.email", "me@x")
            (d / "chapters").mkdir()
            (d / "project.yaml").write_text("name: T\nchapters: chapters\n", encoding="utf-8")
            (d / "chapters" / "01-a.md").write_text("One.\n", encoding="utf-8")
            (d / "chapters" / "02-b.md").write_text("Two.\n", encoding="utf-8")
            git(d, "add", "-A")
            git(d, "commit", "-q", "-m", "start")
            git(d, "push", "-q", "-u", "origin", "main")
        git(t, "clone", "-q", str(self.remote), str(self.other))
        git(self.other, "config", "user.name", "Other Person")
        git(self.other, "config", "user.email", "o@x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_offers_only_shareable_files_and_chapters_start_unticked(self):
        m = self.me
        (m / "chapters" / "01-a.md").write_text("One, edited.\n", encoding="utf-8")
        (m / "chapters" / "01-a_merged.md").write_text("x", encoding="utf-8")
        (m / "bib" / "drafts").mkdir(parents=True)
        (m / "bib" / "drafts" / "x.bib").write_text("x", encoding="utf-8")
        (m / "bib" / "volume.bib").write_text("@book{a,}\n", encoding="utf-8")
        (m / "build").mkdir()
        (m / "build" / "a.pdf").write_text("x", encoding="utf-8")
        (m / "sent" / "01-a").mkdir(parents=True)
        (m / "sent" / "01-a" / "snap.md").write_text("x", encoding="utf-8")
        got = {c["path"]: c for c in SY.changes(m)}
        self.assertEqual(sorted(got), ["bib/volume.bib", "chapters/01-a.md"])
        self.assertFalse(got["chapters/01-a.md"]["tick"])
        self.assertTrue(got["bib/volume.bib"]["tick"])

    def test_share_commits_only_the_ticked_file_and_pushes(self):
        m = self.me
        (m / "chapters" / "01-a.md").write_text("One, edited.\n", encoding="utf-8")
        (m / "chapters" / "02-b.md").write_text("Two, half-done.\n", encoding="utf-8")
        j = SY.share(m, ["chapters/01-a.md", "build/nope.pdf"], "")
        self.assertTrue(j["ok"], j)
        self.assertEqual((j["committed"], j["pushed"]), ("Edited 01-a", 1))
        self.assertIn("chapters/02-b.md", [c["path"] for c in SY.changes(m)])        # still only on this computer
        self.assertIn("One, edited.", git(self.remote, "show", "main:chapters/01-a.md"))
        self.assertEqual(git(self.remote, "show", "main:chapters/02-b.md"), "Two.\n")

    def test_bring_in_keeps_your_edits_and_never_pushes(self):
        o = self.other
        (o / "chapters" / "02-b.md").write_text("Two, by the other.\n", encoding="utf-8")
        git(o, "commit", "-q", "-am", "their edit")
        git(o, "push", "-q")
        m = self.me
        (m / "chapters" / "01-a.md").write_text("One, mine, unsaved.\n", encoding="utf-8")
        (m / "TODO.md").write_text("- [ ] x\n", encoding="utf-8")
        git(m, "add", "TODO.md")
        git(m, "commit", "-q", "-m", "local only")
        j = SY.bring_in(m)
        self.assertTrue(j["ok"], j)
        self.assertTrue(j["moved"])
        self.assertEqual((m / "chapters" / "02-b.md").read_text(), "Two, by the other.\n")
        self.assertEqual((m / "chapters" / "01-a.md").read_text(), "One, mine, unsaved.\n")
        self.assertNotIn("TODO.md", git(self.remote, "ls-tree", "--name-only", "main"))
        st = SY.state(m)
        self.assertEqual([u["msg"] for u in st["unpushed"]], ["local only"])

    def test_no_remote_saves_a_version_only(self):
        d = Path(self.tmp.name) / "solo"
        d.mkdir()
        git(d, "init", "-q")
        git(d, "config", "user.name", "Me")
        git(d, "config", "user.email", "me@x")
        (d / "notes.md").write_text("x\n", encoding="utf-8")
        self.assertEqual(SY.bring_in(d), {"ok": True, "remote": False, "came": []})
        j = SY.share(d, ["notes.md"], "First notes")
        self.assertEqual((j["ok"], j["committed"], j["remote"]), (True, "First notes", False))


PROSE = " ".join(f"word{i} of the entry on Damascius" for i in range(60))
BIB = "@book{a1,\n title={A}}\n@book{b2,\n title={B}}\n@book{c3,\n title={C}}\n"


class FirstShare(unittest.TestCase):
    """A folder that already had a Git history, set up as a project in the app: its files got new names."""

    def make(self, kind, before: dict, after: dict, gone=()):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.remote, m = t / "remote.git", t / "me"
        git(t, "init", "-q", "--bare", "-b", "main", str(self.remote))
        git(t, "clone", "-q", str(self.remote), str(m))
        git(m, "config", "user.name", "Me")
        git(m, "config", "user.email", "me@x")
        self.put(m, before)
        git(m, "add", "-A")
        git(m, "commit", "-q", "-m", "start")
        git(m, "push", "-q", "-u", "origin", "main")
        for g in gone:
            (m / g).unlink()
        self.put(m, {"project.yaml": f"type: {kind}\nname: T\n", **after})
        return m

    @staticmethod
    def put(root, files):
        for k, v in files.items():
            (root / k).parent.mkdir(parents=True, exist_ok=True)
            (root / k).write_bytes(v if isinstance(v, bytes) else v.encode("utf-8"))

    def shared(self):
        return git(self.remote, "-c", "core.quotepath=off", "ls-tree", "-r", "--name-only", "main").splitlines()

    def paper(self):
        return self.make("paper", {"JG-JO-entry.md": PROSE, "DWMC.bib": BIB, "Long Proposal.docx": b"PK1"}, {
            "paper.md": "---\ntitle: Damascius\n---\n\n" + PROSE + "\n\n![](fig%201.pdf)\n", "paper-library.bib": BIB + "@book{d4,\n}\n",
            "JG-JO-entry.docx": b"PK2", "JG-JO-entry.pdf": b"%PDF", "fig 1.pdf": b"%PDF fig", "sources/Long Proposal.docx": b"PK1",
            "sources/Outline [new].pages": b"x", "style/a.lua": "x", "style/b.lua": "y", "Makefile": "z", ".gitignore": "/build/\n"},
            gone=("JG-JO-entry.md", "DWMC.bib", "Long Proposal.docx"))

    def test_a_paper_under_a_new_name_is_one_ticked_change(self):
        m = self.paper()
        st = SY.state(m)
        got = {f["path"]: f for f in st["files"]}
        self.assertTrue(st["first"])
        self.assertEqual({k: v["old"] for k, v in got.items() if v["old"]}, {
            "paper.md": "JG-JO-entry.md", "paper-library.bib": "DWMC.bib", "sources/Long Proposal.docx": "Long Proposal.docx"})
        self.assertFalse([f for f in st["files"] if f["state"] == "deleted"])
        self.assertEqual(sorted(k for k, v in got.items() if not v["tick"]), ["JG-JO-entry.docx", "JG-JO-entry.pdf", "sources/Outline [new].pages"])
        self.assertEqual([(r["label"], r["out"]) for r in st["lines"]], [
            ("Your paper", False), ("Bibliography", False), ("Setup files the app needs (5)", False), ("Other files (2)", False),
            ("Word, PDF and similar files (2)", True), ("Source material (1)", True)])
        self.assertEqual(st["lines"][0]["hint"], "was JG-JO-entry.md")

    def test_the_old_text_leaves_only_with_the_new_one(self):
        m = self.paper()
        j = SY.share(m, [f["path"] for f in SY.changes(m) if f["tick"] and f["path"] != "paper.md"], "")
        self.assertTrue(j["ok"], j)
        self.assertIn("JG-JO-entry.md", self.shared())
        self.assertNotIn("paper.md", self.shared())
        j = SY.share(m, ["JG-JO-entry.md"], "")                             # the old name alone is not something to share
        self.assertEqual((j["committed"], j["pushed"]), ("", 0))
        self.assertTrue(SY.share(m, ["paper.md"], "")["ok"])
        self.assertIn("paper.md", self.shared())
        self.assertNotIn("JG-JO-entry.md", self.shared())
        self.assertFalse([f for f in SY.changes(m) if f["tick"]])
        self.assertFalse(SY.state(m)["first"])

    def test_brackets_in_a_name_and_a_rename_already_staged(self):
        m = self.make("paper", {"old.md": PROSE}, {"n.txt": "n", "[n].txt": "b"})
        git(m, "mv", "old.md", "paper.md")
        got = {f["path"]: f["old"] for f in SY.changes(m)}
        self.assertEqual(got["paper.md"], "old.md")
        self.assertTrue(SY.share(m, ["[n].txt", "paper.md"], "x")["ok"])
        self.assertEqual(self.shared(), ["[n].txt", "paper.md"])

    def test_a_text_rewritten_past_recognition_is_still_the_paper(self):
        m = self.make("paper", {"draft.md": "Some early notes that share nothing."}, {"paper.md": PROSE}, gone=("draft.md",))
        self.assertEqual({f["path"]: f["old"] for f in SY.changes(m)}["paper.md"], "draft.md")

    def test_a_paper_cannot_lose_its_text(self):
        m = self.make("paper", {"a.md": "one two three four five", "b.md": "six seven eight nine ten"}, {"paper.md": PROSE}, gone=("a.md", "b.md"))
        got = {f["path"]: f for f in SY.changes(m)}
        self.assertEqual([got[p]["tick"] for p in ("a.md", "b.md", "paper.md")], [False, False, True])
        self.assertFalse(SY.share(m, ["a.md"], "")["ok"])
        self.assertIn("a.md", self.shared())
        self.assertTrue(SY.share(m, ["a.md", "paper.md"], "")["ok"])

    def test_volume_chapters(self):
        old = {f"chapters/0{i}-c.md": f"---\ntitle: Chapter {i}\n---\n\n" + PROSE.replace("word", f"w{i}x") for i in range(1, 4)}
        m = self.make("volume", {"project.yaml": "type: volume\n", **old}, {
            "chapters/01-c.md": old["chapters/01-c.md"] + " more", "chapters/05-c.md": old["chapters/02-c.md"] + " more", "chapters/_toc.yaml": "x"},
            gone=("chapters/02-c.md", "chapters/03-c.md"))
        st = SY.state(m)
        got = {f["path"]: f for f in st["files"]}
        self.assertFalse(st["first"])
        self.assertEqual(got["chapters/05-c.md"]["old"], "chapters/02-c.md")
        self.assertEqual({k: v["tick"] for k, v in got.items() if k.endswith(".md")},
                         {"chapters/01-c.md": False, "chapters/05-c.md": False, "chapters/03-c.md": False})
        self.assertEqual([r["label"] for r in st["lines"]][:2], ["Chapter 1", "Chapter 2"])

    def test_first_share_of_a_whole_volume_is_one_ticked_row(self):
        m = self.make("volume", {"README.md": "x"}, {f"chapters/{i:02d}-c.md": f"text {i}" for i in range(1, 10)})
        st = SY.state(m)
        self.assertEqual(st["lines"][0]["label"], "Chapters (9)")
        self.assertTrue(all(f["tick"] for f in st["files"]))

    def test_a_translated_part_is_one_ticked_row(self):
        m = self.make("facing", {"x": "x"}, {"project.yaml": "type: facing\nname: T\nleft: grc\nright: en\n", "text/01-a.grc.md": "---\ntitle: Logos\n---\n",
                                             "text/01-a.en.md": "---\ntitle: The first book\n---\n", "contents.yaml": "- facing: text/01-a\n"})
        st = SY.state(m)
        self.assertEqual([(r["label"], len(r["files"])) for r in st["lines"]], [("The first book", 2), ("Setup files the app needs (2)", 2)])
        self.assertTrue(all(f["tick"] for f in st["files"]))


if __name__ == "__main__":
    unittest.main()
