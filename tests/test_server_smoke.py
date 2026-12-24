"""Start the real server on a free port against a throw-away volume and fetch every page."""
import json
import shutil
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from helpers import VolumeCase, REPO, APP, needs_pandoc3

import server as SV


@unittest.skipUnless((REPO / "scripts" / "checks" / "status_report.py").exists(), "needs the volume's scripts/ next to app/")
class Smoke(VolumeCase):
    git = True

    def setUp(self):
        super().setUp()
        import welcome as WL
        WL.mark_shown(self.root)          # the dashboard is the first page only after the welcome screen has been seen once
        SV.ROOT_OVERRIDE = self.root
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), SV.Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.addCleanup(setattr, SV, "ROOT_OVERRIDE", None)

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=60) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def post(self, path, **form):
        import urllib.parse
        data = urllib.parse.urlencode(dict(form, token=SV.TOKEN)).encode()
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data), timeout=60) as r:
            return r.status, r.read().decode("utf-8")

    def test_first_launch_goes_to_welcome(self):
        import welcome as WL
        (self.root / "build" / "app-state.json").unlink()
        st, body = self.get("/")
        self.assertIn("Welcome to Suntagma", body)
        self.assertIn("How does this all work?", body)
        st, body = self.get("/")
        self.assertNotIn("Welcome to Suntagma", body)
        st, body = self.get("/help/markdown")
        self.assertIn("Markdown guide", body)

    def test_spelling_page(self):
        code, body = self.get("/spelling")
        self.assertEqual(code, 200)
        self.assertIn("Spelling and style", body)
        self.assertIn("Common terms", body)
        code, body = self.get("/spelling/status?id=nope")
        self.assertEqual(code, 200)
        self.assertIn("error", body)

    def test_help_guides(self):
        code, body = self.get("/help/guides")
        self.assertEqual(code, 200)
        for k, t in (("structure", "How the text file is built"), ("word", "Word files: out and back in"), ("references", "References and the bibliography"),
                     ("comments", "Comments and to-dos"), ("together", "Saving, syncing and stages"), ("spelling", "Spelling and style")):
            code, body = self.get("/help/" + k)
            self.assertEqual(code, 200, k)
            self.assertIn(t, body)
            self.assertNotIn("{Q}", body)
        code, body = self.get("/help/structure")
        self.assertIn("refs_secondary", body)
        code, body = self.get("/help")
        self.assertIn("/help/word", body)

    def test_workspace_shell(self):
        code, body = self.get("/workspace")
        self.assertEqual(code, 200)
        self.assertIn("id=view", body)
        code, body = self.get("/shell/data")
        self.assertEqual(code, 200)
        d = json.loads(body)
        self.assertTrue(d["ok"])
        self.assertTrue(any(c["id"] == "01-first" for c in d["chapters"]))
        self.assertIn("sync", d)
        code, body = self.get("/static/ui.js")
        self.assertIn("function ask(", body)
        code, body = self.get("/")
        self.assertIn("/static/ui.js", body)
        self.assertIn("class=topnav", body)

    def test_open_url_refuses_other_schemes(self):
        code, _ = self.get("/open-url?u=file:///etc/passwd")
        self.assertEqual(code, 400)

    def test_no_browser_confirm_left(self):
        import re
        for f in APP.glob("*.py"):
            txt = f.read_text(encoding="utf-8")
            self.assertFalse(re.search(r"(?<![\w.])confirm\(", txt), f.name)

    def test_pages_open(self):
        for path in ("/", "/overview", "/workspace", "/write/01-first", "/layout/01-first", "/todo", "/new", "/issues", "/history", "/help", "/conflicts", "/versions/01-first", "/import", "/export", "/bib", "/settings", "/chapter/01-first", "/chapter/02-second", "/export?chapter=02-second"):
            code, body = self.get(path)
            self.assertEqual(code, 200, path)
            self.assertIn("<title>", body, path)

    def test_bibliography_shows_only_what_is_not_zero(self):
        import re
        bib, ch = self.root / "bib" / "volume.bib", self.root / "chapters" / "01-first.md"
        attn = lambda b: re.sub(r"<[^>]+>", "", re.search(r"<p id=attn>(.*?)</p>", b, re.S).group(1))  # noqa: E731
        _, body = self.get("/bib")                       # one entry, cited: nothing to do
        self.assertEqual(attn(body), "")
        self.assertIn("All entries (1)", body)
        self.assertNotIn("(0)", body)
        bib.write_text("", encoding="utf-8")             # its entry gone: the citation needs one
        _, body = self.get("/bib")
        self.assertEqual(attn(body), "1 cited work has no entry")
        self.assertIn("data-key='plato2000'", body)
        ch.write_text(ch.read_text(encoding="utf-8").replace(" [@plato2000]", ""), encoding="utf-8")
        _, body = self.get("/bib")                       # a new project
        self.assertEqual(attn(body), "")
        self.assertIn("No entries yet", body)

    def test_page_scripts_parse(self):
        """Every inline script on the main pages is valid JavaScript (checked with macOS's JavaScriptCore when present)."""
        import os, re, subprocess, tempfile
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.exists(jsc):
            self.skipTest("no JavaScriptCore here")
        for path in ("/workspace", "/overview", "/write/01-first", "/layout/01-first", "/read/01-first", "/todo", "/new", "/chapter/01-first", "/bib"):
            _, body = self.get(path)
            for i, js in enumerate(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", body, re.S)):
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
                    f.write(js)
                try:
                    r = subprocess.run([jsc, "-e", f"checkSyntax({f.name!r})"], capture_output=True, text=True, timeout=30)
                finally:
                    os.unlink(f.name)
                self.assertEqual(r.returncode, 0, f"{path} script {i}: {r.stderr or r.stdout}")

    def test_todo_data_and_add(self):
        code, body = self.get("/todo/data")
        self.assertEqual(code, 200)
        d = json.loads(body)
        self.assertTrue(d["ok"])
        self.assertIn("todo", {x["kind"] for x in d["items"]})
        st, r = self.post("/todo/act", op="add", text="Write the preface @1")
        self.assertTrue(json.loads(r)["ok"])
        d = json.loads(self.get("/todo/data")[1])
        self.assertIn("Write the preface", [x["text"] for x in d["items"] if x["manual"]])
        self.assertTrue((self.root / "TODO.md").exists())

    def test_write_data_and_new_paragraph(self):
        d = json.loads(self.get("/write/data?chapter=01-first")[1])
        self.assertTrue(d["ok"])
        p = next(b for b in d["blocks"] if b["kind"] == "para")
        st, r = self.post("/write/split", chapter="01-first", n=str(p["n"]), sig=p["sig"], second="A brand new paragraph.")
        self.assertTrue(json.loads(r)["ok"], r)
        self.assertIn("A brand new paragraph.", self.text())

    @needs_pandoc3
    def test_read_and_changes(self):
        code, body = self.get("/read/01-first")
        self.assertEqual(code, 200)
        self.assertIn("first paragraph", body)
        self.ch().write_text(self.text() + "\nAn added paragraph.\n", encoding="utf-8")
        code, body = self.get("/changes/01-first?since=baseline")
        self.assertEqual(code, 200)
        code, body = self.get("/versions/01-first")
        self.assertEqual(code, 200)

    def test_editor_script_is_served(self):
        code, body = self.get("/static/richedit.js")
        self.assertEqual(code, 200)
        self.assertIn("RichEd", body)

    def test_navigation_is_short_with_a_more_menu(self):
        code, body = self.get("/")
        for w in ("Chapters", "Open items", "Bibliography", "More"):
            self.assertIn(w, body)
        self.assertIn("Saved versions", body)

    def test_chapter_page_and_seen(self):
        import subprocess, os
        code, body = self.get("/chapter/01-first")
        self.assertIn("About this chapter", body)
        self.assertIn("Nothing needs attention", body)
        self.get("/")                                           # first visit: everything counts as seen
        self.ch().write_text(self.text().replace("two sentences", "three sentences"), encoding="utf-8")
        e = dict(os.environ, GIT_AUTHOR_NAME="Anna", GIT_AUTHOR_EMAIL="anna@example.org", GIT_COMMITTER_NAME="Anna", GIT_COMMITTER_EMAIL="anna@example.org")
        subprocess.run("git add -A && git commit -q -m anna", shell=True, cwd=self.root, env=e, check=True)
        code, body = self.get("/")
        self.assertIn("New from others", body)
        code, body = self.get("/chapter/01-first")
        self.assertIn("New from Anna", body)
        code, body = self.post("/seen/mark", chapter="01-first", back="/chapter/01-first")
        code, body = self.get("/chapter/01-first")
        self.assertNotIn("New from Anna", body)

    def test_unknown_things(self):
        self.assertEqual(self.get("/nope")[0], 404)
        self.assertEqual(self.get("/versions/no-such-chapter")[0], 404)
        self.assertEqual(self.get("/read/no-such-chapter")[0], 404)
        self.assertEqual(self.get("/chapter/no-such-chapter")[0], 404)

    def test_posts_need_the_token(self):
        import urllib.parse
        data = urllib.parse.urlencode({"id": "x"}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}/undo/do", data=data), timeout=20)
            code = 200
        except urllib.error.HTTPError as e:
            code = e.code
        self.assertEqual(code, 403)

    def test_conflict_banner_and_page(self):
        import blockmerge as BM
        base = "A.\n\nB.\n"
        self.ch("02-second").write_text(BM.merge3(base, base.replace("B.", "B mine."), base.replace("B.", "B theirs."))[0], encoding="utf-8")
        code, body = self.get("/")
        self.assertIn("two versions of the same passage", body)
        self.assertIn("Changes to settle", body)
        code, body = self.get("/conflicts")
        self.assertIn("B mine.", body)
        code, body = self.get("/read/02-second")
        self.assertIn("to settle first", body)

    def test_nothing_to_settle(self):
        code, body = self.get("/conflicts")
        self.assertIn("Nothing to settle", body)


import urllib.error  # noqa: E402

if __name__ == "__main__":
    unittest.main()
