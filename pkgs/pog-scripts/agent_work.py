"""Coordinate agents' Git worktrees and check one is safe to remove.

Worktrunk (`wt`) makes and removes the worktrees. It runs `agent-work check`
before each removal, and a failure stops it.
"""
import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import Path

# Ignored files a build or install makes again. Anything else ignored, such as
# .dev.vars or a local database, may be the only copy.
REBUILT_NAMES = {"node_modules", ".DS_Store", "__pycache__"}
REBUILT = (".astro", ".direnv", "dist", "look", "result", "test-results",
           ".devenv/*", ".devenv/state/files.json", ".devenv/state/tasks.db*",
           ".wrangler/deploy", ".wrangler/tmp", "ios/Gigs.xcodeproj",
           "ios/build/Build", "ios/build/*.noindex", "ios/build/SDK*", "ios/build/SourcePackages",
           "ios/build/Logs", "ios/build/TestResults", "ios/build/info.plist")
# Folders that hold both kinds, so each entry inside is judged on its own.
MIXED = {".devenv", ".devenv/state", ".wrangler", "ios/build"}


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).rstrip("\n")


def trees(root):
    """Every worktree, the main checkout first."""
    records = git(root, "worktree", "list", "--porcelain", "-z")
    return [Path(line[9:]) for line in records.split("\0") if line.startswith("worktree ")]


def state(root):
    return Path(git(root, "rev-parse", "--absolute-git-dir")) / "agent-work.json"


def load(root):
    path = state(root)
    return json.loads(path.read_text()) if path.exists() else {}


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data))
    temp.replace(path)


def dirty(root):
    return bool(git(root, "status", "--porcelain", "--untracked-files=all"))


def held_by(root, commit):
    """Whether merging this work into commit would change nothing."""
    result = subprocess.run(["git", "-C", str(root), "merge-tree", "--write-tree", commit, "HEAD"],
                            capture_output=True, text=True)
    return result.returncode == 0 and result.stdout.strip() == git(root, "rev-parse", commit + "^{tree}")


def merged(root):
    """Whether this work reached origin/main, squash merges included.

    Main may have changed the same lines since, so also look at main as it was
    after each commit that touched these files.
    """
    if held_by(root, "origin/main"):
        return True
    base = git(root, "merge-base", "origin/main", "HEAD")
    files = git(root, "diff", "--name-only", "--no-renames", "-z", base, "HEAD").rstrip("\0").split("\0")
    landings = git(root, "--literal-pathspecs", "rev-list", "--first-parent", f"{base}..origin/main",
                   "--", *files)
    return any(held_by(root, commit) for commit in landings.split())


def local_files(root):
    """Ignored files that removing the worktree would lose for good."""
    ignored = git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
    pending = [entry.rstrip("/") for entry in ignored.split("\0") if entry]
    found = []
    while pending:
        path = pending.pop()
        if path in MIXED and (root / path).is_dir() and not (root / path).is_symlink():
            pending += [f"{path}/{child.name}" for child in (root / path).iterdir()]
        elif Path(path).name not in REBUILT_NAMES and not any(
                fnmatchcase(path, pattern) and path.count("/") == pattern.count("/") for pattern in REBUILT):
            found.append(path)
    return sorted(found)


def reserve(root):
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    branch = git(root, "symbolic-ref", "--short", "HEAD")
    file = common / "agent-tasks.json"
    with (common / "agent-tasks.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        tasks = json.loads(file.read_text()) if file.exists() else {}
        def numbers(text):
            return [int(n) for n in re.findall(r"^\| T(\d+) \|", text, re.M)]
        main = numbers(git(root, "show", "origin/main:docs/tasks.md"))
        local = numbers((root / "docs/tasks.md").read_text())
        if branch not in tasks or tasks[branch] in main:
            tasks[branch] = max([0, *main, *local, *tasks.values()]) + 1
            save(file, tasks)
        print("T" + str(tasks[branch]))


def changes(root):
    tracked = git(root, "diff", "--name-only", "-z", "origin/main...HEAD")
    current = git(root, "diff", "--name-only", "-z", "HEAD")
    other = git(root, "ls-files", "-z", "--others", "--exclude-standard")
    return set((tracked + current + other).split("\0")) - {""}


def status(root):
    owners = {}
    for tree in trees(root)[1:]:
        if not tree.is_dir():
            continue
        data = load(tree)
        if data.get("finished") == git(tree, "rev-parse", "HEAD") and not dirty(tree):
            continue
        behind = git(tree, "rev-list", "--count", "HEAD..origin/main")
        print(tree, git(tree, "rev-parse", "--short", "HEAD"), f"{behind} behind origin/main")
        if data.get("note"):
            print("Handoff", repr(data["note"]))
        if dirty(tree) or not merged(tree):
            for file in changes(tree):
                owners.setdefault(file, []).append(str(tree))
    for file, paths in sorted(owners.items()):
        if len(paths) > 1:
            print("Overlap", repr(file), *paths)


def user_of(root):
    """A process with a file or its working directory in root, or None.

    Leaves out this check and the wt that runs it, but not what started wt: a
    shell or agent sitting in the worktree is using it.
    """
    listing = subprocess.run(["/usr/sbin/lsof", "-nP", "-Fpn"], cwd="/", capture_output=True,
                             encoding="utf-8", errors="replace", timeout=60,
                             # In the C locale lsof escapes names that are not ASCII.
                             env={**os.environ, "LC_ALL": "en_US.UTF-8"}).stdout.splitlines()
    if not listing:
        sys.exit("Cannot list open files.")
    # Taken after the listing, so a process missing here has already ended.
    rows = subprocess.check_output(["/bin/ps", "-axo", "pid=,ppid=,comm="], text=True).splitlines()
    processes = {int(pid): (int(parent), Path(name).name)
                 for pid, parent, name in (row.split(None, 2) for row in rows)}

    def ancestors(pid):
        while pid in processes:
            yield pid
            pid = processes[pid][0]

    top = next((pid for pid in ancestors(os.getpid()) if processes[pid][1] == "wt"), os.getpid())
    pid = 0
    for line in listing:
        if line[0] == "p":
            pid = int(line[1:])
        elif (line[0] == "n" and (line[1:] == str(root) or line[1:].startswith(f"{root}/"))
                and pid in processes and top not in ancestors(pid)):
            return f"{processes[pid][1]} ({pid})"
    return None


def check(root):
    """Exit with the reason if removing this worktree could lose anything."""
    finished = load(root).get("finished")
    if not finished:
        sys.exit("Keeping this worktree: not marked finished. Run agent-work finish in it once merged.")
    if finished != git(root, "rev-parse", "HEAD") or dirty(root):
        sys.exit("Keeping this worktree: changed since it was finished.")
    if not merged(root):
        sys.exit("Keeping this worktree: its work is not in origin/main. Fetch if it was just merged.")
    # `git status` leaves out files marked skip-worktree (S) or assume-unchanged (lower case).
    hidden = [line[2:] for line in git(root, "ls-files", "-v", "-z").split("\0") if line and line[0] != "H"]
    if hidden:
        sys.exit("Keeping this worktree: changes may be hidden from Git: " + ", ".join(hidden))
    local = local_files(root)
    if local:
        sys.exit("Keeping this worktree: holds local files " + ", ".join(local)
                 + ". Move or delete them if they are not needed.")
    user = user_of(root)
    if user:
        sys.exit(f"Keeping this worktree: in use by {user}.")


def finish(root):
    if dirty(root):
        sys.exit("Commit or preserve outstanding work before finishing.")
    save(state(root), {**load(root), "finished": git(root, "rev-parse", "HEAD")})


def handoff(root, note):
    data = load(root)
    if "finished" in data:
        sys.exit("This worktree is finished.")
    save(state(root), {**data, "note": note})


def main():
    parser = argparse.ArgumentParser(prog="agent-work")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="list unfinished worktrees and files edited in more than one")
    sub.add_parser("task", help="reserve a task number for this branch")
    sub.add_parser("handoff", help="leave a note for whoever picks this up").add_argument("note")
    sub.add_parser("finish", help="mark this worktree as merged and done")
    sub.add_parser("check", help="fail if removing this worktree could lose anything")
    args = parser.parse_args()
    root = Path(git(".", "rev-parse", "--show-toplevel")).resolve()
    if args.command == "status":
        return status(root)
    if root == trees(root)[0].resolve():
        sys.exit("This is the main checkout. Run this inside another worktree.")
    if args.command == "handoff":
        return handoff(root, args.note)
    return {"task": reserve, "finish": finish, "check": check}[args.command](root)


if __name__ == "__main__":
    main()
