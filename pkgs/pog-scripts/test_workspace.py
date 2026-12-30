"""Run on macOS with `python3 -B pkgs/pog-scripts/test_workspace.py`.

The Worktrunk tests need `wt` on the PATH and are skipped without it.
"""
import concurrent.futures
import os
from pathlib import Path
import shutil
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
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "repo"
        self.root.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), GIT_CONFIG_GLOBAL="/dev/null",
                        GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.com",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.com")
        self.git("init", "-q", "-b", "main")
        (self.root / "docs").mkdir()
        (self.root / "docs/tasks.md").write_text("| T44 | existing |\n")
        (self.root / "ios").mkdir()
        (self.root / "ios/project.yml").touch()
        for name in ("DrawingRules", "GigCalendar"):
            package = self.root / "ios" / name
            package.mkdir()
            (package / "Package.swift").touch()
        (self.root / ".gitignore").write_text("ios/build/\nios/*/.build/\nnode_modules/\n.dev.vars\n.devenv/\n.wrangler/\n")
        self.git("add", ".")
        self.git("commit", "-qm", "init")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def run_in(self, cwd, *args):
        return subprocess.run([str(arg) for arg in args], cwd=cwd, env=self.env, text=True, capture_output=True)

    def git(self, *args, cwd=None):
        result = self.run_in(cwd or self.root, "git", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def tool(self, *args, cwd=None):
        result = self.run_in(cwd or self.root, sys.executable, TOOL, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def refused(self, *args, cwd=None):
        result = self.run_in(cwd or self.root, sys.executable, TOOL, *args)
        self.assertEqual(result.returncode, 1, result.stdout)
        return result.stderr

    def start(self, name):
        root = self.home / name
        self.git("worktree", "add", "-q", "--no-track", "-b", name, root, "origin/main")
        return root

    def commit(self, root, name):
        (root / name).write_text(name)
        self.git("add", name, cwd=root)
        self.git("commit", "-qm", name, cwd=root)

    def finished(self, name, merged=True):
        root = self.start(name)
        self.commit(root, name + "-one")
        self.commit(root, name + "-two")
        if merged:
            self.git("merge", "-q", "--squash", name)
            self.git("commit", "-qm", "squash " + name)
            self.commit(self.root, name + "-later")
            self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.tool("finish", cwd=root)
        return root

    def test_reservations_and_conflict(self):
        self.assertIn("worktree", self.refused("task"))
        a, b = self.start("first"), self.start("second")
        with concurrent.futures.ThreadPoolExecutor() as pool:
            ids = list(pool.map(lambda root: self.tool("task", cwd=root), (a, b)))
        self.assertEqual(set(ids), {"T45", "T46"})
        self.assertEqual(self.tool("task", cwd=a), ids[0])
        for root in (a, b):
            (root / "docs/tasks.md").write_text("changed")
        self.assertIn(f"Overlap 'docs/tasks.md' {a} {b}", self.tool("status"))

    def test_status_skips_a_reused_temporary_directory(self):
        old = self.start("old")
        old.rename(self.home / "moved")
        old.mkdir()
        current = self.start("current")
        self.assertIn(str(current), self.tool("status"))

    def test_cleanup_only_offers_unchanged_finished_managed_worktrees(self):
        managed = self.home / "Developer/agent-work/repo"
        managed.mkdir(parents=True)
        def move(path):
            self.git("worktree", "move", path, managed / path.name)
            return managed / path.name
        done = move(self.finished("done"))
        secret = move(self.finished("secret"))
        (secret / ".dev.vars").touch()
        move(self.start("pending"))
        self.finished("outside")
        report = self.tool("cleanup")
        self.assertEqual(report, str(done))
        self.assertTrue(done.exists())
        if shutil.which("wt"):
            self.tool("cleanup", "--apply")
            self.assertFalse(done.exists())
            self.assertTrue((secret / ".dev.vars").exists())
            self.assertTrue(self.git("rev-parse", "refs/heads/done"))

    def test_status_leaves_out_merged_work(self):
        a, b = self.finished("old"), self.start("new")
        (a.parent / "repo/.git/worktrees/old/agent-work.json").unlink()
        (b / "old-one").write_text("edited again")
        report = self.tool("status")
        self.assertIn(str(b), report)
        self.assertNotIn("Overlap", report)

    def test_handoff_and_finish(self):
        a = self.start("one")
        self.tool("handoff", "Waiting for browser checks", cwd=a)
        self.assertIn("Waiting for browser checks", self.tool("status"))
        (a / "note").touch()
        self.assertIn("Commit", self.refused("finish", cwd=a))
        (a / "note").unlink()
        self.tool("finish", cwd=a)
        self.assertNotIn(str(a), self.tool("status"))
        (a / "note").touch()
        self.assertIn(str(a), self.tool("status"))
        self.assertIn("finished", self.refused("handoff", "more", cwd=a))
        self.assertIn("worktree", self.refused("finish"))

    def test_check_passes_when_nothing_can_be_lost(self):
        a = self.finished("done")
        for path in ("node_modules/x", "ios/build/Build/x", "ios/build/Index.noindex/x", ".wrangler/tmp/x",
                     "ios/build/xcodegen-cache", "ios/DrawingRules/.build/x", "ios/GigCalendar/.build/x",
                     ".devenv/profile/x", ".devenv/state/files.json", ".devenv/state/tasks.db-wal"):
            (a / path).parent.mkdir(parents=True, exist_ok=True)
            (a / path).touch()
        (a / ".dev.vars").symlink_to("/nix/store/generated")
        self.tool("check", cwd=a)
        (a / ".dev.vars").unlink()
        (a / ".dev.vars").symlink_to(self.home / "elsewhere")
        self.assertIn("holds local files .dev.vars", self.refused("check", cwd=a))

    def test_check_when_main_changed_the_same_lines(self):
        for name, landed in (("landed", True), ("never-landed", False)):
            a = self.start(name)
            (a / "docs/tasks.md").write_text(f"{name}\n")
            self.git("commit", "-qam", name, cwd=a)
            if landed:
                self.git("merge", "-q", "--squash", name)
                self.git("commit", "-qm", "squash " + name)
            (self.root / "docs/tasks.md").write_text(f"main after {name}\n")
            self.git("commit", "-qam", "later")
            self.git("update-ref", "refs/remotes/origin/main", "HEAD")
            self.tool("finish", cwd=a)
            if landed:
                self.tool("check", cwd=a)
            else:
                self.assertIn("not in origin/main", self.refused("check", cwd=a))

    def test_check_refuses(self):
        self.assertIn("not marked finished", self.refused("check", cwd=self.start("unfinished")))
        moved = self.finished("moved")
        self.commit(moved, "more")
        self.assertIn("changed since it was finished", self.refused("check", cwd=moved))
        dirty = self.finished("dirty")
        (dirty / "notes").touch()
        self.assertIn("changed since it was finished", self.refused("check", cwd=dirty))
        self.assertIn("not in origin/main", self.refused("check", cwd=self.finished("unmerged", merged=False)))
        secrets = self.finished("secrets")
        (secrets / ".dev.vars").touch()
        self.assertIn("holds local files .dev.vars", self.refused("check", cwd=secrets))
        self.assertIn("main checkout", self.refused("check"))
        hidden = self.finished("hidden")
        self.git("update-index", "--skip-worktree", "docs/tasks.md", cwd=hidden)
        (hidden / "docs/tasks.md").write_text("only copy")
        self.assertIn("hidden from Git: docs/tasks.md", self.refused("check", cwd=hidden))

    def test_check_looks_inside_build_folders(self):
        a = self.finished("kept")
        for path in (".devenv/state/postgres", ".wrangler/state", "ios/build/Crash.xcresult"):
            (a / path).mkdir(parents=True)
            (a / path / "data").touch()
            self.assertIn(f"holds local files {path}", self.refused("check", cwd=a))
            shutil.rmtree(a / path)
        self.tool("check", cwd=a)

    def test_check_refuses_while_in_use(self):
        a = self.finished("busy")
        with subprocess.Popen(["/bin/sleep", "60"], cwd=a) as process:
            try:
                self.assertIn(f"in use by sleep ({process.pid})", self.refused("check", cwd=a))
            finally:
                process.kill()
        self.tool("check", cwd=a)

    def test_check_sees_open_files_and_any_name(self):
        self.env["LC_ALL"] = "C"
        a = self.finished("caf\u00e9")
        with subprocess.Popen(["/usr/bin/tail", "-f", a / "docs/tasks.md"], cwd="/",
                              stdout=subprocess.PIPE) as process:
            try:
                process.stdout.readline()
                self.assertIn(f"in use by tail ({process.pid})", self.refused("check", cwd=a))
            finally:
                process.kill()

    def test_check_refuses_without_a_process_list(self):
        empty = subprocess.CompletedProcess([], 1, "", "")
        with patch("subprocess.run", return_value=empty), self.assertRaises(SystemExit):
            agent_work.user_of(self.root)

    @unittest.skipUnless(shutil.which("wt"), "needs Worktrunk")
    def test_worktrunk_obeys_the_check(self):
        config = self.home / "wt.toml"
        config.write_text(f'[pre-remove]\nagent-work = "{sys.executable} {TOOL} check"\n')
        def wt(*args, cwd=None):
            return self.run_in(cwd or self.root, "wt", "--config", config, *args)
        done, single, secrets, unfinished = (self.finished("done"), self.finished("single"),
                                             self.finished("secrets"), self.start("unfinished"))
        (secrets / ".dev.vars").touch()
        for root in (secrets, unfinished):
            for force in ((), ("--force",)):
                self.assertNotEqual(wt("remove", "--foreground", *force, root.name).returncode, 0)
        inside = wt("remove", "--foreground", cwd=done)
        self.assertEqual(inside.returncode, 0, inside.stderr)
        result = wt("step", "prune", "--min-age=0s", "--foreground")
        self.assertIn("holds local files .dev.vars", result.stderr)
        self.assertEqual([root.exists() for root in (done, single, secrets, unfinished)],
                         [False, False, True, True], result.stderr)
        self.assertTrue((secrets / ".dev.vars").exists())


if __name__ == "__main__":
    unittest.main()
