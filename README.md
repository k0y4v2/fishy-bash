# fishy-bash

One installer that gives bash a fish-like experience — ghost autosuggestions,
syntax colors, fuzzy history, a clean prompt. Pure standard library, no pip
installs. bash stays your shell: nothing changes your login shell or hands off
to another shell.

```sh
python setup.py            # shows the plan, asks before changing anything
python setup.py --dry-run  # only prints what would change
python setup.py --no-sudo  # never calls sudo (prod/shared boxes)
```

| Platform | fzf and starship come from |
|----------|-----------------------------|
| Debian/Ubuntu/WSL with sudo rights | `apt-get` (asks whether to use sudo first) |
| Linux without sudo, not apt-based, or you said no | copies in `~` |
| Windows (Git Bash) | `winget` (starship's MSI may show a UAC prompt) |
| Termux | `pkg` |

A tool apt doesn't package (starship before Debian 13 / Ubuntu 25.04) also goes
into `~`. If a tool is already on PATH from somewhere else (dnf, scoop, a
manual install), the script leaves it alone.

Run it as your normal user. Root (`sudo python setup.py`, `sudo -i`, a root
login) is refused; the script calls sudo itself for apt-get.

macOS isn't supported. The copies in `~` need `git` and `curl` (fzf) and
`curl` (starship); on Windows fzf's installer also needs `unzip`. A missing
tool skips that step with a warning.

## What it sets up

- [ble.sh](https://github.com/akinomyoga/ble.sh) — autosuggestions, syntax
  highlighting (keys left at ble.sh's defaults; substring history search is
  Ctrl+X P / Ctrl+X N). Installed from the nightly
  tarball into `~/.local/share/blesh` (no `make` needed); re-running updates it.
  Not on Windows: ble.sh starts many small processes while you type, which is
  slow on Windows, so Git Bash lags with it (and gets no `blerc`, ble.sh's
  settings file). fzf and starship still work there.
- [fzf](https://github.com/junegunn/fzf) — Ctrl+R fuzzy history, Ctrl+T / Alt+C
  pickers. Package, or binary only in `~/.fzf/bin`.
- [starship](https://starship.rs) prompt. Package, or `~/bin/starship`.
- History (`ignoreboth`, `histappend`, 10k entries) and `ls` aliases.

Files:
- `~/.config/fishy/bashrc.bash`, `~/.config/fishy/blerc` and
  `~/.config/starship.toml` — copied from `templates/`, overwritten on every run
  (`starship.toml` is backed up first). Put your own settings in `~/.bashrc`;
  to change the defaults, edit `templates/` and re-run.
- `~/.bashrc` gets one line that sources the generated file, between
  `# >>> fishy >>>` / `# <<< fishy <<<` markers. Re-runs replace that block
  instead of appending; delete it to uninstall. Before any change, the old file
  is copied to `~/.bashrc.bak-<timestamp>`.
- If your login-shell file (the first of `~/.bash_profile`, `~/.bash_login`,
  `~/.profile`) doesn't source `~/.bashrc`, a marked block is added so login
  shells (Git Bash, ssh, Termux) load it too.

Everything is behind `[[ $- == *i* ]] || return`, so scripts, `ssh host cmd`
and tool-spawned shells never load ble.sh or the prompt.

Upgrading from the zsh-everywhere version: delete the old `exec zsh` launcher
block from `~/.bashrc` by hand; the script warns with its line number. Your
`~/.zshrc` and plugins are left alone.

## Updates

| What | How |
|------|-----|
| fzf, starship (apt) | `sudo apt-get update && sudo apt-get upgrade` |
| fzf, starship (winget) | `winget upgrade --all` |
| fzf, starship (Termux) | `pkg upgrade` |
| ble.sh, and copies in `~` | re-run `python setup.py` |

When a package manager takes over a tool, the script offers to delete the old
copy in `~`: `~/bin` and `~/.fzf/bin` come first on PATH, so it would shadow
the package and never update. On Windows, open a new terminal after winget
installs something: PATH changes only reach new terminals.

## Notes

- Termux detection is via the `TERMUX_VERSION` env var it sets itself.

## Tests

```sh
python -m unittest discover -s tests -v
```

Standard library only. Covers the file-editing and parsing helpers and the apt
decisions (with apt and sudo mocked); real installs and the Windows/Termux
paths still need a real run.
