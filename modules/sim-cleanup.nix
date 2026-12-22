{ config, lib, ... }:
{
  perSystem =
    { pkgs, pkgsWithPog, ... }:
    {
      packages = lib.optionalAttrs pkgs.stdenv.hostPlatform.isDarwin {
        sim-cleanup = pkgsWithPog.callPackage ../pkgs/pog-scripts/sim-cleanup.nix { };
      };
    };

  flake.modules.homeManager.darwin =
    { pkgs, ... }:
    let
      cleanup = config.flake.packages.${pkgs.stdenv.hostPlatform.system}.sim-cleanup;
    in
    lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
      home.packages = [ cleanup ];
      launchd.agents.sim-cleanup = {
        enable = true;
        config = {
          LowPriorityIO = true;
          ProcessType = "Background";
          ProgramArguments = [
            "${cleanup}/bin/sim-cleanup"
            "--apply"
          ];
          StartCalendarInterval = [
            {
              Hour = 11;
              Minute = 30;
            }
          ];
        };
      };
    };
}
