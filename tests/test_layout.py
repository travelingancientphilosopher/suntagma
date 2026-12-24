"""Layout mode: which build each choice runs, and the Changes strip's choices."""
import unittest

from helpers import VolumeCase, FakeS
import layout as LY
import changesbar as CB


class S(FakeS):
    ROOT_OVERRIDE = True


class Layout(VolumeCase):
    def test_commands(self):
        cmd, out, _ = LY.command(self.root, "01-first", "pdf", "press", False, "", False)
        self.assertEqual((cmd, out), (["make", "chapter-pdf", "CHAPTER=01-first"], "build/pdf/01-first.pdf"))
        cmd, out, _ = LY.command(self.root, "01-first", "docx", "author", True, "style/x.csl", True)
        self.assertEqual(cmd, ["make", "chapter-docx-tracked", "CHAPTER=01-first", "CSLFILE=style/x.csl", "NOABSTRACT=1"])
        self.assertEqual(out, "build/docx/01-first-tracked.docx")
        cmd, out, _ = LY.command(self.root, "01-first", "docx", "press", False, "", False)
        self.assertEqual(cmd[0], "pandoc")
        self.assertIn("commentmode=clean", cmd)
        self.assertEqual(out, "build/docx/01-first-clean.docx")
        self.assertEqual(LY.command(self.root, "01-first", "docx", "editors", False, "", False)[0][1], "chapter-docx-internal")
        with self.assertRaises(ValueError):
            LY.command(self.root, "01-first", "odt", "press", False, "", False)

    def test_references(self):
        d = self.root / "style" / "defaults"
        d.mkdir(parents=True, exist_ok=True)
        if not (d / "pdf.yaml").exists():
            (d / "pdf.yaml").write_text("to: pdf\n", encoding="utf-8")
        for bib, says in (("one", "references in one list"), ("none", "no bibliography")):
            cmd, _, title = LY.command(self.root, "01-first", "pdf", "press", False, "", False, bib=bib)
            self.assertIn(f"PDF ({says})", title)
            # without it, citeproc puts the list at the end of a text that has no place for it
            self.assertEqual("suppress-bibliography=true" in cmd, bib == "none")

    def test_the_whole_volume_for_the_press_has_no_comments(self):
        from unittest import mock
        started = []
        form = lambda aud: {"scope": ["volume"], "fmt": ["docx"], "aud": [aud], "chapter": ["01-first"]}  # noqa: E731

        class T(S):
            tool_env = staticmethod(lambda root: {})
        with mock.patch.object(LY.X, "start_job", lambda label, cmd, *a, **k: started.append((cmd, k["output"])) or "j"):
            for aud in ("press", "author", "editors"):
                self.assertTrue(LY.run(T, {"path": str(self.root), "name": "t"}, form(aud))["ok"])
        self.assertIn("volume_clean.py", started[0][0][1])
        self.assertEqual(started[0][1], "build/docx/volume-clean.docx")
        self.assertEqual([c[0][1] for c in started[1:]], ["volume-docx-author", "volume-docx-internal"])
        self.assertIn("commentmode=clean", (LY.Path(started[0][0][1])).read_text(encoding="utf-8"))

    def test_state_lists_built_files(self):
        (self.root / "build" / "pdf").mkdir(parents=True)
        (self.root / "build" / "pdf" / "01-first.pdf").write_bytes(b"%PDF")
        st = LY.state(S, {"path": str(self.root), "name": "t"}, {"chapter": ["01-first"]})
        self.assertEqual(st["files"]["pdf"]["path"], "build/pdf/01-first.pdf")
        self.assertFalse(LY.state(S, {"path": str(self.root), "name": "t"}, {"chapter": ["../x"]})["ok"])

    def test_a_second_build_in_the_same_minute_is_another_file(self):
        """The preview is loaded again when `t` changes; `when` has minutes only, so it showed the older PDF."""
        import os
        f = self.root / "build" / "pdf" / "01-first.pdf"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"%PDF")
        seen = []
        for at in (1_800_000_000, 1_800_000_007):
            os.utime(f, (at, at))
            seen.append(LY.state(S, {"path": str(self.root), "name": "t"}, {"chapter": ["01-first"]})["files"]["pdf"])
        self.assertEqual(seen[0]["when"], seen[1]["when"])
        self.assertNotEqual(seen[0]["t"], seen[1]["t"])
        self.assertNotIn("encodeURIComponent(f.when)", LY.JS)


class ChangesStrip(VolumeCase):
    git = True

    def test_saved_versions_are_offered(self):
        o = CB.options(S, {"path": str(self.root), "name": "t"}, "01-first")
        self.assertEqual(o["newer"][0][0], "now")
        self.assertTrue(any(k.startswith("git:") for k, _ in o["older"]), o)
        html = CB.bar(S, {"path": str(self.root), "name": "t"}, "01-first", "now", o["older"][0][0])
        self.assertIn("id=cmpold", html)
        self.assertTrue(CB.inject(b"<main>x</main>", "<b>S</b>").startswith(b"<main><b>S</b>x"))


if __name__ == "__main__":
    unittest.main()
