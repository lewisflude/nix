{ pkgs, pog }:
let
  python = pkgs.python3.withPackages (ps: [ ps.mcp ]);
in
pog.pog {
  name = "agent-monitor";
  version = "1.0.0";
  description = "Report build capacity and job timings in the terminal or over stdio";
  parsing = "disabled";
  script = _: ''
    exec ${python}/bin/python3 -I ${./agent_monitor.py} "$@"
  '';
}
