# Installed by fishy-bash setup.py from templates/bashrc.bash; every run
# overwrites this copy. Your own settings belong in ~/.bashrc; to change these
# defaults, edit the template and re-run.

# Interactive shells only: scripts, `ssh host cmd` and tool-spawned
# shells skip everything below.
[[ $- == *i* ]] || return

# Prepend the fallback install dirs (if they exist) once, so nested
# shells don't grow PATH.
for _d in "$HOME/bin" "$HOME/.fzf/bin"; do
    [[ -d $_d ]] || continue
    case ":$PATH:" in *":$_d:"*) ;; *) PATH="$_d:$PATH" ;; esac
done
unset _d

# ble.sh: load first, attach last (its documented order).
# Skipped on Git Bash/MSYS2 ($MSYSTEM is set there): ble.sh starts many small
# processes while you type, and starting one is slow on Windows, so it lags.
if [[ ! ${MSYSTEM-} && -f "$HOME/.local/share/blesh/ble.sh" ]]; then
    source -- "$HOME/.local/share/blesh/ble.sh" --attach=none --rcfile "$HOME/.config/fishy/blerc"
fi

# History
HISTSIZE=10000
HISTFILESIZE=10000
HISTCONTROL=ignoreboth   # skip duplicates and lines starting with a space
shopt -s histappend      # append to ~/.bash_history instead of overwriting

# Aliases
alias ls='ls --color=auto'
alias ll='ls -lah --color=auto'
alias la='ls -A --color=auto'

# fzf: under ble.sh it's loaded from blerc instead (they conflict otherwise).
if [[ ! ${BLE_VERSION-} ]] && command -v fzf >/dev/null; then
    # fzf >= 0.48 prints its own setup; older builds (Debian 12) ship a file.
    if _fzf_init=$(fzf --bash 2>/dev/null); then
        eval "$_fzf_init"
    elif [[ -f /usr/share/doc/fzf/examples/key-bindings.bash ]]; then
        source /usr/share/doc/fzf/examples/key-bindings.bash
    fi
    unset _fzf_init
fi

# Starship
if command -v starship >/dev/null; then
    eval "$(starship init bash)"
fi

[[ ! ${BLE_VERSION-} ]] || ble-attach
