{ pkgs, pog }:
let
  runner = pkgs.writeText "sim-cleanup.py" ''
    import argparse
    import fcntl
    import hashlib
    import json
    import os
    import re
    import subprocess
    from contextlib import ExitStack
    from datetime import datetime, timedelta, timezone
    from pathlib import Path

    repo = Path.home() / "Code/beigethreat"
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)

    def protected_names():
        # ios/scripts/test.sh hashes the output of pwd, including the newline.
        # Account for logical paths under the /tmp symlink as well.
        entries = subprocess.check_output([
            "${pkgs.git}/bin/git", "-C", repo, "worktree", "list", "--porcelain", "-z"
        ], env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"}).split(b"\0")
        if b"worktree " + os.fsencode(repo) not in entries:
            raise SystemExit("Cannot verify the Gigs checkout")
        names = set()
        for entry in entries:
            if entry.startswith(b"worktree "):
                root = entry.removeprefix(b"worktree ")
                for location in (root, root.removeprefix(b"/private")):
                    digest = hashlib.sha1(location + b"/ios\n").hexdigest()
                    names.add("Gigs tests " + digest[:8])
        return names

    def simctl(*args):
        # Avoid developer-shell SDK and toolchain overrides.
        env = {k: os.environ[k] for k in ("HOME", "USER", "TMPDIR") if k in os.environ}
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        return subprocess.check_output(["/usr/bin/xcrun", "simctl", *args], env=env)

    def eligible(device, protected):
        if (device.get("state") != "Shutdown"
                or device.get("name") in protected
                or not re.fullmatch(r"Gigs tests [0-9a-f]{8}", device.get("name", ""))
                or not re.fullmatch(r"[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}", device.get("udid", ""))):
            return False
        try:
            return datetime.fromisoformat(device.get("lastUsedAt", "")) < cutoff
        except (ValueError, TypeError):
            return False

    def inventory():
        devices = json.loads(simctl("list", "devices", "-j"))["devices"]
        return [d for group in devices.values() for d in group]

    def candidates(devices):
        protected = protected_names()
        return {d["udid"]: d for d in devices if eligible(d, protected)}

    def cleanup(devices):
        # Coordinate with build-slot and skip unwrapped xcodebuild jobs too.
        with ExitStack() as locks:
            for folder in ("Application Support", "Caches"):
                root = Path.home() / "Library" / folder / "build-slot"
                root.mkdir(mode=0o700, parents=True, exist_ok=True)
                lock = locks.enter_context((root / "xcode-0").open("a"))
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return
            for udid, device in devices.items():
                current = candidates(inventory()).get(udid)
                if not current or current["name"] != device["name"]:
                    continue
                if subprocess.run(["/usr/bin/pgrep", "-qx", "xcodebuild"]).returncode != 1:
                    return
                simctl("delete", udid)
                print("Deleted", device["name"], udid)

    def main():
        parser = argparse.ArgumentParser(description="Preview disused Gigs simulators idle for more than a week.")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--apply", action="store_true", help="Delete eligible devices")
        mode.add_argument("--json", action="store_true", help="Print the preview as JSON")
        args = parser.parse_args()
        all_devices = inventory()
        devices = candidates(all_devices)
        size = sum(d.get("dataPathSize", 0) for d in devices.values())
        if args.json:
            print(json.dumps({
                "eligibleBytes": size,
                "devices": list(devices.values()),
                "totalCount": len(all_devices),
                "bootedCount": sum(d.get("state") == "Booted" for d in all_devices),
            }))
        elif args.apply:
            if devices:
                cleanup(devices)
        else:
            for device in devices.values():
                print(device["name"], device["udid"], device["lastUsedAt"])
            print(f"Eligible for deletion: {len(devices)} simulators ({size / 2**30:.2f} GiB)")

    if __name__ == "__main__":
        main()
  '';
in
pog.pog {
  name = "sim-cleanup";
  version = "1.0.0";
  description = "Preview or remove idle Gigs simulators from retired worktrees";
  parsing = "disabled";
  script = _: ''
    export PATH="''${PATH#:}"
    exec ${pkgs.python3}/bin/python3 -I ${runner} "$@"
  '';
}
