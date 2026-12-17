#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Aleksandr Kopylov
# SPDX-License-Identifier: GPL-3.0-only
"""fishy-bash — a fish-like bash on Linux, Termux and Windows Git Bash:
ble.sh (autosuggestions, syntax colors; not on Windows), fzf, starship,
history settings.

bash stays your shell: nothing here changes the login shell or hands off to
another shell. macOS isn't supported.

Pure standard library. Run: python setup.py
"""

import argparse
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

IS_WINDOWS = platform.system() == "Windows"
IS_MACOS = platform.system() == "Darwin"
IS_TERMUX = "TERMUX_VERSION" in os.environ
HOME = Path.home()
DRY_RUN = False
NO_SUDO = False  # --no-sudo: never call sudo; apt tools go into ~ instead

FISHY_DIR = HOME / ".config" / "fishy"
FISHY_BASHRC = FISHY_DIR / "bashrc.bash"
FISHY_BLERC = FISHY_DIR / "blerc"
# Files copied into ~ as-is. Every tool in bashrc.bash is guarded at runtime
# (`command -v`, `[[ -f ]]`), so they work whatever got installed.
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
TEMPLATES = ("bashrc.bash", "blerc", "starship.toml")
BLESH_URL = ("https://github.com/akinomyoga/ble.sh/releases/download/"
             "nightly/ble-nightly.tar.xz")

# Everything this script adds to a file you own sits between these markers,
# so a re-run replaces its own block instead of appending a duplicate.
MARK_BEGIN = "# >>> fishy >>>"
MARK_END = "# <<< fishy <<<"


# ---------------------------------------------------------------------------
# Terminal colors
# ---------------------------------------------------------------------------
# Plain text on Windows: its console shows ANSI codes raw unless a program
# switches them on through the Win32 API, which isn't worth the code here.
USE_COLOR = sys.stdout.isatty() and not IS_WINDOWS


def _c(code, s):
    return f"\033[{code}m{s}\033[0m" if USE_COLOR else s


def info(msg):
    print(_c("0;32", "[+]") + f" {msg}")


def warn(msg):
    print(_c("1;33", "[!]") + f" {msg}")


def error(msg):
    print(_c("0;31", "[x]") + f" {msg}")
    sys.exit(1)


def title(msg):
    print("\n" + _c("0;36", f"=== {msg} ==="))


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------
def ask(prompt, default="y"):
    """Y/n prompt. Non-interactive stdin auto-accepts the default."""
    if not sys.stdin.isatty():
        return default == "y"
    suffix = "[Y/n]" if default == "y" else "[y/N]"
    try:
        answer = input(f"  {prompt} {suffix}: ").strip()
    except EOFError:
        return default == "y"
    if not answer:
        answer = default
    return answer.lower().startswith("y")


# ---------------------------------------------------------------------------
# Process / file helpers
# ---------------------------------------------------------------------------
def run(args, check=False, **kwargs):
    """Run an executable with an argument list. check=False: callers read
    .returncode themselves instead of catching CalledProcessError."""
    return subprocess.run([str(a) for a in args], check=check, **kwargs)


def find_bash():
    """bash to run install scripts with. On Windows, prefer Git Bash: a bare
    `bash` on PATH can be System32\\bash.exe, which is the WSL launcher."""
    if IS_WINDOWS:
        for base in (r"C:\Program Files\Git", r"C:\Program Files (x86)\Git"):
            cand = Path(base) / "bin" / "bash.exe"
            if cand.exists():
                return str(cand)
    return shutil.which("bash") or shutil.which("sh")


def shell(script, *args):
    """Run a POSIX shell snippet (for install scripts / pipelines).

    Pass variable data as args and refer to it as "$1", "$2"... in the script.
    Never format it into the script text: the shell would parse a `"` or
    `$(...)` inside it as code."""
    if DRY_RUN:
        info(f"[dry-run] would run shell step: {script.strip().splitlines()[0][:80]}...")
        return None
    sh = find_bash()
    if not sh:
        warn("No POSIX shell available; skipping shell step.")
        return None
    # The word after the script becomes $0 (the name shown in error messages).
    return subprocess.run([sh, "-c", script, "sh", *map(str, args)], check=False)


def write_file(path, content):
    """Write text with LF line endings, creating parent dirs."""
    path = Path(path)
    if DRY_RUN:
        info(f"[dry-run] would write {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)


def backup(path):
    path = Path(path)
    if not path.exists():
        return
    # Timestamped, so a second run can't overwrite the first backup.
    bak = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    if DRY_RUN:
        info(f"[dry-run] would back up {path} -> {bak}")
        return
    shutil.copy2(path, bak)
    warn(f"Old {path.name} backed up to {bak}")


def template(name):
    return (TEMPLATES_DIR / name).read_text(encoding="utf-8")


def read_text(path):
    path = Path(path)
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


_BLOCK_RE = re.compile(
    rf"^{re.escape(MARK_BEGIN)}\n.*?^{re.escape(MARK_END)}\n?", re.MULTILINE | re.DOTALL)


def with_block(text, body):
    """Return text with body inside the fishy markers: replace the existing
    block in place, or append one at the end."""
    block = f"{MARK_BEGIN}\n{body.rstrip()}\n{MARK_END}\n"
    if _BLOCK_RE.search(text):
        # A function replacement is inserted literally; a plain string would
        # have its backslashes interpreted as regex escapes.
        return _BLOCK_RE.sub(lambda _m: block, text, count=1)
    text = text.rstrip("\n")
    return (text + "\n\n" if text else "") + block


def save_if_changed(path, old, new):
    if new == old:
        info(f"{Path(path).name} already up to date.")
        return
    backup(path)
    write_file(path, new)


def missing_tools(*names):
    """The names not found on PATH."""
    return [n for n in names if not shutil.which(n)]


def clone_or_update(repo, dest):
    dest = Path(dest)
    if DRY_RUN:
        action = "update" if (dest / ".git").is_dir() else "clone"
        info(f"[dry-run] would {action} {repo} -> {dest}")
        return
    if (dest / ".git").is_dir():
        info(f"Updating {dest.name}...")
        run(["git", "-C", str(dest), "pull", "--quiet"])
    else:
        info(f"Cloning {dest.name}...")
        run(["git", "clone", "--quiet", "--depth", "1", repo, str(dest)])


# ---------------------------------------------------------------------------
# fzf and starship: OS package manager first, a copy in ~ as the fallback
# ---------------------------------------------------------------------------
# Package names per manager. A renamed package is a one-line fix here.
PACKAGES = {
    "fzf": {"apt": "fzf", "winget": "junegunn.fzf", "pkg": "fzf"},
    "starship": {"apt": "starship", "winget": "Starship.Starship", "pkg": "starship"},
}


def package_manager():
    """The package manager to use here, or None (then everything goes into ~)."""
    if IS_TERMUX:
        return "pkg"
    if IS_WINDOWS:
        return "winget" if shutil.which("winget") else None
    if shutil.which("apt-get") and shutil.which("dpkg-query"):
        return "apt"
    return None


def install_packages():
    """Install fzf and starship with the package manager. Returns the tools it
    now manages; the caller installs the rest into ~."""
    mgr = package_manager()
    if mgr is None:
        info("No apt or winget found: fzf and starship go into ~ instead.")
        return set()
    names = {tool: pkgs[mgr] for tool, pkgs in PACKAGES.items()}
    return {"apt": apt_install, "winget": winget_install, "pkg": pkg_install}[mgr](names)


# --- apt (Debian, Ubuntu, Kubuntu, WSL) ---
def dpkg_installed(package):
    r = run(["dpkg-query", "-W", "-f=${Status}", package],
            capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "install ok installed"


def parse_candidate(policy_output):
    """The version `apt-cache policy` would install, or None."""
    m = re.search(r"^\s*Candidate:\s*(\S+)", policy_output, re.MULTILINE)
    return m.group(1) if m and m.group(1) != "(none)" else None


def apt_candidate(package):
    # LC_ALL=C: apt translates "Candidate:", which would break the parsing.
    r = run(["apt-cache", "policy", package], capture_output=True, text=True,
            env={**os.environ, "LC_ALL": "C"})
    return parse_candidate(r.stdout)


def have_sudo():
    """True if this user may run sudo. With a terminal, asks for the password
    once; sudo then caches it, so the apt-get calls after this don't ask again."""
    if not shutil.which("sudo"):
        return False
    if not sys.stdin.isatty():
        # Nowhere to type a password: only passwordless sudo can work.
        return run(["sudo", "-n", "true"], capture_output=True).returncode == 0
    info("Checking sudo rights for apt-get (may ask for your password)...")
    return run(["sudo", "-v"]).returncode == 0


def apt_install(names):
    managed = {t for t, pkg in names.items() if dpkg_installed(pkg)}
    for t in sorted(managed):
        info(f"{t} already installed via apt (updates: sudo apt-get upgrade).")
    todo = {t: pkg for t, pkg in names.items() if t not in managed}
    if not todo:
        return managed
    tools = ", ".join(sorted(todo))
    if NO_SUDO:
        info(f"--no-sudo: {tools} go into ~ instead of apt.")
        return managed
    if DRY_RUN:
        avail = {t for t, pkg in todo.items() if apt_candidate(pkg)}
        info(f"[dry-run] would ask for sudo, then: apt-get update && "
             f"apt-get install -y {' '.join(todo[t] for t in sorted(avail))}")
        return managed | avail
    # Ask before sudo: on some machines (prod servers, shared boxes) elevating
    # needs a reason. No: the same tools go into ~ without root.
    if not ask(f"Install {tools} with sudo apt-get? (n: into ~, no sudo)"):
        info(f"No sudo: {tools} go into ~ instead.")
        return managed
    if not have_sudo():
        warn(f"No sudo rights: {tools} will go into ~ instead.")
        return managed
    try:
        # Refresh the lists first: a stale or empty cache (fresh containers)
        # makes a package look missing.
        run(["sudo", "apt-get", "update"])
        avail = {t: pkg for t, pkg in todo.items() if apt_candidate(pkg)}
        for t in sorted(todo.keys() - avail.keys()):
            info(f"{t} isn't in your apt sources (older release?); it goes into ~ instead.")
        if not avail:
            return managed
        if run(["sudo", "apt-get", "install", "-y", *avail.values()]).returncode:
            warn("apt-get install failed; those tools go into ~ instead.")
            return managed
        return managed | avail.keys()
    finally:
        # Forget the cached password: the fallback installers that run next
        # are downloaded code and must not get passwordless sudo.
        run(["sudo", "-k"])


# --- winget (Windows) ---
# --exact: match the ID exactly, not as a substring. --source winget: only
# Microsoft's community repo, not the Store. --accept-source-agreements: no
# interactive prompt on first use.
WINGET_FLAGS = ["--exact", "--source", "winget", "--accept-source-agreements"]


def winget_install(names):
    managed = set()
    for tool, pkg_id in names.items():
        listed = run(["winget", "list", "--id", pkg_id, *WINGET_FLAGS],
                     capture_output=True)
        if listed.returncode == 0:
            info(f"{tool} already installed via winget (updates: winget upgrade --all).")
            managed.add(tool)
        elif DRY_RUN:
            info(f"[dry-run] would run: winget install --id {pkg_id} ...")
            managed.add(tool)
        else:
            info(f"Installing {tool} via winget...")
            r = run(["winget", "install", "--id", pkg_id, *WINGET_FLAGS,
                     "--silent", "--accept-package-agreements"])
            if r.returncode == 0:
                managed.add(tool)
            else:
                warn(f"winget couldn't install {tool}; it goes into ~ instead.")
    return managed


# --- pkg (Termux) ---
def pkg_install(names):
    """Termux's own package manager: unprivileged, no sudo. No fallback here:
    the upstream Linux binaries need glibc, and Termux uses Android's libc."""
    if DRY_RUN:
        info(f"[dry-run] would run: pkg install -y {' '.join(names.values())}")
    else:
        info("Installing fzf and starship via pkg...")
        if run(["pkg", "install", "-y", *names.values()]).returncode:
            warn("pkg install failed; fzf/starship may be missing.")
    return set(names)


# --- Fallback: a copy in ~ (no package manager, no sudo, or not packaged) ---
def local_copy(tool):
    """Where the fallback puts each tool."""
    if tool == "fzf":
        return HOME / ".fzf"
    return HOME / "bin" / ("starship.exe" if IS_WINDOWS else "starship")


def is_within(path, base):
    path, base = Path(path).resolve(), Path(base).resolve()
    return path == base or base in path.parents


def install_local(tool):
    """Install or update the copy in ~ -- unless the tool already comes from
    somewhere else (another package manager, a manual install)."""
    found = shutil.which(tool)
    if found and not is_within(found, local_copy(tool)):
        info(f"{tool} found at {found}; leaving it alone.")
        return
    {"fzf": install_fzf_local, "starship": install_starship_local}[tool]()


def install_fzf_local():
    """Binary only (--bin): bashrc.bash loads the key bindings itself."""
    # git for the clone, curl for the binary the installer downloads.
    missing = missing_tools("git", "curl")
    if missing:
        warn(f"Skipping fzf: {', '.join(missing)} not found on PATH.")
        return
    if IS_WINDOWS and not shutil.which("unzip"):
        warn("fzf's installer needs `unzip` to unpack the Windows build; "
             "it isn't on PATH, so this step may fail.")
    clone_or_update("https://github.com/junegunn/fzf.git", HOME / ".fzf")
    shell("~/.fzf/install --bin")


def install_starship_local():
    """Re-running the official installer is also how this copy gets updated."""
    if missing_tools("curl"):
        warn("Skipping Starship: curl not found on PATH.")
        return
    info("Installing/updating Starship in ~/bin...")
    if not DRY_RUN:
        # The installer refuses a --bin-dir that doesn't exist yet.
        (HOME / "bin").mkdir(parents=True, exist_ok=True)
    # Download fully first (-f: fail on HTTP errors), then run: piping
    # curl into sh would run an error page or a cut-off script.
    shell('tmp="$(mktemp)" && '
          'curl -fsSL https://starship.rs/install.sh -o "$tmp" && '
          'sh "$tmp" --bin-dir ~/bin --yes; rc=$?; rm -f "$tmp"; '
          '[ "$rc" -eq 0 ] || echo "starship install failed; see https://starship.rs"')


def _make_writable_and_retry(func, path, _exc):
    # git marks its object files read-only; Windows won't delete those.
    # Add the write bit to the current mode rather than replacing the mode,
    # and never chmod a symlink: chmod follows it to the target.
    if not os.path.islink(path):
        os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)
    func(path)


def offer_to_remove_local_copy(tool):
    """bashrc.bash puts ~/bin and ~/.fzf/bin first on PATH, so an old copy
    there would shadow the package-manager one and never get updates."""
    path = local_copy(tool)
    if not path.exists() and not path.is_symlink():
        return
    msg = f"Old {tool} at {path} would shadow the package-manager one."
    if DRY_RUN:
        info(f"[dry-run] {msg} Would offer to delete it.")
        return
    warn(msg)
    if not sys.stdin.isatty():
        warn("No terminal to ask on; delete it by hand.")
        return
    if not ask(f"Delete {path}"):
        return
    if path.is_symlink():
        # Remove only the link. rmtree refuses links, and deleting what one
        # points to (a dotfiles repo, say) isn't ours to do.
        path.unlink()
    elif path.is_dir():
        # onexc replaced onerror in Python 3.12 (same handler, new name).
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_make_writable_and_retry)
        else:
            shutil.rmtree(path, onerror=_make_writable_and_retry)
    else:
        path.unlink()
    info(f"Deleted {path}.")


def install_tools():
    managed = install_packages()
    for tool in PACKAGES:
        if tool in managed:
            offer_to_remove_local_copy(tool)
        else:
            install_local(tool)



# ---------------------------------------------------------------------------
# bash setup (Linux, Termux, Git Bash)
# ---------------------------------------------------------------------------
def install_blesh():
    """Install or update ble.sh from the nightly tarball (Linux and Termux
    only). The tarball is prebuilt, so unlike a git checkout it needs no make."""
    if DRY_RUN:
        info(f"[dry-run] would download {BLESH_URL}")
        info("[dry-run] would run: bash ble-nightly/ble.sh --install ~/.local/share")
        return
    info("Installing/updating ble.sh (nightly build)...")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "ble-nightly.tar.xz"
        try:
            urllib.request.urlretrieve(BLESH_URL, archive)
        except OSError as e:
            warn(f"ble.sh download failed ({e}); skipping it.")
            return
        try:
            with tarfile.open(archive) as tar:
                safe_extract(tar, tmp)
        except (tarfile.TarError, ValueError) as e:
            warn(f"ble.sh archive rejected ({e}); skipping it.")
            return
        r = shell('bash "$1" --install "$HOME/.local/share"',
                  Path(tmp) / "ble-nightly" / "ble.sh")
        if r is not None and r.returncode:
            warn("ble.sh install failed (see above); the rest still works without it.")


def safe_extract(tar, dest):
    """Extract only into dest: no absolute paths, ../ escapes, links pointing
    outside, or device files."""
    if hasattr(tarfile, "data_filter"):
        # Built-in version of the checks below: Python 3.12+, and security
        # backports in 3.8.17 / 3.9.17 / 3.10.12 / 3.11.4.
        tar.extractall(dest, filter="data")
        return
    # Older Pythons: allow regular files and dirs only. Checking link targets
    # by text before extraction can be beaten by a chain of links (a link
    # created by one member redirects the next), and ble.sh's tarball has no
    # links anyway. Without links, a path check by text is exact.
    root = os.path.realpath(dest)
    for m in tar.getmembers():
        if not (m.isfile() or m.isdir()):
            raise ValueError(f"only files and dirs allowed: {m.name}")
        target = os.path.realpath(os.path.join(root, m.name))
        if os.path.commonpath([root, target]) != root:
            raise ValueError(f"path escapes the extract dir: {m.name}")
    tar.extractall(dest)


def write_starship_toml():
    path = HOME / ".config" / "starship.toml"
    save_if_changed(path, read_text(path), template("starship.toml"))


def patch_bashrc():
    bashrc = HOME / ".bashrc"
    old = read_text(bashrc)

    # The old zsh-everywhere version added an unmarked `exec zsh` launcher.
    # It isn't removed automatically any more: point at it instead.
    for n, line in enumerate(old.splitlines(), 1):
        if re.match(r"\s*exec\s+zsh\b", line):
            warn(f"~/.bashrc:{n} runs `{line.strip()}`, which replaces bash "
                 "with zsh. Delete it (and its if/fi) to stay in bash.")

    new = with_block(old, '[ -f "$HOME/.config/fishy/bashrc.bash" ] && '
                          '. "$HOME/.config/fishy/bashrc.bash"')
    save_if_changed(bashrc, old, new)


_SOURCES_BASHRC = re.compile(
    r"""(?:^|[\s;&|])(?:\.|source)\s+["']?(?:~|\$HOME|\$\{HOME\})/\.bashrc\b""")


def sources_bashrc(text):
    """True if an uncommented line runs `. ~/.bashrc` / `source "$HOME/.bashrc"`.
    Matches Debian's ~/.profile, Git Bash's generated ~/.bash_profile, and our
    own block; a comment that merely mentions .bashrc doesn't count."""
    return any(_SOURCES_BASHRC.search(line)
               for line in text.splitlines()
               if not line.lstrip().startswith("#"))


def ensure_login_sources_bashrc():
    """A login shell (Git Bash, ssh, Termux) reads only the FIRST file that
    exists of these three and never reads ~/.bashrc on its own."""
    for name in (".bash_profile", ".bash_login", ".profile"):
        path = HOME / name
        if path.exists():
            text = read_text(path)
            if sources_bashrc(text):
                info(f"~/{name} already sources ~/.bashrc.")
                return
            break
    else:
        path, text = HOME / ".bash_profile", ""
    info(f"Making ~/{path.name} source ~/.bashrc for login shells...")
    # $BASH_VERSION check: ~/.profile is also read by sh/dash logins.
    body = ('if [ -n "$BASH_VERSION" ] && [ -f "$HOME/.bashrc" ]; then\n'
            '    . "$HOME/.bashrc"\n'
            'fi')
    save_if_changed(path, text, with_block(text, body))


def configure_bash():
    title("bash setup")
    if IS_WINDOWS:
        # bashrc.bash doesn't load it in Git Bash either (too slow there).
        info("Skipping ble.sh: it lags in Git Bash.")
    else:
        install_blesh()
        write_file(FISHY_BLERC, template("blerc"))
    install_tools()
    write_starship_toml()
    write_file(FISHY_BASHRC, template("bashrc.bash"))
    patch_bashrc()
    ensure_login_sources_bashrc()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
PLAN = """
Will install/update: ble.sh (autosuggestions, syntax colors) into ~,
                     except on Windows (it lags in Git Bash)
                     fzf (fuzzy Ctrl+R / Ctrl+T / Alt+C) and starship (prompt)
                     with apt (asks first whether to use sudo), winget or
                     pkg; into ~ if that isn't possible or you say no
Will write:          ~/.config/fishy/bashrc.bash,
                     ~/.config/fishy/blerc (not on Windows),
                     ~/.config/starship.toml (backup kept if it differs)
Will patch:          ~/.bashrc (marker block; backup kept),
                     ~/.bash_profile or ~/.profile if it doesn't source ~/.bashrc
"""


def check_user():
    """Run as a normal user. Root (root login, `sudo -i`, `su`, `sudo python
    setup.py`) is refused: everything goes into one user's home, and sudo is
    only needed later for the package-manager step, which asks for it itself."""
    if not hasattr(os, "geteuid"):  # Windows has no uid model
        return
    if os.geteuid() == 0:
        who = os.environ.get("SUDO_USER")
        hint = f"Run it as {who} without sudo" if who else "Log in as a normal user"
        error(f"Don't run this as root. {hint}; it uses sudo itself when needed.")
    # `sudo -u someone` can keep the caller's $HOME: files would land in a home
    # the current user doesn't own.
    try:
        owner = HOME.stat().st_uid
    except OSError:
        return
    if owner != os.geteuid():
        error(f"{HOME} isn't owned by the current user (uid {os.geteuid()}). "
              "Run it as the owner of that dir.")


def parse_args():
    parser = argparse.ArgumentParser(
        description="fishy-bash -- fish-like bash setup "
                    "(Linux, Termux, Windows Git Bash)")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Only print what would be installed/written")
    parser.add_argument(
        "--no-sudo", action="store_true",
        help="Never call sudo: fzf/starship go into ~ instead of apt")
    return parser.parse_args()


def main():
    global DRY_RUN, NO_SUDO
    args = parse_args()
    DRY_RUN, NO_SUDO = args.dry_run, args.no_sudo

    title("fishy-bash setup" + (" [DRY RUN]" if DRY_RUN else ""))

    if IS_MACOS:
        error("macOS isn't supported.")

    check_user()

    missing = [n for n in TEMPLATES if not (TEMPLATES_DIR / n).is_file()]
    if missing:
        error(f"Missing {', '.join(missing)} in {TEMPLATES_DIR}. "
              "Run setup.py from a full clone of the repo.")

    if IS_WINDOWS:
        # Windows looks for git/curl/unzip in the current dir before PATH, so
        # a planted git.exe in some random folder would run. Nothing here
        # uses relative paths, so moving to the script's own dir is safe.
        os.chdir(Path(__file__).resolve().parent)

    where = "Termux" if IS_TERMUX else platform.system()
    info(f"{where}: configuring bash")

    print(PLAN)
    if not ask("Proceed"):
        warn("Cancelled. Nothing changed.")
        return

    configure_bash()

    print()
    info("Done. Open a new terminal to load it.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
        error("Interrupted.")
