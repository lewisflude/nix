# Per-system CLI apps
# Dendritic pattern: Provides CLI apps for each system
{
  inputs,
  lib,
  ...
}:
{
  perSystem =
    {
      config,
      pkgs,
      pkgsWithPog,
      ...
    }:
    let
      # Helper to create POG app definitions. `pog.pog` propagates its own
      # `description` to `meta.description`, so the script file is the single
      # source of truth — adding one here needs no description to be restated.
      mkPogApp =
        script-name:
        let
          pogScript = pkgsWithPog.callPackage ../../pkgs/pog-scripts/${script-name}.nix { };
        in
        {
          type = "app";
          program = "${pogScript}/bin/${script-name}";
          meta.description = pogScript.meta.description or "POG script: ${script-name}";
        };
      # Import devour-flake (lazy evaluation - only when the app is used)
      devour-flake = import inputs.devour-flake {
        inherit pkgs;
        inherit (pkgs) nix findutils writeShellApplication;
      };
    in
    {
      packages = lib.optionalAttrs pkgs.stdenv.hostPlatform.isDarwin {
        agent-monitor = pkgsWithPog.callPackage ../../pkgs/pog-scripts/agent-monitor.nix { };
        agent-work = pkgsWithPog.callPackage ../../pkgs/pog-scripts/agent-work.nix { };
        build-slot = pkgsWithPog.callPackage ../../pkgs/pog-scripts/build-slot.nix { };
        mac-health = pkgsWithPog.callPackage ../../pkgs/pog-scripts/mac-health.nix {
          simCleanup = config.packages.sim-cleanup;
        };
      };

      # CLI applications for this system
      apps = {
        new-module = mkPogApp "new-module";
        setup-cachix = mkPogApp "setup-cachix";
        update-all = mkPogApp "update-all";
        visualize-modules = mkPogApp "visualize-modules";
        # devour-flake: Build all flake outputs efficiently
        devour-flake = {
          type = "app";
          meta.description = "Build all flake outputs efficiently";
          program = "${devour-flake}/bin/devour-flake";
        };
      }
      // lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
        # Linux-only apps (require iproute2, util-linux, network namespaces)
        calculate-qbittorrent-config = mkPogApp "calculate-qbittorrent-config";
        system-health = mkPogApp "system-health";
      };
    };
}
