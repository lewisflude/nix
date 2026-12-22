{ pkgs, pog }:
let
  runner = pkgs.writeText "build-slot.py" ''
    import fcntl
    import os
    import sys
    import time
    from pathlib import Path

    if len(sys.argv) < 3 or sys.argv[1] not in ("check", "xcode"):
        sys.exit("usage: build-slot {check|xcode} command [args...]")

    lane, command = sys.argv[1], sys.argv[2:]
    marker = "BUILD_SLOT_" + lane.upper()
    if os.environ.get(marker) != "1":
        root = Path.home() / "Library" / "Caches" / "build-slot"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        slots = 1 if lane == "xcode" else 2
        waiting = False
        while True:
            for index in range(slots):
                lock = (root / f"{lane}-{index}").open("a")
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    lock.close()
                    continue
                break
            else:
                if not waiting:
                    print(f"Waiting for a {lane} slot...", file=sys.stderr)
                    waiting = True
                time.sleep(0.5)
                continue
            break
        # Keep the advisory lock across exec. The kernel releases it on exit.
        os.set_inheritable(lock.fileno(), True)
        os.environ[marker] = "1"
    try:
        os.execvp(command[0], command)
    except FileNotFoundError:
        sys.exit(127)
    except PermissionError:
        sys.exit(126)
  '';
in
pog.pog {
  name = "build-slot";
  version = "1.0.0";
  description = "Limit concurrent local verification and Xcode jobs across worktrees";
  parsing = "disabled";
  script = _: ''
    # Pog prepends an empty path segment when there are no runtime inputs.
    export PATH="''${PATH#:}"
    exec ${pkgs.python3}/bin/python3 -I ${runner} "$@"
  '';
}
