{ pkgs, pog }:
pog.pog {
  name = "agent-work";
  version = "2.0.0";
  description = "Coordinate agents' Git worktrees and check one is safe to remove";
  parsing = "disabled";
  script = _: ''
    export PATH="''${PATH#:}"
    exec ${pkgs.python3}/bin/python3 -I ${./agent_work.py} "$@"
  '';
}
