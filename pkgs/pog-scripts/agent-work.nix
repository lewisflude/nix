{ pkgs, pog }:
pog.pog {
  name = "agent-work";
  version = "1.0.0";
  description = "Prepare and inspect separate local Git workspaces for agents";
  parsing = "disabled";
  script = _: ''
    export PATH="''${PATH#:}"
    exec ${pkgs.python3}/bin/python3 -I ${./agent_work.py} "$@"
  '';
}
