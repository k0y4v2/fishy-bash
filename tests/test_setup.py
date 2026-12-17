# SPDX-FileCopyrightText: 2026 Aleksandr Kopylov
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for setup.py's parsing and file-editing helpers.

Run from the repo root: python -m unittest discover -s tests -v
Nothing here touches the real home dir or the network: every test that writes
files points setup.HOME at a temp dir.
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
import warnings
from pathlib import Path
from unittest import mock

# setup.py sits one level up; make it importable however the tests are started.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import setup  # noqa: E402


class WithBlockTest(unittest.TestCase):
    BLOCK = f"{setup.MARK_BEGIN}\nbody\n{setup.MARK_END}\n"

    def test_empty_file_gets_only_the_block(self):
        self.assertEqual(setup.with_block("", "body"), self.BLOCK)

    def test_append_leaves_one_blank_line(self):
        self.assertEqual(setup.with_block("a\n\n\n", "body"), "a\n\n" + self.BLOCK)

    def test_replaces_existing_block_in_place(self):
        text = "a\n" + self.BLOCK + "b\n"
        new = setup.with_block(text, "other")
        self.assertEqual(new, f"a\n{setup.MARK_BEGIN}\nother\n{setup.MARK_END}\nb\n")

    def test_rerun_is_idempotent(self):
        once = setup.with_block("a\n", "body")
        self.assertEqual(setup.with_block(once, "body"), once)

    def test_backslashes_are_literal(self):
        text = setup.with_block("", "x")
        self.assertIn(r"echo \1 \n", setup.with_block(text, r"echo \1 \n"))


class SourcesBashrcTest(unittest.TestCase):
    def test_matches(self):
        for line in (
            '    . "$HOME/.bashrc"',                            # Debian ~/.profile
            "if [ -f ~/.bashrc ]; then . ~/.bashrc; fi",        # Git Bash
            'source "${HOME}/.bashrc"',
        ):
            with self.subTest(line=line):
                self.assertTrue(setup.sources_bashrc(line))

    def test_non_matches(self):
        for line in (
            '# . "$HOME/.bashrc"',            # commented out
            "# this file is like .bashrc",    # mere mention
            ". ~/.bashrc_local",              # different file
        ):
            with self.subTest(line=line):
                self.assertFalse(setup.sources_bashrc(line))


def _tar(members):
    """Build an in-memory tar from (TarInfo, data-or-None) pairs."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for info, data in members:
            if data is not None:
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
            else:
                t.addfile(info)
    buf.seek(0)
    return tarfile.open(fileobj=buf)


def _member(name, kind=tarfile.REGTYPE, linkname=""):
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = linkname
    return info


# Must raise: extracting these would write or point outside the target dir.
BAD_ARCHIVES = {
    "dotdot": [(_member("../evil"), b"x")],
    "symlink_out": [(_member("link", tarfile.SYMTYPE, "/etc/passwd"), None)],
    "hardlink_out": [(_member("link", tarfile.LNKTYPE, "../../etc/passwd"), None)],
    "device": [(_member("dev", tarfile.CHRTYPE), None)],
}


@contextlib.contextmanager
def _fallback_mode():
    """Make safe_extract take its manual path: hand it a "tarfile" module with
    no data_filter. The fallback calls extractall() without filter=, which
    newer Pythons warn about; real runs of it only happen on older ones."""
    with mock.patch.object(setup, "tarfile", types.SimpleNamespace()), \
            warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        yield


class SafeExtractTest(unittest.TestCase):
    """Run every case twice: with Python's built-in "data" filter, and with
    the manual fallback used on Pythons that lack it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = Path(self.tmp.name) / "out"
        self.dest.mkdir()

    def modes(self):
        # Factories, not context managers: a @contextmanager object can be
        # entered only once, and each case needs a fresh one.
        yield "builtin", contextlib.nullcontext
        yield "fallback", _fallback_mode

    def test_good_archive_extracts(self):
        for mode, ctx in self.modes():
            with self.subTest(mode=mode), ctx():
                good = _tar([(_member("dir/file.txt"), b"hello")])
                setup.safe_extract(good, self.dest / mode)
                self.assertEqual((self.dest / mode / "dir/file.txt").read_bytes(), b"hello")

    def test_bad_archives_are_refused(self):
        if not hasattr(tarfile, "data_filter"):
            self.skipTest("this Python has no built-in tar filter")
        for mode, ctx in self.modes():
            for name, members in BAD_ARCHIVES.items():
                # install_blesh catches exactly these two exception types.
                with self.subTest(mode=mode, case=name), ctx(), \
                        self.assertRaises((tarfile.TarError, ValueError)):
                    setup.safe_extract(_tar(members), self.dest)

    def test_fallback_refuses_any_link(self):
        # Even one pointing inside: a chain of such links can escape.
        inside = [(_member("dir/file"), b"x"), (_member("link", tarfile.SYMTYPE, "dir"), None)]
        with _fallback_mode(), self.assertRaises(ValueError):
            setup.safe_extract(_tar(inside), self.dest)

    def test_absolute_path_stays_inside(self):
        # The fallback refuses it; the built-in filter strips the leading "/"
        # and extracts inside dest. Either way nothing may land outside.
        outside = Path(self.tmp.name) / "abs_evil"
        for mode, ctx in self.modes():
            with self.subTest(mode=mode), ctx():
                with contextlib.suppress(tarfile.TarError, ValueError):
                    setup.safe_extract(_tar([(_member(str(outside)), b"x")]), self.dest)
                self.assertFalse(outside.exists())


class TempHomeTest(unittest.TestCase):
    """Base class: setup.HOME points at an empty temp dir for each test."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patcher = mock.patch.object(setup, "HOME", self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def quiet(self, func):
        """Call func, return what it printed."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            func()
        return out.getvalue()


OLD_LAUNCHER = """\
# fishy-zsh-pwsh: run zsh only for interactive shells
if [[ $- == *i* ]] && [ -t 0 ] && command -v zsh >/dev/null 2>&1; then
  exec zsh
fi
"""


class PatchBashrcTest(TempHomeTest):
    def test_adds_block_once(self):
        bashrc = self.home / ".bashrc"
        bashrc.write_text("alias x=y\n")
        self.quiet(setup.patch_bashrc)
        first = bashrc.read_text()
        self.assertIn(setup.MARK_BEGIN, first)
        self.assertIn("alias x=y", first)
        self.assertIn("already up to date", self.quiet(setup.patch_bashrc))
        self.assertEqual(bashrc.read_text(), first)

    def test_warns_about_exec_zsh_and_keeps_it(self):
        bashrc = self.home / ".bashrc"
        bashrc.write_text(OLD_LAUNCHER)
        out = self.quiet(setup.patch_bashrc)
        self.assertIn("~/.bashrc:3 runs `exec zsh`", out)
        self.assertIn("exec zsh", bashrc.read_text())


class LoginFileTest(TempHomeTest):
    def test_no_login_file_creates_bash_profile(self):
        self.quiet(setup.ensure_login_sources_bashrc)
        text = (self.home / ".bash_profile").read_text()
        self.assertTrue(setup.sources_bashrc(text))

    def test_debian_profile_is_left_alone(self):
        profile = self.home / ".profile"
        profile.write_text('if [ -f "$HOME/.bashrc" ]; then\n    . "$HOME/.bashrc"\nfi\n')
        before = profile.read_text()
        self.quiet(setup.ensure_login_sources_bashrc)
        self.assertEqual(profile.read_text(), before)
        self.assertFalse((self.home / ".bash_profile").exists())

    def test_only_first_existing_file_counts(self):
        # bash reads ~/.bash_profile and skips ~/.profile, so the fix must go
        # into ~/.bash_profile even though ~/.profile already sources ~/.bashrc.
        (self.home / ".bash_profile").write_text("export A=1\n")
        (self.home / ".profile").write_text(". ~/.bashrc\n")
        self.quiet(setup.ensure_login_sources_bashrc)
        self.assertTrue(setup.sources_bashrc((self.home / ".bash_profile").read_text()))


@unittest.skipUnless(hasattr(os, "geteuid"), "no uids on Windows")
class CheckUserTest(TempHomeTest):
    def check(self, euid, env=None):
        """Run check_user as uid euid; return its output, or raise SystemExit
        with the output stored in self.out."""
        self.out = io.StringIO()
        with mock.patch.object(os, "geteuid", return_value=euid), \
                mock.patch.dict(os.environ, env or {}), \
                contextlib.redirect_stdout(self.out):
            if not env:
                os.environ.pop("SUDO_USER", None)
            setup.check_user()
        return self.out.getvalue()

    def test_normal_user_passes(self):
        self.check(os.getuid())

    def test_root_is_refused(self):
        with self.assertRaises(SystemExit):
            self.check(0)

    def test_sudo_is_refused_with_hint(self):
        with self.assertRaises(SystemExit):
            self.check(0, {"SUDO_USER": "alice"})
        self.assertIn("Run it as alice without sudo", self.out.getvalue())

    def test_foreign_home_is_refused(self):
        with self.assertRaises(SystemExit):
            self.check(os.getuid() + 1)


class PackagesTest(unittest.TestCase):
    def test_every_tool_has_every_manager(self):
        for tool, pkgs in setup.PACKAGES.items():
            with self.subTest(tool=tool):
                self.assertEqual(set(pkgs), {"apt", "winget", "pkg"})

    def test_parse_candidate(self):
        self.assertEqual(setup.parse_candidate(
            "fzf:\n  Installed: (none)\n  Candidate: 0.60.3-1\n"), "0.60.3-1")
        self.assertIsNone(setup.parse_candidate(
            "starship:\n  Installed: (none)\n  Candidate: (none)\n"))
        self.assertIsNone(setup.parse_candidate(""))  # unknown package: no output

    def test_is_within(self):
        base = Path(tempfile.gettempdir()) / "x"
        self.assertTrue(setup.is_within(base / "bin" / "fzf", base))
        self.assertTrue(setup.is_within(base, base))
        self.assertFalse(setup.is_within(Path(tempfile.gettempdir()) / "xy", base))


class AptInstallTest(TempHomeTest):
    """apt_install with every system call mocked: no apt, no sudo, no network."""

    NAMES = {"fzf": "fzf", "starship": "starship"}

    def apt(self, installed=(), sudo=True, candidates=("fzf", "starship"), rc=0,
            answer=True, no_sudo=False):
        calls = []

        def fake_run(args, **_kw):
            calls.append(list(args))
            return types.SimpleNamespace(returncode=rc, stdout="")

        with mock.patch.object(setup, "dpkg_installed", lambda p: p in installed), \
                mock.patch.object(setup, "apt_candidate", lambda p: p in candidates), \
                mock.patch.object(setup, "have_sudo", lambda: sudo), \
                mock.patch.object(setup, "ask", lambda *_a, **_kw: answer), \
                mock.patch.object(setup, "NO_SUDO", no_sudo), \
                mock.patch.object(setup, "run", fake_run), \
                contextlib.redirect_stdout(io.StringIO()):
            return setup.apt_install(self.NAMES), calls

    def test_all_installed_runs_nothing(self):
        managed, calls = self.apt(installed=("fzf", "starship"))
        self.assertEqual(managed, {"fzf", "starship"})
        self.assertEqual(calls, [])

    def test_no_sudo_falls_back(self):
        managed, calls = self.apt(installed=("fzf",), sudo=False)
        self.assertEqual(managed, {"fzf"})
        self.assertEqual(calls, [])

    def test_declining_sudo_falls_back(self):
        # Both "n" at the prompt and --no-sudo: sudo is never called.
        for kw in ({"answer": False}, {"no_sudo": True}):
            with self.subTest(**kw):
                managed, calls = self.apt(installed=("fzf",), **kw)
                self.assertEqual(managed, {"fzf"})
                self.assertEqual(calls, [])

    def test_installs_only_what_apt_has(self):
        managed, calls = self.apt(candidates=("fzf",))  # Debian 12: no starship
        self.assertEqual(managed, {"fzf"})
        self.assertIn(["sudo", "apt-get", "install", "-y", "fzf"], calls)

    def test_failed_install_falls_back(self):
        managed, _ = self.apt(rc=100)
        self.assertEqual(managed, set())

    def test_sudo_is_locked_again_afterwards(self):
        # Success, failure and "nothing in apt" all end with `sudo -k`, so the
        # fallback installers can't reuse the cached password.
        for kw in ({}, {"rc": 100}, {"candidates": ()}):
            with self.subTest(**kw):
                _, calls = self.apt(**kw)
                self.assertEqual(calls[-1], ["sudo", "-k"])


class RemoveLocalCopyTest(TempHomeTest):
    def remove(self):
        with mock.patch.object(setup, "ask", return_value=True), \
                mock.patch.object(sys.stdin, "isatty", return_value=True):
            self.quiet(lambda: setup.offer_to_remove_local_copy("fzf"))

    def test_deletes_directory(self):
        (self.home / ".fzf" / "bin").mkdir(parents=True)
        self.remove()
        self.assertFalse((self.home / ".fzf").exists())

    @unittest.skipIf(sys.platform == "win32", "symlinks need admin on Windows")
    def test_symlink_removes_only_the_link(self):
        target = self.home / "dotfiles-fzf"
        target.mkdir()
        (target / "keep").touch()
        mode = target.stat().st_mode
        (self.home / ".fzf").symlink_to(target)
        self.remove()
        self.assertFalse((self.home / ".fzf").is_symlink())
        self.assertTrue((target / "keep").exists())
        self.assertEqual(target.stat().st_mode, mode)


class TemplatesTest(unittest.TestCase):
    def test_all_templates_exist(self):
        for name in setup.TEMPLATES:
            with self.subTest(name=name):
                self.assertTrue((setup.TEMPLATES_DIR / name).is_file())

    def test_starship_toml_parses(self):
        try:
            import tomllib  # Python 3.11+
        except ImportError:
            self.skipTest("no tomllib before Python 3.11")
        tomllib.loads(setup.template("starship.toml"))

    @unittest.skipUnless(shutil.which("bash"), "bash not on PATH")
    def test_bashrc_parses(self):
        result = subprocess.run(["bash", "-n"], input=setup.template("bashrc.bash"),
                                text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bashrc_attaches_ble_last(self):
        lines = setup.template("bashrc.bash").rstrip().splitlines()
        self.assertEqual(lines[-1], "[[ ! ${BLE_VERSION-} ]] || ble-attach")


if __name__ == "__main__":
    unittest.main()
