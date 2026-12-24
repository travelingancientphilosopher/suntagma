"""The New sheet's Create: empty or from Word, version history (also kept outside a cloud folder), never a real config."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import APP

TMP = Path(tempfile.mkdtemp(prefix="volapp-new-"))
os.environ["VOLUME_APP_CONFIG"] = str(TMP / "conf" / "config.json")   # before volume.py / newproject.py are imported

import volume as V  # noqa: E402
import newproject as NP  # noqa: E402

V.CONFIG = TMP / "conf" / "config.json"
NP.STAGE, NP.HISTORY = TMP / "conf" / "staging", TMP / "conf" / "history"


def have_pandoc():
    return shutil.which("pandoc") is not None


class Create(unittest.TestCase):
    def setUp(self):
        self.parent = Path(tempfile.mkdtemp(prefix="volapp-parent-"))
        self.addCleanup(shutil.rmtree, self.parent, ignore_errors=True)
        p = mock.patch("engine.ensure_link", lambda: None)
        p.start()
        self.addCleanup(p.stop)

    def run_spec(self, **spec):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = NP.run(dict({"parent": str(self.parent), "git_name": "Tess Ter"}, **spec))
        return rc, out.getvalue()

    def git(self, root, *a):
        return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True).stdout.strip()

    def test_empty_volume_with_history(self):
        rc, log = self.run_spec(kind="volume", src="new", title="A Test Volume: On Things", history=True, share="none")
        self.assertEqual(rc, 0, log)
        root = self.parent / "A-Test-Volume-On-Things"
        self.assertTrue((root / "chapters" / "_toc.yaml").exists())
        self.assertEqual(self.git(root, "log", "--format=%an %s"), "Tess Ter First version")
        self.assertIn("merge=blocks", (root / ".gitattributes").read_text(encoding="utf-8"))
        cfg = json.loads(V.CONFIG.read_text(encoding="utf-8"))
        self.assertIn(str(root.resolve()), [x["path"] for x in cfg["volumes"]])

    def test_no_history(self):
        rc, log = self.run_spec(kind="paper", src="new", title="A paper", history=False, share="none")
        self.assertEqual(rc, 0, log)
        root = self.parent / "A-paper"
        self.assertTrue((root / "paper.md").exists())
        self.assertFalse((root / ".git").exists())

    def test_cloud_folder_keeps_history_outside(self):
        cloud = self.parent / "Dropbox"
        cloud.mkdir()
        with mock.patch.object(NP, "cloud_dirs", lambda: {"dropbox": str(cloud)}):
            rc, log = self.run_spec(kind="paper", src="new", title="Shared paper", history=True, share="folder", cloud="dropbox")
        self.assertEqual(rc, 0, log)
        root = cloud / "Volumes" / "Shared-paper"
        self.assertTrue((root / ".git").is_file())                   # a pointer, not the history itself
        self.assertTrue((NP.HISTORY / "Shared-paper.git" / "HEAD").exists())
        self.assertEqual(self.git(root, "log", "--format=%s"), "First version")

    def test_chapter_ids_from_file_names(self):
        self.assertEqual(NP.chapter_id(3, "07_Ostrander – Light in Ancient Optics.docx"), "03-ostrander-light-in-ancient-optics")
        self.assertEqual(NP.chapter_id(1, "____.docx"), "01-chapter")

    def test_upload_names_are_safe(self):
        n = NP.save_upload("sess123456", "../../evil name.docx", io.BytesIO(b"PK.."), 4)
        self.assertEqual(n, "evil name.docx")
        self.assertTrue((NP.STAGE / "sess123456" / n).exists())
        with self.assertRaises(ValueError):
            NP.save_upload("../x", "a.docx", io.BytesIO(b""), 0)
        with self.assertRaises(ValueError):
            NP.save_upload("sess123456", "a.exe", io.BytesIO(b""), 0)

    @unittest.skipUnless(have_pandoc(), "needs pandoc")
    def test_volume_from_word_files(self):
        d = NP.stage_dir("wordtest1")
        for name, text in (("Smith - On Plato.docx", "# On Plato\n\nPlato wrote dialogues.[^1]\n\n[^1]: A note.\n"),
                           ("Jones - On Aristotle.docx", "# On Aristotle\n\nAristotle taught.\n")):
            subprocess.run(["pandoc", "-f", "markdown", "-o", str(d / name)], input=text, text=True, check=True)
        rc, log = self.run_spec(kind="volume", src="word", title="From Word", history=True, share="none",
                                session="wordtest1", files=["Smith - On Plato.docx", "Jones - On Aristotle.docx"])
        self.assertEqual(rc, 0, log)
        root = self.parent / "From-Word"
        self.assertIn("Took in 2 of 2", log)
        toc = (root / "chapters" / "_toc.yaml").read_text(encoding="utf-8")
        self.assertIn("  - 01-smith-on-plato\n  - 02-jones-on-aristotle", toc)
        self.assertIn("Plato wrote dialogues", (root / "chapters" / "01-smith-on-plato.md").read_text(encoding="utf-8"))
        self.assertFalse((NP.STAGE / "wordtest1").exists())
        self.assertEqual(self.git(root, "status", "--porcelain"), "")


class GitHubSignIn(unittest.TestCase):
    def test_device_flow_states(self):
        import github as GH
        answers = iter([{"error": "authorization_pending"}, {"error": "slow_down", "interval": 10}, {"access_token": "tok"}])
        with mock.patch.object(GH, "client_id", lambda: "Iv1.test"), \
             mock.patch.object(GH, "_post_form", lambda url, data: next(answers) if "access_token" in url else
                               {"device_code": "dc", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device", "interval": 0}), \
             mock.patch.object(GH, "api", lambda m, path, tok, payload=None: (200, {"login": "tess"})), \
             mock.patch.object(GH, "save_token", lambda login, tok: True) as _:
            r = GH.device_start()
            self.assertEqual((r["ok"], r["user_code"]), (True, "ABCD-1234"))
            self.assertEqual(GH.device_poll("dc")["state"], "waiting")
            GH._FLOWS["dc"]["next"] = 0
            self.assertEqual(GH.device_poll("dc")["state"], "waiting")
            self.assertEqual(GH._FLOWS["dc"]["interval"], 10)
            GH._FLOWS["dc"]["next"] = 0
            self.assertEqual(GH.device_poll("dc"), {"state": "done", "login": "tess", "name": ""})

    def test_no_client_id_says_so(self):
        import github as GH
        with mock.patch.object(GH, "client_id", lambda: ""):
            self.assertFalse(GH.device_start()["ok"])


if __name__ == "__main__":
    unittest.main()
