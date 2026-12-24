"""Sharing beyond GitHub: any Git server as the project's shared copy."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import remotes as RM


def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)


class Remotes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.bare = t / "server.git"
        git("init", "-q", "--bare", str(self.bare), cwd=t)
        self.root = t / "p"
        self.root.mkdir()
        git("init", "-q", "-b", "main", cwd=self.root)
        (self.root / "paper.md").write_text("Text.\n")
        git("add", "-A", cwd=self.root)
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "First", cwd=self.root)

    def test_services_and_addresses(self):
        self.assertEqual(RM.service_of("https://codeberg.org/a/b.git"), "codeberg")
        self.assertEqual(RM.service_of("git@gitlab.com:a/b.git"), "gitlab")
        self.assertEqual(RM.service_of("https://git.uni-graz.at/a/b.git"), "other")
        self.assertEqual(RM.service_of("https://github.com/a/b.git"), "github")
        self.assertEqual(RM.web_address("git@codeberg.org:a/b.git"), "https://codeberg.org/a/b")
        self.assertEqual(RM.web_address("https://me:ghp_secret@github.com/a/b.git"), "https://github.com/a/b")
        self.assertEqual(RM.web_address("ssh://git@git.example.org:2222/a/b.git"), "https://git.example.org/a/b")

    def test_the_link_to_the_shared_copy(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(RM.web_link(t)["url"], "")
            subprocess.run(["git", "init", "-q", t], check=True)
            for url, want in (("git@github.com:a/b.git", ("https://github.com/a/b", "GitHub")), ("https://git.uni.edu/a/b", ("https://git.uni.edu/a/b", "git.uni.edu")),
                              ("https://codeberg.org/a/b.git", ("https://codeberg.org/a/b", "Codeberg")), ("/Volumes/disk/b.git", ("", "")), ("file:///x/b.git", ("", ""))):
                subprocess.run(["git", "config", "remote.origin.url", url], cwd=t, check=True)
                self.assertEqual(tuple(RM.web_link(t).values()), want)
        self.assertEqual(RM.normalize("https://codeberg.org/a/b/"), "https://codeberg.org/a/b.git")

    def test_connect_sends_the_first_copy(self):
        r = RM.connect(self.root, "file://" + str(self.bare))
        self.assertTrue(r["ok"], r)
        self.assertIn("First", git("log", "--oneline", "main", cwd=self.bare).stdout)
        self.assertEqual(RM.state(self.root)["url"], "file://" + str(self.bare))

    def test_bad_address_and_missing_repository(self):
        self.assertFalse(RM.connect(self.root, "codeberg.org/a/b")["ok"])
        r = RM.connect(self.root, "file://" + str(Path(self.tmp.name) / "nothing.git"))
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()
