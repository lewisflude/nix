import fcntl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_queue
import agent_monitor


class Monitor(unittest.TestCase):
    def test_activity(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build_queue, "ROOT", Path(tmp)):
            db = build_queue.database()
            db.executemany("INSERT INTO jobs(lane,cwd,queued,started,ended,result) VALUES(?,?,?,?,?,?)", [
                ("check", "/private/branch", 10, 20, 60, 0),
                ("check", "/private/branch", 30, 50, 70, 1),
                ("check", "/private/branch", 70, None, None, None),
            ])
            db.commit()
            db.close()
            with (Path(tmp) / "live-3").open("a") as lease:
                fcntl.flock(lease, fcntl.LOCK_EX)
                result = agent_monitor.activity(Path(tmp), 100)
            self.assertEqual(agent_monitor.activity(Path(tmp), 100)["waiting"], 0)
            self.assertEqual(result["waiting"], 1)
            self.assertEqual(result["jobs"][0]["wait_seconds"], 30)
            self.assertEqual(result["history"]["check"],
                             dict(runs=2, failures=1, mean_wait=15, mean_run=30))
            self.assertNotIn("/private", str(result))

    def test_helper_groups(self):
        rows = "1 0 1.0 256 codex\n2 1 2.0 1024 mcpbridge\n3 1 0 512 node\n4 3 1 512 node"
        result = agent_monitor.helpers(rows)
        self.assertEqual(result["bridges"]["rss_mib"], 1)
        self.assertEqual(result["other_candidates"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
