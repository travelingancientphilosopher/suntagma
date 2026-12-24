"""Two projects open at once: each window shows its own project's builds and no other's."""
import sys
import time
import unittest
from pathlib import Path

from helpers import FakeS, VolumeCase, make_volume

import exports as X
import layout as LY
import shutil


class TwoProjects(VolumeCase):
    def setUp(self):
        super().setUp()
        self.other = make_volume()
        self.addCleanup(shutil.rmtree, self.other, ignore_errors=True)
        self.addCleanup(X.JOBS.clear)

    def test_a_job_belongs_to_one_project(self):
        wait = [sys.executable, "-c", "import time; time.sleep(30)"]
        a = X.start_job("PDF — 01-first", wait, self.root, None)
        b = X.start_job("PDF — 01-first", [sys.executable, "-c", "print(1)"], self.other, None)
        free = X.start_job("Make the new volume", [sys.executable, "-c", "print(1)"], Path.cwd(), None, project=None)
        self.addCleanup(X.cancel, a)
        self.assertEqual([j["id"] for j in X.jobs_of(self.root)], [a])
        self.assertEqual([j["id"] for j in X.jobs_of(self.other)], [b])
        here, there = ({"path": str(r), "name": "x"} for r in (self.root, self.other))
        end = time.time() + 20
        while X.JOBS[b]["status"] == "running" and time.time() < end:
            time.sleep(.05)
        self.assertEqual([j["id"] for j in LY.state(FakeS, here, {"chapter": ["01-first"]})["jobs"]], [a])
        self.assertEqual(LY.state(FakeS, there, {"chapter": ["01-first"]})["jobs"], [])      # its own is finished
        self.assertIsNone(X.job_json(a, 0, self.other))
        self.assertIsNone(X.job_page(FakeS, there, a, self.other))
        X.cancel(a, self.other)                                                              # not theirs to stop
        self.assertEqual(X.job_json(a, 0, self.root)["status"], "running")
        self.assertIsNotNone(X.job_json(free, 0, self.other))


if __name__ == "__main__":
    unittest.main()
