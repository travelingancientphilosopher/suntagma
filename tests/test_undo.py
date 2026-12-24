import unittest

from helpers import VolumeCase
import undo as UN


class Undo(VolumeCase):
    def test_write_and_undo(self):
        p = self.ch()
        before = p.read_bytes()
        uid = UN.write(self.root, p, b"changed\n", "test edit", "01-first")
        self.assertTrue(uid)
        self.assertEqual(p.read_bytes(), b"changed\n")
        ok, _ = UN.undo(self.root, uid)
        self.assertTrue(ok)
        self.assertEqual(p.read_bytes(), before)

    def test_a_run_of_typing_is_one_undo(self):
        p = self.ch()
        before = p.read_bytes()
        a = UN.write(self.root, p, b"one\n", "typed", "01-first", coalesce=300)
        b = UN.write(self.root, p, b"one two\n", "typed", "01-first", coalesce=300)
        c = UN.write(self.root, p, b"other\n", "something else", "01-first", coalesce=300)
        self.assertEqual(a, b)
        self.assertNotEqual(b, c)
        self.assertTrue(UN.undo(self.root, c)[0])
        self.assertTrue(UN.undo(self.root, a)[0])
        self.assertEqual(p.read_bytes(), before)

    def test_no_change_is_not_recorded(self):
        p = self.ch()
        self.assertEqual(UN.write(self.root, p, p.read_bytes(), "nothing", "01-first"), "")
        self.assertEqual(UN.recent(self.root), [])

    def test_refuses_when_the_file_changed_since(self):
        p = self.ch()
        uid = UN.write(self.root, p, b"one\n", "a", "01-first")
        p.write_bytes(b"two (someone else)\n")
        ok, msg = UN.undo(self.root, uid)
        self.assertEqual((ok, msg), (False, "changed"))
        ok, _ = UN.undo(self.root, uid, force=True)
        self.assertTrue(ok)

    def test_an_undo_can_be_undone(self):
        p = self.ch()
        before = p.read_bytes()
        uid = UN.write(self.root, p, b"x\n", "a", "01-first")
        UN.undo(self.root, uid)
        newest = UN.recent(self.root)[0]
        self.assertTrue(newest["action"].startswith("undo:"))
        UN.undo(self.root, newest["id"])
        self.assertEqual(p.read_bytes(), b"x\n")
        self.assertNotEqual(p.read_bytes(), before)

    def test_only_the_last_changes_are_kept(self):
        p = self.ch()
        old = UN.KEEP
        UN.KEEP = 5
        try:
            for i in range(9):
                UN.write(self.root, p, f"v{i}\n".encode(), "a", "01-first")
        finally:
            UN.KEEP = old
        self.assertEqual(len(UN.recent(self.root, 50)), 5)


if __name__ == "__main__":
    unittest.main()
