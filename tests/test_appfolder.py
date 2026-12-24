"""The settings folder's change of name: ~/.config/volume-editor -> ~/.config/suntagma, with a link left behind."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers as H  # noqa: F401
import appfolder as AF
import engine as E

OLD_STUB = "ENGINE ?= $(HOME)/.config/volume-editor/engine\ninclude $(ENGINE)/Makefile\n"


@unittest.skipIf(os.name == "nt", "uses links and HOME")
class Move(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t, True)
        self.old, self.new = self.t / ".config/volume-editor", self.t / ".config/suntagma"
        p = mock.patch.object(Path, "home", staticmethod(lambda: self.t))
        p.start()
        self.addCleanup(p.stop)

    def fill(self):
        self.old.mkdir(parents=True)
        (self.old / "config.json").write_text('{"volumes": [], "default": "mine"}', encoding="utf-8")
        (self.old / "engine").symlink_to(E.ENGINE)
        (self.old / "python").write_text(f'#!/bin/sh\nexec "{self.old}/venv/bin/python3" "$@"\n', encoding="utf-8")
        (self.old / "python").chmod(0o755)

    def test_moved_once_with_a_link(self):
        self.fill()
        self.assertEqual(AF.folder(), self.old)                            # before: read where it is
        self.assertTrue(AF.move())
        self.assertEqual(AF.folder(), self.new)
        self.assertTrue(self.old.is_symlink() and not self.new.is_symlink())
        self.assertEqual(json.loads((self.old / "config.json").read_text())["default"], "mine")
        self.assertIn(str(self.new / "venv"), (self.new / "python").read_text())
        self.assertTrue(os.access(self.new / "python", os.X_OK))
        self.assertFalse(AF.move())                                        # again: nothing to do

    def test_nothing_is_lost_when_it_cannot(self):
        self.fill()
        with mock.patch.object(AF, "_link", side_effect=OSError):
            self.assertFalse(AF.move())
        self.assertTrue((self.old / "config.json").exists() and not self.new.exists())
        self.new.mkdir()                                                   # something else has the new name
        self.assertFalse(AF.move())
        self.assertEqual(AF.folder(), self.old)

    def test_first_time_user_has_only_the_new_name(self):
        self.assertFalse(AF.move())
        self.assertEqual(AF.folder(), self.new)
        self.assertFalse(self.old.exists())
        self.assertIn(".config/suntagma/engine", E.STUB_MAKEFILE)

    def test_old_project_on_a_new_computer(self):
        self.new.mkdir(parents=True)
        proj = self.t / "p"
        proj.mkdir()
        (proj / "Makefile").write_text(E.STUB_MAKEFILE, encoding="utf-8")
        AF.old_name_for(proj)
        self.assertFalse(self.old.exists())
        (proj / "Makefile").write_text(OLD_STUB, encoding="utf-8")
        AF.old_name_for(proj)
        self.assertEqual(self.old.resolve(), self.new.resolve())

    @unittest.skipUnless(shutil.which("make"), "needs make")
    def test_old_and_new_makefiles_build(self):
        self.fill()
        AF.move()
        env = {k: v for k, v in os.environ.items() if k not in ("ENGINE", "MAKEFLAGS")}
        for stub in (OLD_STUB, E.STUB_MAKEFILE):
            proj = self.t / "proj"
            shutil.rmtree(proj, True)
            proj.mkdir()
            (proj / "Makefile").write_text(stub, encoding="utf-8")
            (proj / "project.yaml").write_text("type: paper\nname: x\n", encoding="utf-8")
            r = subprocess.run(["make", "help"], cwd=proj, env=dict(env, HOME=str(self.t)), capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("docx-author", r.stdout)

    def test_the_app_as_it_starts(self):
        self.fill()
        env = {k: v for k, v in os.environ.items() if k not in ("VOLUME_APP_CONFIG", "VE_PEOPLE_DIR")}
        ask = "import volume,prefs,libraries,newproject,updater,json;print(json.dumps([volume.load_cfg()['default'],str(prefs.FILE.parent),str(libraries.FILE.parent),str(newproject.CONF)]))"
        for want in (self.old, self.new):
            r = subprocess.run([sys.executable, "-W", "ignore", "-c", ask], cwd=H.APP, env=dict(env, HOME=str(self.t)), capture_output=True, text=True)
            self.assertEqual(json.loads(r.stdout), ["mine"] + [str(want)] * 3, r.stderr)
            AF.move()


if __name__ == "__main__":
    unittest.main()
