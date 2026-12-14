# dotfiles

Managed with [GNU Stow](https://www.gnu.org/software/stow/). Each top-level
directory is a "package" whose contents mirror `$HOME`.

## Usage

`.stowrc` sets the target to `~`, so run stow from this directory:

```sh
cd ~/Work/dotfiles
stow bash        # symlink a package into $HOME
stow -D bash     # remove the symlinks
stow -R bash     # restow (after adding/removing files)
```

Or stow everything at once (skips `plymouth`, stows `keyd` into `/etc/keyd` and `firefox` into `/etc/firefox/policies` with sudo, creates the directories that must stay
real, and reports conflicts without stopping):

```sh
./install.sh             # restow every package
./install.sh bash nvim   # just these
./install.sh -n          # dry run
```

## Packages

- `bash` — `.bashrc` (layered on top of Omarchy's defaults) and `.bash_aliases`
- `bin` — personal scripts in `~/.local/bin` (e.g. `reload-shells`, `ports` — explains what is listening on each port, `mem` — which apps are using memory, `battery` — battery saver: `,battery` / `,battery off` / `,battery status`, `apps` — `,,` fzf launcher for the `~/Work/apps` TUIs (`jdf-<app>-cli`), `keyring-unlock` — unlocks the GNOME keyring from the terminal (no GUI prompt); `bash/.bashrc` runs it in the first terminal after an autologin boot while the keyring is locked, `mkpr` — `,pr` opens a pull request for the current branch with a Claude-written title and description, `plymouth-ghost` — installs the `plymouth` boot splash, see below, `prism-install` — installs Prism Launcher (Minecraft) from the Arch repos; run by hand, `procon` — connects the Switch 2 Pro Controller over Bluetooth through [ns2pro-bridge](https://github.com/Cookiekira/ns2pro-bridge), which shows it to Steam/SDL as a wired controller; Linux can't pair Switch 2 controllers itself yet. The first run downloads the bridge to `~/.local/bin/ns2pro-bridge` (not in the repo; checksum-verified, `procon install` updates it). It runs as root and in the foreground. First time: unplug the cable, run `procon`, press the sync button on the top edge; after that `procon` and press Home. `procon forget` pairs a different controller)
- `jdf` — `~/.config/jdf/usage.toml`, settings for the key-usage logging in `~/Work/apps`
  (on/off, Amplitude region, user id, upload interval). The Amplitude API key is a secret and
  stays out of this public repo: it goes in `~/.config/jdf/amplitude.key`, a real file beside the
  link (`install.sh` keeps `~/.config/jdf` a real directory, and `.gitignore` covers the key).
- `claude` — Claude Code's `~/.claude/settings.json` (model, hooks, plugins, auto mode) and
  `statusline.sh` (model, session cost, and today's/this month's spend on the current API
  key). Only these files are linked: `~/.claude` stays a real directory because it also holds
  credentials, history and transcripts. `~/.claude.json`, `themes/omarchy.json` (rewritten by
  `omarchy-theme-set-claude`) and `skills/` (AWS hook and Omarchy symlinks) stay out.
- `bootmode` — choose what logging in starts: `bootmode terminal` (Ghostty fullscreen in
  [cage](https://github.com/cage-kiosk/cage), no Hyprland), `bootmode desktop`, or `bootmode toggle`.
  It then asks whether to log out or reboot into it (`--now` / `--reboot` / `--later` skip the question).
  Stows a `~/.local/share/wayland-sessions/hyprland.desktop`, which uwsm reads before `/usr/share` when
  Omarchy's login-session starts. That entry runs `session-start`, which reads the mode from
  `~/.local/state/bootmode` (not in the repo) and runs `terminal-session` or plain `start-hyprland`. If the
  scripts are missing, the entry still starts Hyprland. Terminal mode needs `cage` and `wlr-randr`
  (`install.sh` warns if they're missing). To save battery, the terminal session also runtime-masks the
  user services that only matter on the desktop (wallpaper, fcitx5, notifiers, Hyprland portal, sleep lock),
  and unmasks them when it ends. Quitting Ghostty ends the session. A terminal session that dies
  within 5s switches back to desktop mode; failing that, Ctrl+Alt+F2 at the login screen and run
  `bootmode desktop`.
  Terminal mode has its own Ghostty theme, `~/.local/share/bootmode/ghostty.conf`, layered over
  the Omarchy theme so it stays readable with the backlight turned down: pure black, near-white text,
  a light palette (including a readable grey for comments), a yellow cursor and selection,
  `minimum-contrast = 7` so Neovim and other truecolour apps can't draw text too dark to read, and
  font size 11. The desktop's Ghostty is unchanged.
- `hypr` — Hyprland `bindings.lua` and `looknfeel.lua` (the rest of `~/.config/hypr` stays
  Omarchy-managed). `looknfeel.lua` drops gaps and gives only the focused window a 1px border
  and a soft glow, both in the active theme's `accent` read from `colors.toml` (theme switches
  reload Hyprland, so it recolours itself). Themes with their own window frame (windows-3.1)
  keep Omarchy's border.
- `omarchy-lock` — the `jfolino.lock` shell plugin: Omarchy's lock screen with a different
  design for each theme. `LockView.qml` embeds Omarchy's real lock view (password field,
  fingerprint) with its backdrop made transparent, and loads `themes/<theme-name>.qml` behind
  it, reading the name from `~/.local/state/omarchy/current/theme.name` (watched, so
  `omarchy theme set` swaps it live). Themes without a file get `themes/default.qml`, the
  movie-terminal look (glowing `HH:mm:ss`, prompt header, `[ ACCESS DENIED ]`). Overlays are
  decoration only and take their colours from the theme's `colors.toml` (`lock.pal("red")`),
  with shared bits in `parts/` (`Clock`, `Status`, `Txt`, `Glow`). A few examples: hackerman
  digital rain, retro-82 synthwave sun and grid, tokyo-night skyline with a neon sign,
  kanagawa ink waves and a hanko, catppuccin a cat on pastel digits, nord an animated aurora,
  lumon a corporate number grid, oled-low-glare a small dim clock that shifts a few pixels
  every minute. `Service.qml` and `FingerprintModel.js` are symlinks to Omarchy's lock plugin,
  so password/fingerprint handling keeps getting Omarchy's fixes. If Omarchy ever restructures
  its lock view, the overlay ends up hidden behind its backdrop but unlocking still works.
  After stowing, run `omarchy plugin enable jfolino.lock` then `omarchy restart shell` (while
  unlocked; also needed after editing overlays). Preview with `omarchy-shell lock preview`
  (click to close). Back to stock: `omarchy plugin enable omarchy.lock`.
  (`omarchy plugin validate` rejects it because of the symlinks; that check is for shared
  plugins, the shell loads it fine.)
- `starship` — terse `user@host:~/path (branch*)#` prompt. Colours are ANSI names, so they
  follow each Omarchy theme's terminal palette; the `#` turns red after a failed command.
- `omarchy-themes` — custom Omarchy themes in `~/.config/omarchy/themes` (deco-futura,
  desert-dusk-oled, octagon, oled-low-glare, phreak, starry-night, windows-3.1, windows-98) plus
  pure-black `colors.toml` overlays for the stock themes. `~/.config/omarchy/themes` stays a
  real directory and each theme is its own symlink, so themes added with
  `omarchy theme install` stay out of the repo. After editing an active theme, re-apply it
  with `omarchy theme set <name>`; Omarchy copies the theme rather than reading it live.
  Each custom theme has a `screensaver.txt`; the theme-set hook
  `hooks/theme-set.d/40-theme-screensaver` copies it to `~/.config/omarchy/branding/` on
  every switch, and themes without one get `branding/screensaver.default.txt` (your
  pre-theme screensaver) or the Omarchy logo back. Preview with
  `omarchy-launch-screensaver force`.
  For OLED, `hooks/theme-set.d/35-theme-oled-opaque` installs Omarchy's `window-opaque`
  toggle whenever a `mode = "dark"` theme is set, so Ghostty and other normally
  translucent windows are 100% opaque and the wallpaper never glows through the black;
  switching to a light theme removes it again (only if the hook added it).
  `hooks/font-set.d/10-hide-ghostty-restart` dismisses Omarchy's "restart Ghostty to see font
  change" notification; Ghostty already reloads the font live on the SIGUSR2 font-set sends.
- `nvim` — full AstroNvim v6 config (replaces Omarchy's LazyVim). Before stowing, run
  `mkdir -p ~/.config/nvim/lua/plugins` so that directory stays real: Omarchy symlinks
  its active theme into it as `theme.lua`, which `lua/plugins/omarchy.lua` reads.
- `tmux` — `tmux.conf` (started from Omarchy's default; `omarchy refresh tmux` would
  overwrite it). Ghostty runs `~/.local/bin/tmux-main`, which opens session `1` with a single
  window. Hold `/` and press `a` `s` `d` `f` … `l` to go to window 1–9 (keyd sends Alt+1–9),
  or `q` `w` `e` `r` for session 1–4 (Alt+F9–F12); a window or session that doesn't exist
  yet is created. `renumber-windows` is off so window numbers stay tied to their keys.
- `yazi` — `yazi.toml` with `show_hidden = true` (also used by yazi.nvim)

## Not stowed

- `plymouth` — the `ghost` boot splash: black screen of scrolling boot text, real systemd
  status lines in the accent colour, and the LUKS passphrase prompt as a centred
  `>> ENCRYPTED VOLUME DETECTED <<` / `KEY: ****_` that answers `ACCESS GRANTED`. It runs
  before the disk is unlocked, so the active theme's colours are baked in by
  `plymouth-ghost`: `plymouth-ghost install` (theme files + default), `plymouth-ghost test`
  from a text console to see it, then `plymouth-ghost sync` to rebuild the boot image
  (`limine-mkinitcpio`). Re-run `sync` after changing theme. `plymouth-ghost revert` goes
  back to Omarchy's splash. If it ever shows nothing at boot, the passphrase still works
  typed blind; or remove `splash` from the kernel line in the Limine menu.

- `keyd` — system-wide key remapping (home row mods, nav/workspace layers). keyd
  reads `/etc/keyd/` as root, so `./install.sh keyd` stows it there with sudo
  (`/etc/keyd/default.conf` → this repo) and runs `sudo keyd reload`. keyd doesn't
  watch the file: after editing, run `sudo keyd reload`.
- `firefox` — a system-wide Firefox policy (`/etc/firefox/policies/policies.json`,
  stowed with sudo by `./install.sh firefox`). It locks `browser.fullscreen.autohide`
  off so the tab strip stays visible when Hyprland opens Firefox fullscreen. Locked
  prefs override user.js and about:config. This file replaces Omarchy's
  `/usr/lib/firefox/distribution/policies.json`, so it repeats Omarchy's settings;
  copy over anything new Omarchy adds there. Restart Firefox after changes.
