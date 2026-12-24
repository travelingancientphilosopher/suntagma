"""'Since I last looked': what others changed, who, how much; own commits do not count; marking as seen clears it."""
import subprocess
import unittest

from helpers import VolumeCase
import seen as SN


class Seen(VolumeCase):
    git = True

    def commit(self, who, mail, msg, text=None, cid="01-first"):
        if text is not None:
            self.ch(cid).write_text(text, encoding="utf-8")
        env = {"GIT_AUTHOR_NAME": who, "GIT_AUTHOR_EMAIL": mail, "GIT_COMMITTER_NAME": who, "GIT_COMMITTER_EMAIL": mail}
        import os
        e = dict(os.environ, **env)
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True, env=e)
        subprocess.run(["git", "commit", "-q", "-m", msg], cwd=self.root, check=True, env=e)

    def anna(self, text):
        self.commit("Anna", "anna@example.org", "Anna edits", text)

    def test_first_run_counts_everything_as_seen(self):
        self.anna(self.text().replace("two sentences", "three sentences"))
        self.assertEqual(SN.all_new(self.root), {})          # nothing recorded before: the marker starts at HEAD

    def test_others_changes_are_counted(self):
        SN.init(self.root)
        t = self.text()
        t = t.replace("two sentences", "three sentences")
        t = t.replace("The second paragraph is longer.", "The second paragraph is much longer.")
        t = t.replace("-->\n\nThe second", "- **Anna** (2026-02-01T10:00:00Z): Never mind.\n-->\n\nThe second")
        t += "\nA brand new closing paragraph.\n"
        self.anna(t)
        new = SN.all_new(self.root)
        self.assertEqual(list(new), ["01-first"])
        s = new["01-first"]
        self.assertEqual([p["name"] for p in s["people"]], ["Anna"])
        c = s["count"]
        self.assertEqual((c["changed"], c["added"], c["removed"]), (2, 1, 0))
        self.assertEqual(c["replies"], 1)
        self.assertIn("2 paragraphs changed", SN.words(c))
        self.assertEqual(SN.names(s["people"]), "Anna")

    def test_own_commits_do_not_count(self):
        SN.init(self.root)
        self.commit("Tester", "t@example.org", "mine", self.text().replace("two sentences", "three sentences"))
        self.assertEqual(SN.all_new(self.root), {})

    def test_mark_as_seen_clears_it(self):
        SN.init(self.root)
        self.anna(self.text().replace("two sentences", "three sentences"))
        self.assertIn("01-first", SN.all_new(self.root))
        SN.mark(self.root, ["01-first"])
        self.assertEqual(SN.all_new(self.root), {})

    def test_text_at_gives_the_older_text(self):
        SN.init(self.root)
        old = self.text()
        self.anna(old.replace("two sentences", "three sentences"))
        txt, label = SN.text_at(self.root, "01-first")
        self.assertEqual(txt, old)
        self.assertIn("since you last looked", label)

    def test_came_in_after_a_sync(self):
        before = SN.head(self.root)
        self.anna(self.text().replace("two sentences", "three sentences"))
        got = SN.came_in(self.root, before, SN.head(self.root))
        self.assertEqual([(x["cid"], x["who"]) for x in got], [("01-first", ["Anna"])])
        self.assertEqual(SN.came_in(self.root, before, before), [])


if __name__ == "__main__":
    unittest.main()
