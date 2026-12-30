"""Local queue, capacity and aggregate helper metrics. No arguments or paths exported."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time


def live(path):
    try:
        with path.open("r") as lease:
            fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        return False
    return False


def activity(root, now):
    file = root / "jobs.sqlite"
    jobs = []
    history = {}
    if file.is_file():
        db = sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            for key, lane, queued, started in db.execute(
                "SELECT id,lane,queued,started FROM jobs WHERE ended IS NULL ORDER BY id"
            ):
                # The kernel releases this lease if a waiting launcher dies.
                if not live(root / f"live-{key}"):
                    continue
                jobs.append(dict(ticket=key, lane=lane, state="running" if started else "waiting",
                                 wait_seconds=round((started or now) - queued),
                                 run_seconds=round(now - (started or now))))
            for lane, runs, failed, wait, duration in db.execute("""
                SELECT lane, count(*), sum(result != 0), avg(started-queued), avg(ended-started)
                FROM jobs WHERE ended >= ? AND started IS NOT NULL GROUP BY lane
            """, (now - 30 * 86400,)):
                history[lane] = dict(runs=runs, failures=failed, mean_wait=round(wait, 1),
                                     mean_run=round(duration, 1))
        finally:
            db.close()
    return dict(jobs=jobs, waiting=sum(j["state"] == "waiting" for j in jobs), history=history)


def helpers(output):
    rows = [row.split(None, 4) for row in output.splitlines() if row.strip()]
    agents = {pid for pid, _, _, _, name in rows if name in ("codex", "claude")
              or name.startswith(".claude-")}
    groups = {"bridges": [], "other_candidates": []}
    for _, parent, cpu, rss, name in rows:
        if parent not in agents:
            continue
        if name.startswith("mcp"):
            group = "bridges"
        elif name.startswith(("node", "python", "uv", ".uv-", "npm", "npx")):
            group = "other_candidates"
        else:
            continue
        groups[group].append((float(cpu), int(rss)))
    return {group: dict(count=len(items), cpu_percent=round(sum(x for x, _ in items), 1),
                        rss_mib=round(sum(y for _, y in items) / 1024, 1))
            for group, items in groups.items()}


def report():
    """Read Mac capacity, queue status, aggregate helper resources and 30-day timings."""
    home = Path.home()
    result = activity(home / "Library/Application Support/build-slot", time.time())
    result.update(free_gib=round(shutil.disk_usage(home).free / 2**30, 1),
                  cpus=os.cpu_count(), load_5m=round(os.getloadavg()[1], 1))
    try:
        rows = subprocess.check_output(["/bin/ps", "-Aco", "pid=,ppid=,pcpu=,rss=,ucomm="],
                                       text=True, timeout=5, errors="replace")
        result["helpers"] = helpers(rows)
    except (OSError, ValueError, subprocess.SubprocessError):
        result["helpers"] = "Process sample unavailable"
    return result


def dashboard(data):
    print(f"{data['free_gib']} GiB free    5m load {data['load_5m']}    {data['cpus']} CPUs"
          f"    {data['waiting']} waiting")
    for job in data["jobs"]:
        print("#{ticket} {lane:9} {state:8}  wait {wait_seconds}s  run {run_seconds}s".format(**job))
    print("\nLast 30 days       runs   failures   mean wait   mean run")
    for lane, row in data["history"].items():
        print(f"{lane:18} {row['runs']:4} {row['failures']:10} {row['mean_wait']:10.1f}s"
              f" {row['mean_run']:9.1f}s")
    print("\nDirect agent helpers (estimates)")
    if isinstance(data["helpers"], str):
        print(data["helpers"])
    else:
        for group, row in data["helpers"].items():
            print(f"{group:18} {row['count']:4}  {row['cpu_percent']}% CPU  {row['rss_mib']} MiB RSS")


if __name__ == "__main__":
    if sys.argv[1:] == ["--mcp"]:
        from mcp.server.mcpserver import MCPServer
        server = MCPServer("agent-monitor")
        server.tool()(report)
        server.run(transport="stdio")
    elif sys.argv[1:] == ["--json"]:
        print(json.dumps(report()))
    elif len(sys.argv) == 1:
        dashboard(report())
    else:
        sys.exit("usage: agent-monitor [--json | --mcp]")
