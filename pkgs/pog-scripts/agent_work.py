"""Manage local Git worktrees without copying secrets or mutable build outputs."""
import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).rstrip("\n")


def trees(root):
    records = git(root, "worktree", "list", "--porcelain", "-z")
    return [Path(line[9:]) for line in records.split("\0") if line.startswith("worktree ")]


def state(root):
    return Path(git(root, "rev-parse", "--absolute-git-dir")) / "agent-work.json"


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data))
    temp.replace(path)


def start(root, name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
        sys.exit("Use a short lowercase name with digits or hyphens.")
    base = Path.home() / "Developer/agent-work" / trees(root)[0].name
    dest = base / name
    if dest.exists():
        sys.exit("Choose a new workspace outside the current checkout.")
    base.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(root), "worktree", "add", "-q", "--no-track",
                    "-b", "agent/" + name, str(dest), "origin/main"], check=True)
    save(state(dest), {"created": time.time(), "owner": os.getenv("CODEX_THREAD_ID")
                       or os.getenv("CLAUDE_SESSION_ID") or "terminal"})
    if (dest / "pnpm-lock.yaml").is_file():
        subprocess.run(["pnpm", "install", "--frozen-lockfile", "--prefer-offline"],
                       cwd=dest, stdout=sys.stderr, check=True)
    return dest


def reserve(root, common):
    branch = git(root, "symbolic-ref", "--short", "HEAD")
    if not branch.startswith("agent/") or not state(root).is_file():
        sys.exit("Reserve a task inside a managed task branch.")
    file = common / "agent-tasks.json"
    with (common / "agent-tasks.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        tasks = json.loads(file.read_text()) if file.exists() else {}
        local = (root / "docs/tasks.md").read_text()
        main = git(root, "show", "origin/main:docs/tasks.md")
        taken = [int(n) for n in re.findall(r"^\| T(\d+) \|", main + "\n" + local, re.M)]
        if branch not in tasks or tasks[branch] in [
            int(n) for n in re.findall(r"^\| T(\d+) \|", main, re.M)
        ]:
            tasks[branch] = max([0, *taken, *tasks.values()]) + 1
            save(file, tasks)
        print("T" + str(tasks[branch]))


def changes(root):
    tracked = git(root, "diff", "--name-only", "-z", "origin/main...HEAD")
    current = git(root, "diff", "--name-only", "-z", "HEAD")
    other = git(root, "ls-files", "-z", "--others", "--exclude-standard")
    return set((tracked + current + other).split("\0")) - {""}


def identity(root, common):
    return (root.resolve() == root and (root / ".git").exists()
            and Path(git(root, "rev-parse", "--show-toplevel")).resolve() == root
            and Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve() == common.resolve())


def clean(root, data, apply, common):
    target = root / "ios/build/Build"
    if not target.is_dir() or target.resolve() != target:
        return
    size = subprocess.check_output(["du", "-sk", str(target)], text=True).split()[0]
    eligible = (data.get("finished") == git(root, "rev-parse", "HEAD")
                and not git(root, "status", "--porcelain", "--untracked-files=all")
                and not git(root, "ls-files", "ios/build/Build")
                and subprocess.run(["git", "-C", str(root), "check-ignore", "-q",
                                    "ios/build/Build"]).returncode == 0)
    print(f"{int(size)/1024:.0f} MiB {target!s} {'eligible' if eligible else 'protected'}")
    if not (eligible and apply):
        return
    cache = Path.home() / "Library/Caches/build-slot"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (cache / "xcode-0").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if subprocess.run(["/usr/bin/pgrep", "-x", "xcodebuild"], stdout=subprocess.DEVNULL).returncode != 1:
            sys.exit("Cannot confirm Xcode is idle.")
        opened = subprocess.run(["/usr/sbin/lsof", "-nP", "-Ff", "+D", str(target)],
                                capture_output=True, timeout=30)
        if opened.returncode != 1 or opened.stdout or opened.stderr:
            sys.exit("Open files or incomplete inspection. Keeping build products.")
        if not identity(root, common) or target.resolve() != target or git(root, "status", "--porcelain"):
            sys.exit("Workspace changed during cleanup.")
        if git(root, "rev-parse", "HEAD") != data["finished"]:
            sys.exit("Workspace moved during cleanup.")
        shutil.rmtree(target)
        print("Removed", target)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("start").add_argument("name")
    launch = sub.add_parser("run")
    launch.add_argument("name")
    launch.add_argument("program", nargs=argparse.REMAINDER)
    sub.add_parser("handoff").add_argument("note")
    sub.add_parser("task")
    sub.add_parser("status")
    sub.add_parser("finish")
    sub.add_parser("clean").add_argument("--apply", action="store_true")
    args = parser.parse_args()
    root = Path(git(".", "rev-parse", "--show-toplevel"))
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    if args.command == "start":
        print(start(root, args.name))
        return
    if args.command == "run":
        if not args.program:
            parser.error("Supply a command to launch in the new workspace.")
        os.chdir(start(root, args.name))
        os.environ["PWD"] = os.getcwd()
        os.execvp(args.program[0], args.program)
    if args.command == "task":
        return reserve(root, common)
    if args.command in ("finish", "handoff"):
        path = state(root)
        if not path.exists():
            sys.exit("Run this inside a workspace created by agent-work.")
        data = json.loads(path.read_text())
        if args.command == "handoff":
            if "finished" in data:
                sys.exit("This workspace is finished.")
            data["note"] = args.note
            save(path, data)
            return
        if git(root, "status", "--porcelain"):
            sys.exit("Commit or preserve outstanding work before finishing.")
        data["finished"] = git(root, "rev-parse", "HEAD")
        save(path, data)
        return
    owners = {}
    for tree in trees(root):
        if not tree.is_dir() or not identity(tree, common):
            continue
        path = state(tree)
        data = json.loads(path.read_text()) if path.exists() else {}
        if args.command == "clean":
            clean(tree, data, args.apply, common)
        elif data and not data.get("finished"):
            behind = git(tree, "rev-list", "--count", "HEAD..origin/main")
            print(tree, data["owner"], git(tree, "rev-parse", "--short", "HEAD"),
                  f"{behind} behind origin/main")
            if data.get("note"):
                print("Handoff", repr(data["note"]))
            for file in changes(tree):
                owners.setdefault(file, []).append(str(tree))
    for file, paths in sorted(owners.items()):
        if len(paths) > 1:
            print("Overlap", repr(file), *paths)


if __name__ == "__main__":
    main()
