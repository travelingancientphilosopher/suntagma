"""The windows over a page keep the size they were dragged to (winsize.js)."""
import re
import unittest

from helpers import APP

import prefs as PF
import server as SV


class WindowSize(unittest.TestCase):
    def test_in_every_page_and_remembered(self):
        self.assertIn("windows", PF.UI_KEYS)
        page = SV._keep_scroll(b"<!doctype html><html><head></head><body></body></html>")
        self.assertIn(b"window.veWin = function", page)
        self.assertIn(b'"ve-win": "windows"', page)
        self.assertEqual(page.count(b"<script>"), page.count(b"</script>"))

    def test_every_window_uses_it(self):
        for f, key in (("shell.py", "'sync'"), ("shell.py", "'people'"), ("stages.js", "'stages'"), ("details.js", "'details'"), ("nocite.js", "'nocite'"),
                       ("bibedit.js", "'entry'"), ("reader.py", "'block'"), ("facing.py", "'part'"), ("facing.py", "'bring'")):
            self.assertRegex((APP / f).read_text(encoding="utf-8"), r"veWin\([^;]*" + re.escape(key), f)

    def test_the_usual_size_is_the_smallest(self):
        js = (APP / "winsize.js").read_text(encoding="utf-8")
        self.assertIn("style.minWidth", js)
        self.assertNotRegex(js, r"box\.style\.(width|height|maxWidth|maxHeight)\s*=")


if __name__ == "__main__":
    unittest.main()
