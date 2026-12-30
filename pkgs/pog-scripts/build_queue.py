"""Per-user admission and history. No command arguments or environment in the log."""
import fcntl
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path.home() / "Library/Application Support/build-slot"
LEGACY = Path.home() / "Library/Caches/build-slot"
LANES = {"check": "check-0", "browser": "check-0", "test": "check-1",
         "xcode": "xcode-0", "release": "xcode-0"}


def conflict(a, b, pressure):
    return pressure or "release" in (a, b) or LANES[a] == LANES[b]


def database():
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(ROOT / "jobs.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS jobs(
        id INTEGER PRIMARY KEY, lane TEXT, pid INTEGER, cwd TEXT, interactive INTEGER,
        queued REAL, started REAL, ended REAL, result INTEGER)""")
    return db


def active(db):
    rows = []
    for row in db.execute("SELECT * FROM jobs WHERE ended IS NULL ORDER BY id"):
        path = ROOT / f"live-{row['id']}"
        with path.open("a") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                rows.append(row)
            else:
                db.execute("UPDATE jobs SET ended=?, result=125 WHERE id=?", (time.time(), row["id"]))
                path.unlink(missing_ok=True)
    return rows


def status(db, history):
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = (db.execute("SELECT * FROM jobs WHERE ended IS NOT NULL ORDER BY ended DESC LIMIT 25")
                if history else active(db))
        for row in rows:
            start = row["started"]
            end = row["ended"] or time.time()
            state = str(row["result"]) if history else ("running" if start else "waiting")
            print(f"#{row['id']} {state:8} {row['lane']:8} pid={row['pid']} "
                  f"wait={(start or end)-row['queued']:.0f}s run={end-(start or end):.0f}s "
                  f"{row['cwd']!r}")


def pressure():
    # A five-minute average keeps a brief burst from serialising every job.
    if os.getloadavg()[1] > (os.cpu_count() or 1) * 1.5:
        return True
    if sys.platform == "darwin":
        level = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                               capture_output=True, text=True)
        return level.returncode == 0 and level.stdout.strip() in ("2", "4")
    return False


def head_start(lane, command, interactive=False):
    focused = lane == "xcode" and any(arg.startswith("-only-testing:") for arg in command)
    return int(interactive or focused)


def priority(row):
    # Terminals and selected tests can pass queued work for up to 30 seconds.
    return row["queued"] - 30 * row["interactive"], row["id"]


def acquire(db, ticket, lane):
    previous = None
    while True:
        busy = pressure()
        with db:
            db.execute("BEGIN IMMEDIATE")
            jobs = active(db)
            me = next(j for j in jobs if j["id"] == ticket)
            blockers = [j for j in jobs if j["id"] != ticket and
                        (j["started"] or priority(j) < priority(me)) and
                        conflict(j["lane"], lane, busy)]
            if not blockers:
                # Honour pre-upgrade jobs and the simulator cleanup lock.
                locks = []
                LEGACY.mkdir(mode=0o700, parents=True, exist_ok=True)
                names = sorted(set(LANES.values()) if lane == "release" else [LANES[lane]])
                for path in (folder / name for folder in (ROOT, LEGACY) for name in names):
                    handle = path.open("a")
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        handle.close()
                        for lock in locks:
                            lock.close()
                        break
                    locks.append(handle)
                else:
                    if lane != "test" and shutil.disk_usage(Path.cwd()).free < 10 * 2**30:
                        sys.exit("Heavy jobs require 10 GiB free. Clear unused build products and retry.")
                    db.execute("UPDATE jobs SET started=? WHERE id=?", (time.time(), ticket))
                    return locks
            reason = ", ".join(f"#{j['id']} {j['lane']}" for j in blockers) or "external lock"
            if reason != previous:
                print(f"#{ticket} {lane} waiting for {reason}" +
                      (" (resource pressure)" if busy else ""), file=sys.stderr)
                previous = reason
        time.sleep(1)


def execute(command, locks):
    try:
        child = subprocess.Popen(command, pass_fds=[lock.fileno() for lock in locks])
    except FileNotFoundError:
        return 127
    except PermissionError:
        return 126
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda number, frame: child.send_signal(number))
    code = child.wait()
    return code if code >= 0 else 128 - code


def main(args):
    if args in (["status"], ["history"]):
        status(database(), args[0] == "history")
        return 0
    if len(args) < 2 or args[0] not in LANES:
        sys.exit("usage: build-slot {check|browser|test|xcode|release} command ... | status | history")
    lane, *command = args
    marker = "BUILD_SLOT_" + ("XCODE" if lane in ("xcode", "release") else "CHECK")
    parent = os.getenv("BUILD_SLOT_LANE")
    if parent:
        if parent == "release" or parent == lane or (
            parent in ("check", "browser") and lane in ("check", "test")
        ):
            return execute(command, [])
        sys.exit(f"Cannot acquire {lane} from {parent}. Queue the outer job as release.")
    if os.environ.get(marker) == "1":
        return execute(command, [])
    free = shutil.disk_usage(Path.cwd()).free / 2**30
    if free < 20:
        print(f"Low disk space ({free:.1f} GiB). Run mac-health.", file=sys.stderr)
    db = database()
    with db:
        db.execute("DELETE FROM jobs WHERE ended < ?", (time.time() - 30 * 86400,))
        interactive = sys.stdin.isatty() and not os.getenv("CODEX_THREAD_ID") and not os.getenv("CLAUDECODE")
        ticket = db.execute("""INSERT INTO jobs(lane,pid,cwd,interactive,queued)
            VALUES(?,?,?,?,?)""", (lane, os.getpid(), os.getcwd(), head_start(lane, command, interactive),
                                   time.time())).lastrowid
        live = ROOT / f"live-{ticket}"
        lease = live.open("a")
        fcntl.flock(lease, fcntl.LOCK_EX)
    code = 125
    try:
        locks = acquire(db, ticket, lane)
        os.environ["BUILD_SLOT_LANE"] = lane
        os.environ[marker] = "1"
        if lane == "release":
            os.environ["BUILD_SLOT_CHECK"] = "1"
        code = execute(command, [lease, *locks])
        return code
    finally:
        with db:
            db.execute("UPDATE jobs SET ended=?, result=? WHERE id=?", (time.time(), code, ticket))
            live.unlink(missing_ok=True)
        lease.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
