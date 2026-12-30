{ lib, ... }:
{
  flake.modules.homeManager.darwin =
    { pkgs, ... }:
    lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
      home.file.".config/mole/purge_paths".text = ''
        ~/Code
        ~/Developer
        ~/Library/CloudStorage
      '';

      # A custom whitelist replaces optional defaults. Keep the packaged list
      # (including the Finder sentinel) and let Mole expand $HOME at runtime.
      home.file.".config/mole/whitelist".source = pkgs.runCommand "mole-whitelist" { } ''
        export HOME='$HOME'
        source ${pkgs.mole-cleaner}/libexec/mole/lib/core/base.sh
        test "''${#DEFAULT_WHITELIST_PATTERNS[@]}" -gt 0
        printf '%s\n' "''${DEFAULT_WHITELIST_PATTERNS[@]}" \
          '$HOME/.cache/nix/*' '$HOME/.cache/direnv/*' > "$out"
      '';
    };
}
