"""App settings and Project settings: what belongs to the app is in the settings window, the rest in the project's page."""
import re
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from helpers import VolumeCase

import server as SV


class SettingsWindow(VolumeCase):
    git = True

    def setUp(self):
        super().setUp()
        SV.ROOT_OVERRIDE = self.root
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), SV.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.addCleanup(setattr, SV, "ROOT_OVERRIDE", None)

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.srv.server_address[1]}{path}", timeout=120) as r:
            return r.read().decode("utf-8")

    def test_a_first_start_can_begin_a_project(self):
        import volume as V
        from unittest import mock
        with mock.patch.object(SV, "ROOT_OVERRIDE", None), mock.patch.object(V, "load_cfg", lambda: {"volumes": [], "default": None}):
            self.assertIn("New academic project", self.get("/"))              # not the setup page
            self.assertIn("What are you starting?", self.get("/new"))
            self.assertIn("App settings", self.get("/app-settings"))
            self.assertIn('"all"', self.get("/libraries"))

    def test_setup_is_the_apps(self):
        t = self.get("/setup")
        for s in ("class=stabs", "This computer", "<h2>Helpers</h2>", "id=updates"):
            self.assertIn(s, t)
        for s in ("pywebview</b>", "GitHub access", "Your volume", "project.yaml in the volume", "class=topnav"):
            self.assertNotIn(s, t)

    def test_general_has_only_what_every_project_shares(self):
        t = self.get("/app-settings")
        self.assertIn("class=stabs", t)
        self.assertIn("sec(L.all,'all')", t)
        self.assertNotIn("sec(L.project", t)

    def test_project_settings_have_the_projects_own(self):
        t = self.get("/settings")
        for s in ("id=github", "id=sharing", str(self.root), "sec(L.project,'project'"):
            self.assertIn(s, t)
        self.assertNotIn("sec(L.all", t)
        self.assertEqual(len(re.findall(r"id=libs\b", t)), 1)

    def test_version_history_turned_on_by_its_button_only(self):
        import json
        import shutil
        import subprocess
        import urllib.parse
        from unittest import mock
        import newproject as NP
        shutil.rmtree(self.root / ".git")
        (self.root / "build").mkdir(exist_ok=True)
        (self.root / "build" / "x.pdf").write_text("x")
        self.assertIn("id=histgo", self.get("/settings"))
        self.assertFalse((self.root / ".git").exists())

        def press():
            return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.srv.server_address[1]}/history/turn-on",
                                                     data=urllib.parse.urlencode({"token": SV.TOKEN}).encode(), timeout=60).read())
        import setupfolder as SF
        with mock.patch.object(SF, "_me", lambda: ("", "")):
            self.assertIn("App settings", press()["error"])
        me = mock.patch.object(SF, "_me", lambda: ("Ann", "ann@example.org"))
        me.start()
        self.addCleanup(me.stop)
        real = NP._git
        with mock.patch.object(NP, "_git", lambda a, *x, **k: (_ for _ in ()).throw(RuntimeError("no")) if a[0] == "commit" else real(a, *x, **k)):
            self.assertFalse(press()["ok"])
        self.assertFalse((self.root / ".git").exists())                 # nothing half-made is left
        r = press()
        self.assertTrue(r["ok"], r)
        files = subprocess.run(["git", "ls-files"], cwd=self.root, capture_output=True, text=True).stdout.split()
        self.assertIn("chapters/01-first.md", files)
        self.assertNotIn("build/x.pdf", files)
        self.assertNotIn("id=histgo", self.get("/settings"))

    def test_the_window_opens_setup_apart(self):
        t = self.get("/workspace")
        self.assertIn("volumes|app-settings|setup)", t)


if __name__ == "__main__":
    unittest.main()
