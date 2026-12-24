"""Words that depend on where the app runs (wording.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wording as WD  # noqa: E402


class Wording(unittest.TestCase):
    PAGE = ("<button>Show in Finder</button><b>Only on this Mac</b> kept in your Mac’s Keychain; "
            "Your changes stay on this computer until you press Sync.").encode()

    def test_mac_is_unchanged(self):
        self.assertEqual(WD.fix(self.PAGE, "mac"), self.PAGE)

    def test_windows_and_linux(self):
        w = WD.fix(self.PAGE, "windows").decode()
        self.assertIn("Show in File Explorer", w)
        self.assertIn("Only on this computer", w)
        self.assertIn("Windows Credential Manager", w)
        self.assertNotIn("Mac", w)
        self.assertIn("Show in folder", WD.fix(self.PAGE, "linux").decode())

    def test_web(self):
        w = WD.fix(self.PAGE, "web").decode()
        self.assertIn("<button>Download</button>", w)
        self.assertIn("Not shared yet", w)
        self.assertIn("in your copy on the server until you press Sync", w)
        self.assertNotIn("Mac", w)
        self.assertNotIn("this computer", w)


class Name(unittest.TestCase):
    """The app's name: wording.APP, and the places built without Python that must say the same."""

    def test_built_files_say_the_same_name(self):
        import json
        from pathlib import Path
        app = Path(WD.__file__).resolve().parent
        conf = json.loads((app / "desktop/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))
        rs = (app / "desktop/src-tauri/src/main.rs").read_text(encoding="utf-8")
        self.assertEqual(conf["productName"], WD.APP)
        self.assertIn(f'const APP: &str = "{WD.APP}";', rs)
        self.assertIn(f'const APP_ID: &str = "{conf["identifier"]}";', rs)
        self.assertIn(f"/{WD.APP}.app", (app / "packaging/build_mac.sh").read_text(encoding="utf-8"))

    def test_settings_stay_where_they_were(self):
        import os
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        import engine
        env = {k: v for k, v in os.environ.items() if k not in ("VOLUME_APP_CONFIG", "VE_PEOPLE_DIR")}      # as the app starts, not as the tests do
        ask = "import volume,prefs,libraries,json; print(json.dumps([volume.load_cfg()['default'], str(prefs.FILE.parent), str(libraries.FILE.parent)]))"
        with tempfile.TemporaryDirectory() as t:
            old = Path(t) / ".config" / "volume-editor"                       # projects' Makefiles name this folder
            old.mkdir(parents=True)
            (old / "config.json").write_text('{"volumes": [], "default": "mine"}', encoding="utf-8")
            r = subprocess.run([sys.executable, "-W", "ignore", "-c", ask], cwd=Path(WD.__file__).resolve().parent, env=dict(env, HOME=t, USERPROFILE=t), capture_output=True, text=True)
            import json
            self.assertEqual(json.loads(r.stdout), ["mine", str(old), str(old)], r.stderr)
        self.assertIn(".config/volume-editor/engine", engine.STUB_MAKEFILE)

    def test_first_commits_under_the_old_name_are_nobody(self):
        import subprocess
        import tempfile
        from pathlib import Path
        import people
        with tempfile.TemporaryDirectory() as t:
            subprocess.run(["git", "init", "-q", t], check=True)
            for n, m in (("Volume Editor", "volume-editor@localhost"), (WD.APP, WD.APP_EMAILS[0]), ("Anna B", "a@b.c")):
                subprocess.run(["git", "-c", f"user.name={n}", "-c", f"user.email={m}", "commit", "-q", "--allow-empty", "-m", "x"], cwd=t, check=True)
            self.assertEqual([p["name"] for p in people._history(Path(t)).values()], ["Anna B"])


if __name__ == "__main__":
    unittest.main()
