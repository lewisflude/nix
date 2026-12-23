import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import build_queue as q


class QueueTest(unittest.TestCase):
    def test_capacity(self):
        self.assertTrue(q.conflict("release", "test", False))
        self.assertTrue(q.conflict("browser", "check", False))
        self.assertFalse(q.conflict("check", "xcode", False))
        self.assertTrue(q.conflict("check", "xcode", True))
        self.assertTrue(q.conflict("check", "check", False))
        self.assertFalse(q.conflict("test", "check", False))

    def test_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp)
            env.pop("BUILD_SLOT_CHECK", None)
            env.pop("BUILD_SLOT_LANE", None)
            cmd = [sys.executable, q.__file__]
            marker = Path(tmp, "ready")
            first = subprocess.Popen(cmd + ["test", sys.executable, "-c",
                "import pathlib,time; pathlib.Path('ready').touch(); time.sleep(30)"],
                env=env, cwd=tmp)
            self.addCleanup(first.kill)
            self.wait_for(marker.exists)
            second = subprocess.Popen(cmd + ["test", sys.executable, "-c",
                "import os; assert os.environ['BUILD_SLOT_CHECK']=='1'; exit(7)"], env=env)
            self.addCleanup(second.kill)
            self.wait_for(lambda: "waiting" in subprocess.check_output(
                cmd + ["status"], text=True, env=env))
            self.assertIsNone(second.poll())
            first.terminate()
            first.wait(timeout=5)
            self.assertEqual(second.wait(timeout=6), 7)
            self.assertIn("7", subprocess.check_output(cmd + ["history"], text=True, env=env))

    def test_nested_release(self):
        result = subprocess.run([sys.executable, q.__file__, "release", "/usr/bin/true"],
            env=dict(os.environ, BUILD_SLOT_LANE="xcode", BUILD_SLOT_XCODE="1"))
        self.assertNotEqual(result.returncode, 0)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 8
        while not predicate():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.1)


if __name__ == "__main__":
    unittest.main()
