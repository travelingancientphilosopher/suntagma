"""Layout's Recent files (exports.recent), previews that leave saved files alone, and the old Export page's address."""
import os
import sys
import time
import unittest

from helpers import FakeS, VolumeCase

import exports as X
import layout as LY


class Recent(VolumeCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(X.JOBS.clear)

    def job(self, title, code, keep=True, output="build/pdf/01-first.pdf", back=("/layout/01-first", "Layout")):
        out = self.root / "build" / "pdf" / "01-first.pdf"
        out.parent.mkdir(parents=True, exist_ok=True)
        jid = X.start_job(title, [sys.executable, "-c", code], self.root, None, output=output, back=back, keep=keep)
        end = time.time() + 20
        while not X.JOBS[jid]["ended"] and time.time() < end:
            time.sleep(.02)
        return jid

    WRITE = "open('build/pdf/01-first.pdf','w').write(%r)"

    def test_a_preview_leaves_the_saved_file_alone(self):
        saved = self.root / "exports" / "01-first.pdf"
        self.job("PDF — 01-first", self.WRITE % "preview", keep=False)
        self.assertFalse(saved.exists())
        self.assertEqual(X.recent(self.root), [])
        self.job("PDF — 01-first", self.WRITE % "saved")
        self.job("PDF — 01-first", self.WRITE % "preview again", keep=False)
        self.assertEqual(saved.read_text(), "saved")
        self.assertEqual([(x["name"], x["path"]) for x in X.recent(self.root)], [("01-first.pdf", "exports/01-first.pdf")])

    def test_saving_again_is_one_row(self):
        self.job("PDF — 01-first", self.WRITE % "one")
        self.job("PDF — 01-first", self.WRITE % "two")
        self.assertEqual(len(X.recent(self.root)), 1)

    def test_a_failure_shows_until_it_is_made(self):
        jid = self.job("PDF — 01-first", "raise SystemExit(3)")
        self.assertEqual([x.get("job") for x in X.recent(self.root)], [jid])
        self.job("Import a.docx", "raise SystemExit(3)", output=None, back=("/import", "Import"))      # not a file made here
        self.assertEqual(len(X.recent(self.root)), 1)
        self.job("PDF — 01-first", self.WRITE % "good")
        self.assertEqual([x["name"] for x in X.recent(self.root)], ["01-first.pdf"])

    def test_order_and_what_is_left_out(self):
        d = self.root / "exports"
        (d / "sent").mkdir(parents=True)
        for i, n in enumerate(("old.docx", "new.pdf", "preprint.pdf", "~$old.docx", ".DS_Store", "sent/a.docx")):
            (d / n).write_text("x")
            os.utime(d / n, (1e9 + i, 1e9 + i))
        self.assertEqual([x["name"] for x in X.recent(self.root)], ["new.pdf", "old.docx"])            # preprint: the preview of a look

    def test_state_says_when_it_was_saved(self):
        self.job("PDF — 01-first", self.WRITE % "saved")
        st = LY.state(FakeS, {"path": str(self.root), "name": "x"}, {"chapter": ["01-first"]})
        self.assertEqual(st["files"]["pdf"]["saved"]["path"], "exports/01-first.pdf")
        self.assertEqual(len(st["recent"]), 1)


class Landing(VolumeCase):
    def test_addresses(self):
        v = {"path": str(self.root), "name": "x"}
        self.assertEqual(LY.landing(FakeS, v, {"chapter": ["02-second"], "v": ["My volume"]}), "/layout/02-second?v=My+volume")
        self.assertEqual(LY.landing(FakeS, v, {"chapter": ["02-second"], "volume": ["1"]}), "/layout/02-second?volume=1")
        y = self.root / "project.yaml"
        y.write_text(y.read_text() + "type: facing\n")
        os.utime(y, (2e9, 2e9))                                  # paths.config keeps it by its time
        self.assertEqual(LY.landing(FakeS, v, {"volume": ["1"]}), "/facing-layout")


if __name__ == "__main__":
    unittest.main()
