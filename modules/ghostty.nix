{
  config,
  lib,
  pkgs,
  palette,
  ...
}:
let
  mochaLightSlot = "Catppuccin Mocha (light slot)";
in
{
  programs.ghostty = {
    enable = true;

    # Ghostty's bundled Catppuccin Mocha, under another name (see `theme`).
    themes.${mochaLightSlot} = {
      palette = [
        "0=#45475a"
        "1=#f38ba8"
        "2=#a6e3a1"
        "3=#f9e2af"
        "4=#89b4fa"
        "5=#f5c2e7"
        "6=#94e2d5"
        "7=#bac2de"
        "8=#585b70"
        "9=#f7aec2"
        "10=#c2ecbf"
        "11=#fcd682"
        "12=#aeccfc"
        "13=#f398da"
        "14=#b1eae1"
        "15=#a6adc8"
      ];
      background = "#1e1e2e";
      foreground = "#cdd6f4";
      cursor-color = "#f5e0dc";
      cursor-text = "#1e1e2e";
      selection-background = "#f5e0dc";
      selection-foreground = "#1e1e2e";
    };

    # macOS uses the native app installed by Homebrew; Home Manager owns its config.
    package = if pkgs.stdenv.hostPlatform.isDarwin then null else pkgs.ghostty;

    enableBashIntegration = true;
    enableZshIntegration = true;

    settings = {
      # Mocha either way. Ghostty only answers programs' light/dark query
      # (CSI ? 996 n) correctly when the theme names two different themes;
      # otherwise it always says light (ghostty-org/ghostty discussion 15017).
      # tmux passes that answer on, and Copilot CLI over SSH to Windows, which
      # can't read the real background colour, then switches to light colours.
      # Takes effect only after quitting and relaunching Ghostty; a config
      # reload sends running programs a stale "light".
      theme = "light:${mochaLightSlot},dark:Catppuccin Mocha";

      # Ghostty sets TERM=xterm-ghostty, which most remote hosts lack, so tmux
      # and Neovim abort there with "missing or unsuitable terminal".
      # ssh-terminfo installs the entry on the remote on first connect (cached
      # per host); ssh-env degrades TERM when that is not possible. The other
      # values repeat Ghostty's defaults, which the key replaces wholesale.
      shell-integration-features = "cursor,no-sudo,title,path,ssh-env,ssh-terminfo";

      font-family = [
        palette.font.family
        "Symbols Nerd Font Mono"
      ];
      font-size = palette.font.size;

      cursor-style = "bar";
      cursor-style-blink = true;

      # macOS only applies opacity changes after a full Ghostty restart.
      background-opacity = 0.9;
      background-blur = true;
      # Also apply opacity to explicitly painted backgrounds (Neovim, tmux).
      background-opacity-cells = true;

      # Ghostty always confirms while tmux runs, but tmux keeps the sessions.
      confirm-close-surface = false;

      # Every window attaches to (or creates) the `main` tmux session. The
      # absolute path matters because GUI launches lack the Nix profile on PATH.
      command = "${lib.getExe config.programs.tmux.package} new-session -A -s main";

      mouse-hide-while-typing = true;

      # Ghostty measures scrollback in bytes, not lines.
      scrollback-limit = 10000000;
    }
    // lib.optionalAttrs pkgs.stdenv.hostPlatform.isDarwin {
      # Native macOS glass replaces the generic blur.
      background-blur = "macos-glass-regular";
      # Fully opaque on demand, e.g. while screen sharing.
      keybind = [ "cmd+shift+o=toggle_background_opacity" ];

      # A transparent titlebar with no buttons or title is invisible but still
      # draggable, unlike the "hidden" style.
      macos-titlebar-style = "transparent";
      macos-window-buttons = "hidden";
      macos-titlebar-proxy-icon = "hidden";
      # Ghostty trims unquoted whitespace, so the quotes must be literal.
      title = ''" "'';
      # Right Option still types characters such as é and —.
      macos-option-as-alt = "left";

      # The Mac's 2x 3840pt-wide main display wants a larger default than the
      # shared palette size.
      font-size = 17;

      window-padding-x = 10;
      # No top padding so text sits directly under the titlebar strip.
      window-padding-y = "0,8";
      window-padding-balance = true;
    };
  };
}
