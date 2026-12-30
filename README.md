# Nix Configuration

[![CI](https://github.com/lewisflude/nix/workflows/CI/badge.svg)](https://github.com/lewisflude/nix/actions/workflows/ci.yml)
[![Nix Flake](https://img.shields.io/badge/nix-flake-blue.svg)](https://nixos.org/manual/nix/stable/command-ref/new-cli/nix3-flake.html)
[![NixOS 25.05](https://img.shields.io/badge/NixOS-25.05-blue.svg)](https://nixos.org)
[![nix-darwin](https://img.shields.io/badge/nix--darwin-supported-blue.svg)](https://github.com/LnL7/nix-darwin)

A cross-platform Nix configuration for NixOS (Linux) and nix-darwin (macOS),
using the **dendritic pattern** with flake-parts.

## Architecture

This configuration uses the
[dendritic pattern](https://github.com/snowfallorg/dendritic) - every `.nix`
file (except `flake.nix`) is a flake-parts module.

### Structure

```
.
├── flake.nix                 # Flake entry point (only non-module)
├── modules/                  # All flake-parts modules
│   ├── infrastructure/       # System builders (NixOS, Darwin, Home Manager)
│   ├── hosts/                # Host definitions (compose features)
│   │   ├── jupiter/          # Linux workstation
│   │   └── mercury/          # macOS laptop
│   ├── per-system/           # perSystem outputs (treefmt, checks, apps, shells)
│   ├── shell/                # Shell configuration (zsh, prompt, integrations)
│   ├── options/              # Option declarations
│   ├── constants.nix         # Shared constants (config.constants)
│   ├── meta.nix              # Shared metadata (config.username, etc.)
│   └── *.nix                 # Feature modules (one file per feature)
├── secrets/                  # SOPS-encrypted secrets
├── templates/                # Module scaffolding templates
├── scripts/                  # Pre-existing one-off diagnostic scripts
└── pkgs/                     # Custom packages and POG scripts
```

### How It Works

1. **Feature modules** define `flake.modules.nixos.*` and
   `flake.modules.homeManager.*`
2. **Host definitions** compose features by importing from
   `config.flake.modules`
3. **Infrastructure modules** transform host definitions into system outputs
4. **Values flow through `config.*`**, not `specialArgs` or direct imports

Example module:

```nix
# modules/shell.nix
{ config, lib, ... }:
{
  flake.modules.homeManager.shell = nixosArgs: {
    programs.fish.enable = true;
    home.sessionVariables.EDITOR = "hx";
  };
}
```

Example host definition:

```nix
# modules/hosts/jupiter/definition.nix
{ config, ... }:
let
  inherit (config.flake.modules) nixos homeManager;
in
{
  configurations.nixos.jupiter.module = {
    imports = [
      nixos.base
      nixos.audio
      nixos.gaming
    ];
  };

  configurations.homeManager."lewis@jupiter".module = {
    imports = [
      homeManager.shell
      homeManager.git
    ];
  };
}
```

## Quick Start

### Prerequisites

- **macOS** (10.14+) or **Linux**
- Internet connection

### 1. Install Nix

```bash
curl --proto '=https' --tlsv1.2 -sSf -L https://install.determinate.systems/nix | sh -s -- install
```

### 2. Clone

```bash
git clone https://github.com/lewisflude/nix.git ~/.config/nix
cd ~/.config/nix
```

### 3. Build

```bash
# NixOS
sudo nixos-rebuild switch --flake ~/.config/nix#jupiter

# nix-darwin (macOS)
darwin-rebuild switch --flake ~/.config/nix#mercury
```

### 4. Development Environment (Optional)

```bash
nix develop  # Sets up pre-commit hooks and formatters
```

## Documentation

| Document                                       | Description                                                   |
| ---------------------------------------------- | ------------------------------------------------------------- |
| [`DENDRITIC_PATTERN.md`](DENDRITIC_PATTERN.md) | Module architecture: invariants, anti-patterns, checklist     |
| [`NIX_PRACTICES.md`](NIX_PRACTICES.md)         | Nix/NixOS/Home Manager best practices and anti-patterns       |
| [`AGENTS.md`](AGENTS.md)                       | Instructions for AI coding agents (Claude, Codex, Copilot, …) |
| [`CLAUDE.md`](CLAUDE.md)                       | Claude Code entry point (points at `AGENTS.md`)               |

## Available Tools

### POG Scripts

Interactive CLI tools:

```bash
nix run .#new-module         # Create new modules interactively
nix run .#update-all         # Update flake inputs and ZSH plugins
nix run .#visualize-modules  # Generate module dependency graphs
nix run .#setup-cachix       # Configure Cachix binary cache
```

### Concurrent jobs on Mercury

Zsh queues full checks, builds and browser runs together across worktrees. Unit
and worker tests share a second slot. Xcode has one slot. Archives run alone. A
high five-minute load or memory pressure serialises new jobs. Below 20 GiB free
the queue warns. Below 10 GiB only the test slot starts. Interactive commands
and Xcode runs with `-only-testing:` get a 30 second head start. Use
`build-slot` explicitly in scripts, other shells or agent hooks that bypass the
zsh functions. For example, run these after activation.

```bash
build-slot check node scripts/checks.mjs
build-slot xcode xcrun xcodebuild test -scheme Gigs
build-slot status
build-slot history
```

The queue keeps job type, PID, directory, timings and exit status for 30 days
under `~/Library/Application Support/build-slot`. History starts fresh on
upgrade. Earlier shells still use the old database under
`~/Library/Caches/build-slot`. Both versions take the old slot locks. Restart
terminals and agents after activation so all jobs appear in the same queue. It
never logs command arguments. Run `python3 -B pkgs/pog-scripts/test_queue.py` to
test scheduling.

On macOS, Codex keeps Google Sheets, Obsidian, Playwright, SQLite and stock
images configured but disabled by default. Enable only the servers needed for a
session, repeating `-c` for each one.

```bash
codex -c mcp_servers.playwright.enabled=true -c mcp_servers.obsidian.enabled=true
```

The other server names are `google-sheets`, `sqlite` and `stock-images`. Claude
Code stores its own project-specific choices in the `/mcp` menu.

### Separate agent workspaces

[Worktrunk](https://worktrunk.dev) makes and removes worktrees. After
`git fetch`, run this from the repo to start an agent in a new one.

```bash
wt switch --create my-task --base origin/main -x claude
```

Use `-x codex` for Codex, or leave `-x` out to stay in the shell. Without
`--base` the branch starts from the local `main`, which may be behind. The
worktree goes under `~/Developer/agent-work` and gets its locked pnpm
dependencies from the store. No secrets, databases or build folders are copied.

`agent-work` covers what Worktrunk does not. Run `agent-work status` for
unfinished worktrees and files edited in more than one. Leave a local note with
`agent-work handoff "Waiting for browser checks"`. Notes are plain text in Git
metadata. Keep secrets out of them. `agent-work task` reserves a local task
number for the branch. Fetch and recheck the shared task list before merging
work from different Macs.

Once the work is merged, run `agent-work finish` inside the worktree. Then fetch
and run `wt remove my-task` from the main checkout. It keeps the branch.

For a batch, use `agent-work cleanup` from the main checkout after fetching. It
previews finished worktrees under `~/Developer/agent-work/<repo>` and reports
why it keeps others. Run `agent-work cleanup --apply` to remove the eligible
ones through Worktrunk. It keeps the branches.

Before each removal Worktrunk runs `agent-work check`, which keeps a worktree
that is not marked finished, changed since, is not in `origin/main`, is in use,
or holds ignored files a build would not remake, such as `.dev.vars` or a local
database. The check runs even with `--force`. Never pass `--no-hooks`, which
skips it. Avoid `wt step prune`, which also deletes every merged local branch,
including ones without a worktree.

### Monitoring Mercury

Run `agent-monitor` for active jobs, wait times, free space and 30-day averages.
Use `--json` for scripts. Helper CPU and resident memory are estimates for
direct child processes, grouped by short executable name. The optional
`agent-monitor --mcp` stdio server exposes one read-only `report` tool. It
returns no command lines, directories or process IDs. It runs only when a client
starts it.

Run `mac-health` for live CPU, swap, memory pressure, disk space, build slots
and simulator usage. The MCP process count is an estimate. A background agent
samples CPU once a minute and stores only the current busy process IDs, short
names, counts and sample time in `~/Library/Caches/mac-health`. The report flags
processes at or above 25% of a core for three consecutive samples.

Run `sim-cleanup` to preview cleanup. At 11:30 each day a launch agent runs
`sim-cleanup --apply`. It deletes only shut-down Gigs test simulators with a
checkout hash, no matching registered worktree and more than seven days of
inactivity. It skips deletion during Xcode builds. Personal devices and the
permanent Gigs Tests simulator stay in place.

On macOS, preview Mole with `mo clean --dry-run` or `mo purge --dry-run`.
Home Manager owns the purge roots and whitelist in `modules/mole.nix`.

### Utility Scripts

Located in `scripts/`:

- `diagnose-qbittorrent-seeding.sh` - qBittorrent diagnostics
- `test-ssh-performance.sh` - SSH performance benchmarking
- `monitor-hdd-storage.sh` - Storage monitoring

## Common Tasks

| Task                  | Command                  |
| --------------------- | ------------------------ |
| Enter dev environment | `nix develop`            |
| Format code           | `nix fmt`                |
| Check configuration   | `nix flake check`        |
| Update dependencies   | `nix run .#update-all`   |
| Create module         | `nix run .#new-module`   |
| Garbage collect       | `nix-collect-garbage -d` |

## Binary Cache

Speed up builds with Cachix:

```bash
cachix use lewisflude-nix
```

## Key Concepts

### Two Scopes of `config`

```nix
{ config, ... }:                          # Outer: top-level flake-parts config
{
  flake.modules.nixos.myFeature = nixosArgs: {
    # nixosArgs.config is platform-level (NixOS/Darwin)
    users.users.${config.username}.shell = nixosArgs.config.programs.fish.package;
  };
}
```

### Constants Access

```nix
{ config, ... }:
{
  flake.modules.nixos.myService = { ... }: {
    services.app.port = config.constants.ports.services.app;
  };
}
```

### Anti-Patterns to Avoid

- `with pkgs;` - Use explicit package references
- `specialArgs` / `extraSpecialArgs` - Use `config.*` instead
- Direct imports (`import ../lib/foo.nix`) - Use `config.*` options
- Shadowing outer `config` in inner modules

## Resources

- [NixOS Manual](https://nixos.org/manual/nixos/stable/)
- [nix-darwin Manual](https://daiderd.com/nix-darwin/manual/)
- [Home Manager Manual](https://nix-community.github.io/home-manager/)
- [flake-parts Documentation](https://flake.parts/)
- [Dendritic Pattern](https://github.com/snowfallorg/dendritic)

## License

Personal configuration shared as reference material. Fork and adapt for your own
use.
