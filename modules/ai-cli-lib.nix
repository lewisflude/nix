# Shared helpers for AI CLI modules (claude-code, codex, antigravity-cli).
# Exposed as top-level `config.aiCli`. Consumers should merge their own
# additions onto the values returned here rather than redefining them.
{ lib, ... }:
let
  secretAvailable =
    osConfig: name: osConfig ? sops && osConfig.sops ? secrets && osConfig.sops.secrets ? ${name};

  secretPath =
    osConfig: name: if secretAvailable osConfig name then osConfig.sops.secrets.${name}.path else "";

  # Several MCP servers depend on urllib3 directly (kagimcp pulls fastmcp,
  # pydantic, python-dateutil, typing-extensions, urllib3 — no requests, no
  # httpx, no certifi). urllib3 verifies against ssl.create_default_context(),
  # i.e. the *system* trust store, and uv's standalone CPython resolves that to
  # /etc/ssl/cert.pem — which does not exist on NixOS. Every request then dies
  # with CERTIFICATE_VERIFY_FAILED. Servers built on requests/httpx happen to
  # work anyway because those vendor certifi, which is why this only bites some
  # of them. Exporting SSL_CERT_FILE in the wrapper fixes it regardless of how
  # the calling CLI was launched, which home.sessionVariables alone does not
  # guarantee for a desktop-session process.
  caBundle = pkgs: "${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt";

  # Prelude for every uvx-based MCP wrapper.
  uvxEnv = pkgs: "export SSL_CERT_FILE=${caBundle pkgs}";

  mcpServers =
    pkgs: osConfig:
    {
      context7 = {
        url = "https://mcp.context7.com/mcp";
      };
      git = {
        command = "${pkgs.writeShellScript "mcp-git" ''
          ${uvxEnv pkgs}
          exec ${pkgs.uv}/bin/uvx --from mcp-server-git mcp-server-git "$@"
        ''}";
      };
      sqlite = {
        command = "${pkgs.writeShellScript "mcp-sqlite" ''
          ${uvxEnv pkgs}
          # mcp 2.x dropped Server.list_resources, which this server still uses.
          exec ${pkgs.uv}/bin/uvx --with 'mcp<2' mcp-server-sqlite --db-path "$HOME/.local/share/mcp/data.db" "$@"
        ''}";
      };
      playwright = {
        command = "${pkgs.writeShellScript "mcp-playwright" ''
          export PATH="${pkgs.nodejs}/bin:$PATH"
          exec ${pkgs.nodejs}/bin/npx -y @playwright/mcp@0.0.68 "$@"
        ''}";
      };
      nixos = {
        command = "${pkgs.writeShellScript "mcp-nixos" ''
          ${uvxEnv pkgs}
          exec ${pkgs.uv}/bin/uvx --from mcp-nixos mcp-nixos "$@"
        ''}";
      };
      figma = {
        url = "https://mcp.figma.com/mcp";
      };
    }
    //
      lib.optionalAttrs
        (
          pkgs.stdenv.hostPlatform.isLinux
          && lib.all (secretAvailable osConfig) [
            "HOME_ASSISTANT_BASE_URL"
            "HOME_ASSISTANT_TOKEN"
          ]
        )
        {
          hass = {
            command = "${pkgs.writeShellScript "mcp-hass" ''
              export HOMEASSISTANT_URL="$(cat ${lib.escapeShellArg (secretPath osConfig "HOME_ASSISTANT_BASE_URL")})"
              export HOMEASSISTANT_TOKEN="$(cat ${lib.escapeShellArg (secretPath osConfig "HOME_ASSISTANT_TOKEN")})"
              ${uvxEnv pkgs}
              exec ${pkgs.uv}/bin/uvx ha-mcp "$@"
            ''}";
          };
        }
    //
      lib.optionalAttrs
        (lib.any (secretAvailable osConfig) [
          "UNSPLASH_API_KEY"
          "PEXELS_API_KEY"
          "PIXABAY_API_KEY"
        ])
        {
          # Stock images (Zulelee/stock-images-mcp): not on PyPI, so uvx installs
          # straight from the git tag. Pinned to a rev so a push upstream can't
          # silently change what runs. Each of the three providers is independent:
          # the server skips any platform whose key is unset, so this is enabled as
          # soon as *one* key exists in sops.
          stock-images = {
            command = "${pkgs.writeShellScript "mcp-stock-images" (
              lib.concatStrings (
                map
                  (
                    var:
                    lib.optionalString (secretAvailable osConfig var) ''
                      export ${var}="$(cat ${lib.escapeShellArg (secretPath osConfig var)})"
                    ''
                  )
                  [
                    "UNSPLASH_API_KEY"
                    "PEXELS_API_KEY"
                    "PIXABAY_API_KEY"
                  ]
              )
              + ''
                ${uvxEnv pkgs}
                # Its mcp release imports a private helper removed in newer pydantic.
                exec ${pkgs.uv}/bin/uvx --with 'pydantic<2.12' \
                  --from "git+https://github.com/Zulelee/stock-images-mcp@35b43441d648ca7fc60e3196f25c1d3eef82ca86" \
                  stock-images-mcp "$@"
              ''
            )}";
          };
        }
    // lib.optionalAttrs (secretAvailable osConfig "OBSIDIAN_API_KEY") {
      # mcp-obsidian (MarkusPfundstein): talks to the Obsidian Local REST API
      # community plugin. Requires that plugin installed and enabled in
      # Obsidian, with its API key copied into the OBSIDIAN_API_KEY secret.
      obsidian = {
        command = "${pkgs.writeShellScript "mcp-obsidian" ''
          export OBSIDIAN_API_KEY="$(cat ${lib.escapeShellArg (secretPath osConfig "OBSIDIAN_API_KEY")})"
          ${uvxEnv pkgs}
          exec ${pkgs.uv}/bin/uvx mcp-obsidian "$@"
        ''}";
      };
    }
    // lib.optionalAttrs (secretAvailable osConfig "GITHUB_TOKEN") {
      github = {
        command = "${pkgs.writeShellScript "mcp-github" ''
          export PATH="${pkgs.nodejs}/bin:$PATH"
          GITHUB_TOKEN="$(cat ${lib.escapeShellArg (secretPath osConfig "GITHUB_TOKEN")})"
          exec ${pkgs.nodejs}/bin/npx -y mcp-remote https://api.githubcopilot.com/mcp/ \
            --header "Authorization: Bearer $GITHUB_TOKEN" "$@"
        ''}";
      };
    }
    // lib.optionalAttrs (secretAvailable osConfig "GOOGLE_SHEETS_SERVICE_ACCOUNT") {
      # Google Sheets (xing5/mcp-google-sheets): in-place cell and formula
      # editing, which the Claude.ai Google Drive connector cannot do — its
      # update_file only touches title/parent metadata.
      #
      # Auth is a Google Cloud service account. sops-nix decrypts the whole key
      # JSON to a file, so SERVICE_ACCOUNT_PATH points at the secret path
      # directly rather than cat-ing it into a variable like the token-shaped
      # secrets above. The service account only sees spreadsheets explicitly
      # shared with its client_email.
      #
      # Pinned rather than @latest (upstream's recommendation) so a PyPI release
      # cannot silently change what runs — same reasoning as stock-images.
      #
      # --with "mcp<2" because 0.6.3 declares only mcp>=1.8.0, so uv resolves
      # mcp 2.x, where mcp.server.fastmcp was renamed to mcp.server.mcpserver.
      # The server then dies at import with ModuleNotFoundError and Claude Code
      # reports it as CONNECTION_CLOSED. Drop this once upstream moves to 2.x.
      google-sheets = {
        command = "${pkgs.writeShellScript "mcp-google-sheets" ''
          export SERVICE_ACCOUNT_PATH=${lib.escapeShellArg (secretPath osConfig "GOOGLE_SHEETS_SERVICE_ACCOUNT")}
          ${uvxEnv pkgs}
          exec ${pkgs.uv}/bin/uvx --with 'mcp<2' mcp-google-sheets@0.6.3 "$@"
        ''}";
      };
    };

  mkTrustedWrapper =
    {
      cmd,
      trustedFlag,
      trustedDirs,
    }:
    let
      pattern = lib.concatMapStringsSep "|" (d: "${d}|${d}/*") trustedDirs;
    in
    ''
      if command -v ${cmd} >/dev/null 2>&1; then
        ${cmd}() {
          case "$PWD" in
            ${pattern})
              command ${cmd} ${trustedFlag} "$@"
              ;;
            *)
              command ${cmd} "$@"
              ;;
          esac
        }
      fi
    '';

  # Merge declared settings into a config file the *application* owns.
  #
  # Why not `home.file` or `programs.<x>.settings`? Those install a read-only
  # /nix/store symlink. Codex rewrites ~/.codex/config.toml at runtime (model
  # selection, [tui.*] state, per-tool approval decisions, plugin enablement);
  # Claude Code rewrites ~/.claude/settings.json; Claude Desktop rewrites
  # claude_desktop_config.json. Against a symlink those writes fail, or replace
  # the symlink with a real file — after which the next switch aborts with
  # "Existing file ... is in the way".
  #
  # This is NOT a bespoke workaround. Home Manager ships the same technique as
  # `impureConfigMerger` in programs.zed-editor (where mutableUserSettings
  # defaults to *true*), programs.t3code and programs.prismlauncher, and
  # programs.obsidian runs an equivalent `jq -s '(.[0] // {}) * (.[1] // {})'`
  # merge unconditionally. A native `home.file.<name>.mutable` option is still
  # only a proposal (nix-community/home-manager#3090, open since 2022, and
  # #9759). An upstream PR doing exactly this for gemini-cli (#8707) was closed
  # unmerged because maintainers are split on it, not because it is wrong.
  #
  # Known and accepted limitation: `*` merge NEVER DELETES. Removing a key here
  # leaves it in the on-disk file forever — delete it by hand, or add it to the
  # relevant `del(...)` filter in modules/codex.nix's codexConfigCleanup.
  #
  # Do not "fix" this by switching to programs.<x>.settings. Files the app does
  # NOT write — Codex skills — SHOULD use the upstream options; only app-written
  # files belong here. Codex's <name>.config.toml profiles ARE app-written: it
  # persists hook trust to the active profile.
  mkJsonMergeActivation =
    pkgs:
    {
      format,
      path,
      desired,
    }:
    let
      desiredJson = builtins.toJSON desired;
      needsRemarshal = format == "toml";
    in
    ''
      CONFIG_FILE=${lib.escapeShellArg path}
      CONFIG_DIR=$(${pkgs.coreutils}/bin/dirname "$CONFIG_FILE")
      run ${pkgs.coreutils}/bin/mkdir -p "$CONFIG_DIR"

      EXISTING_JSON=$(${pkgs.coreutils}/bin/mktemp)
      DESIRED_JSON=$(${pkgs.coreutils}/bin/mktemp)
      MERGED_JSON=$(${pkgs.coreutils}/bin/mktemp)
      ${lib.optionalString needsRemarshal "MERGED_OUT=$(${pkgs.coreutils}/bin/mktemp)"}

      if [ -s "$CONFIG_FILE" ]; then
        ${
          if needsRemarshal then
            ''
              if ! ${pkgs.yj}/bin/yj -tj < "$CONFIG_FILE" > "$EXISTING_JSON"; then
                echo "warning: failed to parse $CONFIG_FILE; preserving it and applying defaults to a fresh config" >&2
                ${pkgs.coreutils}/bin/cp "$CONFIG_FILE" "$CONFIG_FILE.hm-backup"
                ${pkgs.coreutils}/bin/printf '{}' > "$EXISTING_JSON"
              fi
            ''
          else
            ''
              if ! ${pkgs.jq}/bin/jq '.' "$CONFIG_FILE" > "$EXISTING_JSON" 2>/dev/null; then
                echo "warning: failed to parse $CONFIG_FILE; preserving it and applying defaults to a fresh config" >&2
                ${pkgs.coreutils}/bin/cp "$CONFIG_FILE" "$CONFIG_FILE.hm-backup"
                ${pkgs.coreutils}/bin/printf '{}' > "$EXISTING_JSON"
              fi
            ''
        }
      else
        ${pkgs.coreutils}/bin/printf '{}' > "$EXISTING_JSON"
      fi

      ${pkgs.coreutils}/bin/cat > "$DESIRED_JSON" <<'JSON'
      ${desiredJson}
      JSON

      ${pkgs.jq}/bin/jq -s '.[0] * .[1]' "$EXISTING_JSON" "$DESIRED_JSON" > "$MERGED_JSON"
      ${
        if needsRemarshal then
          ''
            ${pkgs.yj}/bin/yj -jt < "$MERGED_JSON" > "$MERGED_OUT"
            run ${pkgs.coreutils}/bin/mv "$MERGED_OUT" "$CONFIG_FILE"
          ''
        else
          ''
            run ${pkgs.coreutils}/bin/mv "$MERGED_JSON" "$CONFIG_FILE"
          ''
      }
      run ${pkgs.coreutils}/bin/rm -f "$EXISTING_JSON" "$DESIRED_JSON" ${
        lib.optionalString (!needsRemarshal) "\"$MERGED_JSON\""
      }
    '';
in
{
  options.aiCli = lib.mkOption {
    type = lib.types.raw;
    readOnly = true;
    # Repo plumbing; see NIX_PRACTICES.md section 3.5.
    internal = true;
    visible = false;
    description = "Shared helpers for AI CLI modules (secrets, MCP servers, trusted-dir wrappers, activation snippets).";
    default = {
      inherit
        secretAvailable
        secretPath
        caBundle
        uvxEnv
        mcpServers
        mkTrustedWrapper
        mkJsonMergeActivation
        ;
    };
  };
}
