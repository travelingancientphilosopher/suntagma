"""One look for papers, volumes and facing translations: the formatting row, the notes and comments panel, the sidebar
and Focus. These check what each page is given; the behavior itself is checked in the browser."""
import shutil
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app on the path)
import writer as WR

APP = Path(__file__).resolve().parent.parent
RICH = (APP / "richedit.js").read_text(encoding="utf-8")


class FormattingRow(unittest.TestCase):
    def test_icons_in_ia_writer_order_without_greek(self):
        # the inline tools, in order; Greek is no longer a button (it is "Mark language" in the right-click menu)
        order = [RICH.index(f"{{ icon: '{k}' }}") for k in ("bold", "italic", "strike", "mark", "sup", "link", "note", "cite")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn("btn('Greek'", RICH)
        self.assertIn("markLang", RICH)

    def test_strikethrough_is_known(self):
        self.assertIn("'~~'", RICH)
        self.assertIn("case 'strike'", RICH)

    def test_edit_view_has_block_tools_and_table(self):
        for k in ("blk('body'", "blk('heading'", "blk('list'", "blk('quote'", "{icon:'table'}"):
            self.assertIn(k, WR.PAGE)
        self.assertIn("#style{display:none!important}", WR.PAGE)

    def test_heading_button_shows_the_level(self):
        self.assertIn("RichEd.headLevel(x,m.heading?+v[1]:0)", WR.PAGE)
        self.assertIn("RichEd.headLevel(bHead,hn?+e.tagName[1]:0)", (APP / "facing.py").read_text(encoding="utf-8"))
        self.assertIn("return 'h'+(b.dataset.lv||t[1])", WR.PAGE)   # a level 4 heading is not called a 3

    def test_facing_row_is_one_row(self):
        src = (APP / "facing.py").read_text(encoding="utf-8")
        self.assertRegex(src, r"<div id=bar><h1 id=ttl[^\"]*</h1><button type=button class=tb id=aa[^>]*>Aa</button><div id=fmt></div>")   # Aa leads the row, as in a chapter
        self.assertIn("add('Split section here'", src)


class Languages(unittest.TestCase):
    def test_marked_languages_come_first(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        p = d / "c.md"
        p.write_text("[a]{lang=la} [b]{lang=grc} [c]{lang=\"grc\"} [d]{.lem}\n", encoding="utf-8")
        self.assertEqual(WR._langs(p), ["grc", "la"])
        self.assertEqual(WR._langs(d / "missing.md"), [])


class PanelAndFocus(unittest.TestCase):
    def test_side_panel_is_the_default(self):
        self.assertIn("place:'side'", WR.PAGE)
        # notes and comments live in the side panel or nowhere: no margin or pop-up placements any more
        # the 💬 button beside Text/Markdown shows or hides the panel; View ▾ in the panel has the rest
        for k in ("id=sbp", "Show or hide the side panel", "Show resolved comments"):
            self.assertIn(k, WR.PAGE)
        self.assertIn("#chips,#chmenu{display:none!important}", WR.PAGE)   # the old placement chips stay hidden

    def test_focus_in_every_view(self):
        src = (APP / "shell.py").read_text(encoding="utf-8")
        self.assertIn("function focusable()", src)
        self.assertIn("/desktop/focus?on=", src)
        self.assertIn("Exit Focus · Esc", src)
        self.assertIn("'focus' in d", WR.PAGE)
        self.assertIn("'focus' in e.data", (APP / "facing.py").read_text(encoding="utf-8"))

    def test_focus_keeps_the_top_strip_clear(self):
        # the Mac's window buttons and Exit Focus sit in an empty strip; the page starts below it, and no page keeps a row there
        src = (APP / "shell.py").read_text(encoding="utf-8")
        self.assertIn("#app.focus{grid-template-rows:40px auto 1fr}#app.focus .vf{grid-column:2;grid-row:2/4}", src)
        self.assertIn("top:0;height:40px;z-index:69", src)      # the drag area covers the strip, not the page's buttons
        self.assertIn("body.rv2.focus #rebar{display:none}", (APP / "reader.py").read_text(encoding="utf-8"))
        self.assertIn("body.focus #bar{display:none!important}", WR.PAGE)

    def test_desktop_resizes_the_window(self):
        rs = (APP / "desktop" / "src-tauri" / "src" / "main.rs").read_text(encoding="utf-8")
        self.assertIn('"/desktop/focus"', rs)
        self.assertIn("fn focus_window", rs)

    def test_same_sidebar_skeleton(self):
        src = (APP / "shell.py").read_text(encoding="utf-8")
        for k in ("proj('Paper'", "proj('Translation'", "proj('Volume'"):
            self.assertIn(k, src)


if __name__ == "__main__":
    unittest.main()
