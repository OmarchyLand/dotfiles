# Omarchy environment (OMARCHY_PATH + PATH), needed even for non-interactive shells
[[ -r /usr/share/omarchy/default/bash/env-bootstrap ]] && source /usr/share/omarchy/default/bash/env-bootstrap

# Rust toolchain
[[ -r "$HOME/.cargo/env" ]] && . "$HOME/.cargo/env"

# Local secrets (API keys etc.). Lives outside the repo, never committed.
[[ -r "$HOME/.secrets" ]] && source "$HOME/.secrets"

# If not running interactively, don't do anything else (leave this above the rc source)
[[ $- != *i* ]] && return

# mise in shims mode: Omarchy's init runs `eval "$(mise activate bash)"`, which
# costs ~60ms at startup and runs `mise hook-env` (~40ms) before every prompt.
# Nothing here uses per-directory mise.toml files, so shims are enough. This
# stub answers that one `mise activate` call with the shim dirs (the
# system_shims_dir from /etc/mise/conf.d/omarchy-tools.toml, plus mise's
# command-wrappers for lazy tools) and passes every other call to real mise.
# Undo: delete this stub and the `unset -f mise` below.
mise() {
  if [[ $1 == activate ]]; then
    echo 'export PATH="$HOME/.local/share/mise/shims:$HOME/.local/share/mise/command-wrappers/bin:$PATH"'
  else
    command mise "$@"
  fi
}

# All the default Omarchy aliases and functions
# (don't mess with these directly, just overwrite them below)
source "$OMARCHY_PATH/default/bash/rc"
unset -f mise

# Personal aliases (sourced after Omarchy so they take precedence)
[[ -r "$HOME/.bash_aliases" ]] && source "$HOME/.bash_aliases"

# Live reload: `reload-shells` (Super+Alt+R) writes a new value into a stamp
# file; each shell re-sources its aliases at the next prompt when the value has
# changed. Reading the file with the `read` builtin costs no fork per prompt.
__reload_stamp="${XDG_STATE_HOME:-$HOME/.local/state}/bash-reload.stamp"
__reload_seen=
[[ -r $__reload_stamp ]] && read -r __reload_seen <"$__reload_stamp"
__reload_check() {
  local v=
  [[ -r $__reload_stamp ]] && read -r v <"$__reload_stamp"
  if [[ $v != "$__reload_seen" ]]; then
    __reload_seen=$v
    [[ -r "$HOME/.bash_aliases" ]] && source "$HOME/.bash_aliases"
  fi
}
PROMPT_COMMAND+=(__reload_check)
export OLLAMA_HOST=192.168.68.59:11434

# Unlock the GNOME keyring from the first terminal after an autologin boot
if [[ $- == *i* ]] && busctl --user get-property org.freedesktop.secrets \
     /org/freedesktop/secrets/collection/Default_5fkeyring \
     org.freedesktop.Secret.Collection Locked 2>/dev/null | grep -q true; then
  keyring-unlock
fi
