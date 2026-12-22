# OpenAI Codex CLI configuration
{ config, ... }:
let
  inherit (config) trustedDirs aiCli;
in
{
  flake.modules.homeManager.codex =
    {
      lib,
      pkgs,
      config,
      osConfig ? { },
      ...
    }:
    let
      inherit (config.home) homeDirectory;
      servers = aiCli.mcpServers pkgs osConfig;
      optionalServers = lib.filter (name: builtins.hasAttr name servers) [
        "google-sheets"
        "obsidian"
        "playwright"
        "sqlite"
        "stock-images"
      ];

      resolvedTrustedDirs = map (d: lib.replaceStrings [ "$HOME" ] [ homeDirectory ] d) trustedDirs;
    in
    {
      programs.codex = {
        enable = true;
        package = pkgs.codex;

        # Codex rewrites config.toml at runtime (model selection, tool
        # approvals, hook trust), so merge into a writable file instead of
        # installing a store symlink. The merge never deletes: a key removed
        # here must also be removed from ~/.codex/config.toml by hand.
        mutableSettings = true;

        settings = {
          model = "gpt-5.5";
          model_reasoning_effort = "medium";
          approval_policy = "on-request";
          sandbox_mode = "workspace-write";
          web_search = "live";

          projects = lib.genAttrs resolvedTrustedDirs (_: {
            trust_level = "trusted";
          });

          features.hooks = true;

          # Keep commands configured for per-session -c overrides.
          mcp_servers = lib.recursiveUpdate servers (
            {
              context7.supports_parallel_tool_calls = true;
            }
            // lib.optionalAttrs pkgs.stdenv.hostPlatform.isDarwin (
              lib.genAttrs optionalServers (_: {
                enabled = false;
              })
            )
          );
        };

        # Codex only loads a skill when the skill *directory* is the symlink.
        # A symlinked SKILL.md inside a real directory — what `home.file` produces
        # — is silently ignored (openai/codex#10470). This option generates the
        # supported shape.
        skills.organize-samples = ''
          ---
          name: organize-samples
          description: Use when the user asks to organize, organise, tidy, sort, classify, or move samples in ~/Music/samples, especially after music-production torrents land. Surveys the sample library, proposes a taxonomy, and moves items only after confirmation.
          metadata:
            short-description: Organize ~/Music/samples safely
          ---

        ''
        + builtins.readFile ../pkgs/prompts/organize-samples.md;
      };

      home.sessionVariables = {
        CODEX_DISABLE_AUTOUPDATER = "1";
      };

      programs.zsh.initContent = lib.mkIf config.programs.zsh.enable (
        lib.mkAfter (
          aiCli.mkTrustedWrapper {
            cmd = "codex";
            # A flag, not programs.codex.profiles: Codex persists state such as
            # hook trust to the active profile's file, which Home Manager
            # installs as a read-only store symlink.
            trustedFlag = "--ask-for-approval never";
            inherit trustedDirs;
          }
          + ''
            if command -v codex >/dev/null 2>&1; then
              source <(command codex completion zsh)
            fi
          ''
        )
      );
    };
}
