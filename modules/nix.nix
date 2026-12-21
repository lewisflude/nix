# Nix daemon configuration — feature module.
#
# Both hosts run Determinate Nix (version locked via the `determinate`
# flake input) for lazy-trees and the parallel-eval substrate. All
# Nix-daemon config is co-located here per dendritic Invariant 3
# (cross-class co-location); shared values flow through `commonSettings`
# so Jupiter and Mercury never drift.
#
# Surface areas differ by class:
#   - NixOS: standard `nix.settings`. The Determinate NixOS module
#     redirects /etc/nix/nix.conf -> /etc/nix/nix.custom.conf
#     transparently, so the upstream interface keeps working.
#   - Darwin: `determinateNix.customSettings`. Determinate Nixd owns
#     nix.conf, and the Determinate nix-darwin module handles that
#     integration while keeping nix-darwin's Nix-dependent modules usable.
{ config, ... }:
let
  inherit (config) constants username;

  commonSettings = {
    trusted-users = [
      "root"
      username
    ];
    cores = 0;
    max-substitution-jobs = 28;
    http-connections = 64;
    connect-timeout = 5;
    stalled-download-timeout = 300;
    always-allow-substitutes = true;
    builders-use-substitutes = true;
    keep-outputs = true;
    keep-derivations = true;
    warn-dirty = false;
    lazy-trees = true;
    # Parallel evaluation: `eval-cores = 0` parallelises nix search /
    # flake check / flake show / eval --json across all CPU cores.
    eval-cores = 0;
    extra-substituters = constants.binaryCaches.substituters;
    extra-trusted-public-keys = constants.binaryCaches.trustedPublicKeys;
  };
in
{
  # Jupiter — NixOS, 24-core 13900K
  flake.modules.nixos.nix = _: {
    nix.settings = commonSettings // {
      max-jobs = 8;
      sandbox = true;
    };
  };

  # Mercury — Darwin laptop
  flake.modules.darwin.nix =
    { lib, ... }:
    {
      determinateNix = {
        enable = true;
        customSettings = commonSettings // {
          # M4 Pro: 10 performance + 4 efficiency cores. 6/3 lets a single
          # heavy build (e.g. cachix's GHC compile) use several performance
          # cores while leaving headroom for interactive use during a rebuild.
          cores = 6;
          eval-cores = 4;
          max-jobs = 3;
          # github-runner on Darwin ships a sandbox profile, which Nix only
          # permits when sandboxing is relaxed.
          sandbox = "relaxed";
          # Laptop: small shared APFS disk and often a weak connection.
          # Don't pin every rooted derivation's build inputs (direnv shells
          # otherwise drag whole toolchains past GC), and let Nix GC on its
          # own mid-build when free space drops below 5 GiB.
          keep-outputs = false;
          keep-derivations = false;
          min-free = 5 * 1024 * 1024 * 1024;
          max-free = 20 * 1024 * 1024 * 1024;
          max-substitution-jobs = 8;
          http-connections = 16;
          connect-timeout = 15;
          download-attempts = 10;
        };
      };

      # Prevent Spotlight from indexing the Nix store.
      system.activationScripts.postActivation.text = lib.mkAfter ''
        if [ -d "/nix/store" ]; then
          /usr/bin/mdutil -i off /nix/store >/dev/null 2>&1 || true
        fi
      '';
    };
}
