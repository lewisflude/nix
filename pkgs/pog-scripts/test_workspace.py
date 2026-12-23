import concurrent.futures
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import agent_work

TOOL = Path(__file__).with_name("agent_work.py")


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = dict(os.environ, HOME=str(self.root))
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True)
        git("init", "-q", "-b", "main")
        (self.root / "docs").mkdir()
        (self.root / "docs/tasks.md").write_text("| T44 | existing |\n")
        (self.root / ".gitignore").write_text("ios/build/\n")
        git("add", ".")
        git("-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "--no-gpg-sign", "-qm", "init")
        git("update-ref", "refs/remotes/origin/main", "HEAD")

    def tool(self, *args, cwd=None):
        return subprocess.check_output([sys.executable, str(TOOL), *args], text=True,
                                       cwd=cwd or self.root, env=self.env).strip()

    def test_reservations_and_conflict(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.tool("task")
        a = Path(self.tool("start", "first"))
        b = Path(self.tool("start", "second"))
        with concurrent.futures.ThreadPoolExecutor() as pool:
            ids = list(pool.map(lambda root: self.tool("task", cwd=root), (a, b)))
        self.assertEqual(set(ids), {"T45", "T46"})
        self.assertEqual(self.tool("task", cwd=a), ids[0])
        for root in (a, b):
            (root / "docs/tasks.md").write_text("changed")
        self.assertIn("docs/tasks.md", self.tool("status"))
        self.assertNotEqual(a, b)

    def test_launch_and_handoff(self):
        a = Path(self.tool("run", "one", sys.executable, "-c", "import os; print(os.getcwd())"))
        self.assertNotEqual(a, self.root)
        self.assertTrue((a / "docs/tasks.md").exists())
        self.tool("handoff", "Waiting for browser checks", cwd=a)
        self.assertIn("Waiting for browser checks", self.tool("status"))
        self.tool("finish", cwd=a)
        self.assertNotIn("Waiting for browser checks", self.tool("status"))

    def test_cleanup(self):
        a = Path(self.tool("start", "cache"))
        target = a / "ios/build/Build"
        target.mkdir(parents=True)
        (target / "cache").touch()
        self.tool("clean", "--apply")
        self.assertTrue(target.exists())
        self.tool("finish", cwd=a)
        self.tool("clean")
        self.assertTrue(target.exists())
        run = subprocess.run
        def idle(args, **kwargs):
            if args[0] in ("/usr/bin/pgrep", "/usr/sbin/lsof"):
                return subprocess.CompletedProcess(args, 1, b"", b"")
            return run(args, **kwargs)
        with patch("subprocess.run", side_effect=idle), patch.dict(os.environ, self.env):
            data = {"finished": agent_work.git(a, "rev-parse", "HEAD")}
            with self.assertRaises(SystemExit):
                agent_work.clean(a, data, True, self.root / "other")
            self.assertTrue(target.exists())
            agent_work.clean(a, data, True, self.root / ".git")
        self.assertFalse(target.exists())
        self.assertTrue((a / "docs/tasks.md").exists())


if __name__ == "__main__":
    unittest.main()
