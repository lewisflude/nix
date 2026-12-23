# Worktrunk makes and removes the worktrees agents work in.
# Dendritic pattern: feature module for the Darwin Home Manager scope
{ config, ... }:
{
  flake.modules.homeManager.darwin =
    { lib, pkgs, ... }:
    let
      agentWork = config.flake.packages.${pkgs.stdenv.hostPlatform.system}.agent-work;
    in
    lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
      programs.worktrunk = {
        enable = true;
        settings = {
          worktree-path = "~/Developer/agent-work/{{ repo }}/{{ branch | sanitize }}";
          skip-shell-integration-prompt = true;
          # `wt remove` keeps branches. `wt step prune` ignores this in 0.84.0.
          remove.delete-branch = false;
          pre-start.pnpm = "if [ -f pnpm-lock.yaml ]; then pnpm install --frozen-lockfile --prefer-offline; fi";
          # Worktrunk alone deletes ignored files such as .dev.vars, and
          # worktrees that are in use. A failure here stops the removal.
          pre-remove.agent-work = "${agentWork}/bin/agent-work check";
        };
      };
    };
}
