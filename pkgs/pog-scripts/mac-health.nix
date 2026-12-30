{
  pkgs,
  pog,
  simCleanup,
}:
let
  report = pkgs.writeText "mac-health.py" ''
    import fcntl
    import json
    import os
    import re
    import shutil
    import subprocess
    import sys
    import tempfile
    import time
    from pathlib import Path

    home = Path.home()
    cache = home / "Library/Caches"
    history = cache / "mac-health/busy.json"

    def run(*args):
        return subprocess.check_output(
            args, text=True, errors="replace", timeout=10, stderr=subprocess.DEVNULL,
        ).strip()

    def processes():
        # ucomm is the short kernel name. Never read argv or the environment.
        # Under extreme load ps can block in the kernel even after SIGKILL.
        # Keep the other measurements usable without waiting for that exit.
        ps = subprocess.Popen(
            ["/bin/ps", "-Aco", "pid=,ppid=,pcpu=,ucomm="],
            text=True, errors="replace", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        try:
            rows, _ = ps.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            ps.kill()
            raise
        if ps.returncode:
            raise subprocess.CalledProcessError(ps.returncode, ps.args)
        for row in rows.splitlines():
            fields = row.rstrip().split(None, 3)
            if len(fields) == 4:
                pid, parent, cpu, name = fields
                yield pid, parent, float(cpu), re.sub(r"[^\w .()-]", "_", name)

    def busy(rows, sample):
        now = int(time.time())
        try:
            previous = json.loads(history.read_text())
            age = now - previous["time"]
            counts = {k: int(v) for k, v in previous["counts"].items()} if 0 <= age <= 90 else {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            counts = {}
        current = {}
        for pid, _, cpu, name in rows:
            if cpu >= 25:
                key = f"{pid} {name}"
                current[key] = min(5, counts.get(key, 0) + int(sample))
        if sample:
            history.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", dir=history.parent, delete=False) as tmp:
                json.dump({"time": now, "counts": current}, tmp)
            os.replace(tmp.name, history)
        return current

    def slots(lane, capacity):
        used = 0
        for index in range(capacity):
            try:
                with (home / "Library/Application Support/build-slot" / f"{lane}-{index}").open("r") as lock:
                    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except FileNotFoundError:
                continue
            except BlockingIOError:
                used += 1
        return f"{used}/{capacity}"

    def workload(rows):
        print(f"Slots occupied  checks {slots('check', 2)}   Xcode {slots('xcode', 1)}")
        if not rows:
            return
        agents = {pid for pid, _, _, name in rows
                  if name in ("claude", "codex") or name.startswith(".claude-")}
        # Count direct launchers, not both uv/npm and their interpreter children.
        helpers = sum(parent in agents and name.startswith(
            ("uv", ".uv-", "node", "python", "mcp", "npx", "npm")) for _, parent, _, name in rows)
        workers = sum(name == "workerd" for _, _, _, name in rows)
        print(f"Agent processes {len(agents)}   probable local MCP launchers {helpers}   workerd {workers}")

    def swaps():
        stats = run("/usr/bin/vm_stat")
        page = int(re.search(r"page size of (\d+)", stats)[1])
        return [int(re.search(label + r":\s+(\d+)", stats)[1]) * page / 2**20
                for label in ("Swapins", "Swapouts")]

    def resources():
        before = swaps()
        start = time.monotonic()
        # Discard the first (since boot) interval. CPU idle precedes load averages.
        idle = float(run("/usr/sbin/iostat", "-n", "1", "-c", "2", "-w", "1").split()[-4])
        incoming, outgoing = swaps()
        elapsed = time.monotonic() - start
        pressure = run("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level")
        level = {"1": "normal", "2": "warning", "4": "critical"}.get(pressure, pressure)
        swap = run("/usr/sbin/sysctl", "-n", "vm.swapusage")
        used = re.search(r"used =\s*([\d.]+\w+)", swap)[1]
        print(f"CPU busy {100-idle:.0f}%   memory pressure {level}   swap used {used}")
        print(f"Swap MiB/s      in {(incoming-before[0])/elapsed:.1f}   out {(outgoing-before[1])/elapsed:.1f}")

    def storage():
        print(f"Disk free       {shutil.disk_usage(home).free / 2**30:.1f} GiB")
        devices = json.loads(run("${simCleanup}/bin/sim-cleanup", "--json"))
        count = len(devices["devices"])
        size = devices["eligibleBytes"] / 2**30
        print(f"Simulators      {devices['bootedCount']}/{devices['totalCount']} booted   "
              f"{count} eligible for cleanup (~{size:.1f} GiB)")
        derived = home / "Library/Developer/Xcode/DerivedData"
        if derived.is_dir():
            kib = int(run("/usr/bin/du", "-sk", derived).split()[0])
            print(f"DerivedData     {kib / 2**20:.1f} GiB (may include active builds)")

    def main():
        sample = "--sample" in sys.argv
        try:
            rows = sorted(processes(), key=lambda row: row[2], reverse=True)
        except (OSError, subprocess.SubprocessError, ValueError):
            rows = []
        counts = busy(rows, sample) if rows else {}
        if sample:
            return
        for section in (resources, storage):
            try:
                section()
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError):
                print(f"{section.__name__.capitalize()} data incomplete")
        workload(rows)
        if not rows:
            print("Process sample unavailable")
            return
        print("\nTop CPU processes (100% = one core, names shortened by macOS)")
        for pid, _, cpu, name in rows[:6]:
            print(f"{pid:>6}  {cpu:6.1f}%  {name}")
        print("\nAt least 25% CPU in three or more consecutive minute samples")
        sustained = [key for key, n in counts.items() if n >= 3]
        print("\n".join(sustained) or "None recorded")

    if __name__ == "__main__":
        main()
  '';
in
pog.pog {
  name = "mac-health";
  version = "1.0.0";
  description = "Report Mac resource pressure, agent activity and build capacity";
  flags = [
    {
      name = "sample";
      bool = true;
      description = "Record a quiet CPU sample for the local minute monitor";
    }
  ];
  script = helpers: ''
    if ${helpers.flag "sample"}; then
      exec ${pkgs.python3}/bin/python3 -I ${report} --sample
    fi
    exec ${pkgs.python3}/bin/python3 -I ${report}
  '';
}
