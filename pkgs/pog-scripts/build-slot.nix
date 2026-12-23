{ pkgs, pog }:
pog.pog {
  name = "build-slot";
  version = "2.0.0";
  description = "Limit concurrent local verification and Xcode jobs across worktrees";
  parsing = "disabled";
  script = _: ''
    # Pog prepends an empty path segment when there are no runtime inputs.
    export PATH="''${PATH#:}"
    exec ${pkgs.python3}/bin/python3 -I ${./build_queue.py} "$@"
  '';
}
