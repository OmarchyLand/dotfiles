#!/usr/bin/env bash
# Stow every package in this repo into $HOME (target comes from .stowrc).
#
#   ./install.sh              restow all packages
#   ./install.sh bash nvim    restow only these
#   ./install.sh -n           dry run: show what would change
#
# plymouth is skipped (installed as root by plymouth-ghost; see README).
# keyd is stowed into /etc/keyd with sudo instead of into $HOME, then reloaded.
# A package that conflicts with a real file is reported and skipped, so one
# conflict doesn't stop the rest.
set -uo pipefail

cd "$(dirname "$(readlink -f "$0")")"

dry=()
if [[ ${1:-} == -n || ${1:-} == --dry-run ]]; then
  dry=(-n)
  shift
fi

skip=(plymouth)

if (($#)); then
  packages=("$@")
else
  packages=()
  for d in */; do
    d=${d%/}
    [[ " ${skip[*]} " == *" $d "* ]] && continue
    packages+=("$d")
  done
fi

# Directories that must stay real so stow links their contents instead of
# replacing the whole directory with one symlink.
#   nvim/lua/plugins  — Omarchy drops its theme.lua symlink in here
#   omarchy/themes    — themes from `omarchy theme install` stay out of the repo
#   omarchy/plugins   — plugins from `omarchy plugin add` stay out of the repo
#   .claude           — Claude Code keeps credentials, history and transcripts
#                       here; only settings.json and statusline.sh are linked
#   jdf               — amplitude.key (a secret) sits beside the stowed
#                       usage.toml and must never land in this public repo
# Do NOT add ~/.config/ghostty here. It has to stay one folded symlink, because
# omarchy-font-set runs `sed -i` (without --follow-symlinks) on its config.
# With the folded directory that sed writes into the repo. With a per-file link
# it swaps the link for a plain file and the next restow conflicts.
keep_real=(
  "$HOME/.config/nvim/lua/plugins"
  "$HOME/.config/omarchy/themes"
  "$HOME/.config/omarchy/plugins"
  "$HOME/.config/jdf"
  "$HOME/.claude"
)
((${#dry[@]})) || mkdir -p "${keep_real[@]}"

ok=() failed=()
for p in "${packages[@]}"; do
  if [[ ! -d $p ]]; then
    echo "!! $p: no such package" >&2
    failed+=("$p")
    continue
  fi
  # Restow for real; a dry run uses plain stow so it lists only new links.
  if ((${#dry[@]})); then mode=(-n -v); else mode=(-R); fi
  # keyd reads /etc/keyd as root, so link its config there. A plain file left
  # by the old copy-install is moved aside (keyd only reads *.conf) first.
  stow_cmd=(stow)
  if [[ $p == keyd ]]; then
    stow_cmd=(stow -t /etc/keyd)
    if ((${#dry[@]} == 0)); then
      stow_cmd=(sudo stow -d "$PWD" -t /etc/keyd)
      if [[ -f /etc/keyd/default.conf && ! -L /etc/keyd/default.conf ]]; then
        sudo mv /etc/keyd/default.conf /etc/keyd/default.conf.bak
      fi
    fi
  fi
  # Firefox reads /etc/firefox/policies/policies.json system-wide, and it
  # REPLACES Omarchy's /usr/lib/firefox/distribution/policies.json, so ours
  # carries Omarchy's settings too. Locked prefs there beat user.js, prefs.js
  # and about:config. Restart Firefox to pick up changes.
  if [[ $p == firefox ]]; then
    stow_cmd=(stow -t /etc/firefox/policies)
    if ((${#dry[@]} == 0)); then
      sudo mkdir -p /etc/firefox/policies
      stow_cmd=(sudo stow -d "$PWD" -t /etc/firefox/policies)
    fi
  fi
  if out=$("${stow_cmd[@]}" "${mode[@]}" "$p" 2>&1); then
    [[ $p == keyd && ${#dry[@]} -eq 0 ]] && sudo keyd reload
    # bootmode's terminal session needs these; desktop mode works without.
    if [[ $p == bootmode ]]; then
      missing=()
      for bin in cage wlr-randr; do command -v "$bin" >/dev/null || missing+=("$bin"); done
      ((${#missing[@]})) && echo "!! bootmode: terminal mode needs: omarchy pkg add ${missing[*]}" >&2
    fi
    # The assume alias in bash/.bash_aliases comes from Granted.
    [[ $p == bash ]] && ! command -v assumego >/dev/null &&
      echo "!! bash: 'assume' needs Granted: yay -S granted-bin" >&2
    ok+=("$p")
    [[ -n ${dry[*]} ]] && grep -v 'simulation mode' <<<"$out" | sed "s/^/   $p: /"
  else
    echo "!! $p:" >&2
    sed 's/^/   /' <<<"$out" >&2
    failed+=("$p")
  fi
done

echo
echo "stowed:  ${ok[*]:-none}${dry:+ (dry run)}"
((${#failed[@]})) && echo "failed:  ${failed[*]}"
echo "Run 'reload-shells' (or open a new terminal) to pick up bash changes."
((${#failed[@]} == 0))
