"""VS Code: installing the extension (from WSL too), checking it, and the user's keybindings.

Nothing here reaches the real VS Code or reads the real keybindings.json: VS Code's `code` command
is faked (a stand-in subprocess.run, or a script named by SCC_CODE), and the keybindings file is a
scratch one (SCC_VSCODE_KEYBINDINGS, set for every test in conftest).
"""
import subprocess
import types
from pathlib import Path

import pytest

from scc_kit import __version__, vsix

from .conftest import needs_linux

CODE = ["cmd.exe", "/d", "/c", "code"]                 # Windows VS Code, as code_cmd() gives it in WSL
WIN_TEMP = "C:\\Users\\me\\AppData\\Local\\Temp"


class FakeWindows:
    """subprocess.run for vsix in WSL: cmd.exe, wslpath and VS Code's code command."""

    def __init__(self, tmp_path, temp=WIN_TEMP, install_rc=0, listed=__version__):
        self.temp, self.install_rc, self.listed = temp, install_rc, listed
        self.unix_temp = tmp_path / "wintemp"
        self.unix_temp.mkdir()
        self.installed_from = None
        self.copy_existed = False

    def __call__(self, argv, **kw):
        out, rc = "", 0
        if argv[:4] == ["cmd.exe", "/d", "/u", "/c"] and argv[4].startswith("echo %"):
            assert not kw.get("text")                              # bytes: cmd.exe /u writes UTF-16
            return subprocess.CompletedProcess(argv, 0, (self.temp + "\r\n").encode("utf-16-le"), b"")
        elif argv[:2] == ["wslpath", "-u"]:
            assert argv[2] == self.temp
            out = str(self.unix_temp) + "\n"
        elif argv[:2] == ["wslpath", "-w"]:
            rel = Path(argv[2]).relative_to(self.unix_temp)
            out = self.temp + "\\" + "\\".join(rel.parts) + "\n"
        elif argv[:len(CODE)] == CODE and argv[len(CODE)] == "--install-extension":
            self.installed_from = argv[len(CODE) + 1]
            rel = self.installed_from[len(self.temp) + 1:].split("\\")
            self.copy_existed = self.unix_temp.joinpath(*rel).is_file()
            rc = self.install_rc
            out = "Extension 'scc-jobs.vsix' was successfully installed." if rc == 0 else ""
            err = "Error [ERR_UNC_HOST_NOT_ALLOWED]: UNC host 'wsl.localhost' access is not allowed" if rc else ""
            return subprocess.CompletedProcess(argv, rc, out, err)
        elif argv[:len(CODE)] == CODE and argv[len(CODE)] == "--list-extensions":
            out = f"local.scc-status@{self.listed}\n" if self.listed else ""
        else:
            raise AssertionError(f"unexpected command {argv}")
        return subprocess.CompletedProcess(argv, rc, out, "")


@pytest.fixture
def wsl(tmp_path, monkeypatch):
    vsixfile = tmp_path / "pkg" / "scc-jobs.vsix"
    vsixfile.parent.mkdir()
    vsixfile.write_bytes(b"PK fake vsix")
    monkeypatch.setattr(vsix, "in_wsl", lambda: True)
    monkeypatch.setattr(vsix, "vsix_file", lambda: vsixfile)

    def use(fake):                                        # vsix's own subprocess only
        monkeypatch.setattr(vsix, "subprocess", types.SimpleNamespace(
            run=fake, CompletedProcess=subprocess.CompletedProcess, SubprocessError=subprocess.SubprocessError,
            CalledProcessError=subprocess.CalledProcessError, TimeoutExpired=subprocess.TimeoutExpired))
        return fake
    return use


def test_from_wsl_the_extension_installs_from_a_windows_folder(wsl, tmp_path):
    """VS Code's code command refuses \\\\wsl.localhost\\... paths (ERR_UNC_HOST_NOT_ALLOWED) from a plain WSL
    terminal: the vsix goes through a private folder in Windows' %TEMP%, removed afterwards."""
    fake = wsl(FakeWindows(tmp_path))
    ok, msg = vsix.install(CODE)
    assert ok, msg
    assert not fake.installed_from.startswith("\\\\")
    assert fake.installed_from.startswith(WIN_TEMP + "\\scc-kit-vsix.") and fake.copy_existed
    assert list(fake.unix_temp.iterdir()) == []                     # the folder is gone


def test_a_windows_user_name_beyond_ascii_survives(wsl, tmp_path):
    """cmd.exe writes to a pipe in the console's code page unless /u (UTF-16): Jörg would break."""
    temp = "C:\\Users\\Jörg Müller\\AppData\\Local\\Temp"
    fake = wsl(FakeWindows(tmp_path, temp=temp))
    ok, msg = vsix.install(CODE)
    assert ok, msg
    assert fake.installed_from.startswith(temp + "\\scc-kit-vsix.") and fake.copy_existed


def test_a_refused_install_says_why_and_how_to_do_it_by_hand(wsl, tmp_path):
    fake = wsl(FakeWindows(tmp_path, install_rc=1))
    ok, msg = vsix.install(CODE)
    assert not ok and "ERR_UNC_HOST_NOT_ALLOWED" in msg and "Install from VSIX" in msg, msg
    assert list(fake.unix_temp.iterdir()) == []                     # removed after a failure too


def test_no_windows_temp_folder_fails_clearly(wsl, tmp_path):
    fake = wsl(FakeWindows(tmp_path, temp="%TEMP%"))
    ok, msg = vsix.install(CODE)
    assert not ok and "%TEMP%" in msg and "Install from VSIX" in msg, msg
    assert fake.installed_from is None


def test_an_install_counts_only_when_vs_code_lists_it(wsl, tmp_path):
    """The code command can exit 0 and leave the old extension: the listed version decides."""
    wsl(FakeWindows(tmp_path, listed="0.4.0"))
    ok, msg = vsix.install(CODE)
    assert not ok and "reported success" in msg and "0.4.0" in msg and "Install from VSIX" in msg, msg


def fake_code(tmp_path, listed=""):
    """A `code` command for SCC_CODE: lists LISTED, refuses every install."""
    f = tmp_path / "fakecode" / "code"
    f.parent.mkdir()
    f.write_text("#!/bin/sh\ncase \"$1\" in\n"
                 f"  --list-extensions) printf '%s\\n' '{listed}';;\n"
                 "  --install-extension) echo \"Error [ERR_FAKE]: refused\" >&2; exit 1;;\nesac\n")
    f.chmod(0o755)
    return str(f)


@needs_linux
def test_doctor_counts_an_old_extension_as_a_problem(proj, env, tmp_path):
    """0.4.0, the old kit's extension, has none of the kit's commands: a ✗, and exit 1."""
    from .conftest import run_scc
    r = run_scc({**env, "SCC_CODE": fake_code(tmp_path, "local.scc-status@0.4.0")}, proj, "doctor", check=False)
    assert r.returncode == 1 and "✗ extension SCC Jobs 0.4.0 is older than the kit" in r.stdout, r.stdout
    assert "Install from VSIX" in r.stdout


@needs_linux
def test_doctor_warns_about_a_missing_extension_and_counts_warnings(proj, env, tmp_path):
    from .conftest import run_scc
    r = run_scc({**env, "SCC_CODE": fake_code(tmp_path)}, proj, "doctor", check=False)
    out = r.stdout
    assert "! extension SCC Jobs not installed" in out, out
    last = out.strip().splitlines()[-1]
    assert last != "all good" and "warning(s) (marked !)" in last, last


KEYBINDINGS = """// Place your key bindings in this file (see https://code.visualstudio.com/docs)
[
  { "key": "ctrl+alt+s", "command": "workbench.action.tasks.runTask", "args": "SCC: submit this job script" },
  /* the old kit's queue */
  { "key": "ctrl+alt+q", "command": "workbench.action.tasks.runTask", "args": { "task": "SCC: my queue", }, },
  { "key": "ctrl+alt+b", "command": "workbench.action.tasks.runTask", "args": "build // not a comment, ]" },
  { "key": "ctrl+alt+w", "command": "scc.watch" },
]
"""


def test_old_task_keybindings_are_found_in_jsonc(tmp_path):
    f = tmp_path / "keybindings.json"
    f.write_text(KEYBINDINGS)
    assert vsix.old_task_keybindings(f) == [("ctrl+alt+s", "SCC: submit this job script"),
                                            ("ctrl+alt+q", "SCC: my queue")]
    assert vsix.jsonc('{"tasks": [1, // last\n]}') == {"tasks": [1]}    # a comma before a comment
    assert vsix.jsonc('{"a": 1, /* c */ }') == {"a": 1}
    f.write_text("[ { \"key\": ")                                     # malformed: skipped, no crash
    assert vsix.old_task_keybindings(f) == []
    assert vsix.old_task_keybindings(tmp_path / "missing.json") == []


@needs_linux
def test_doctor_names_old_keybindings_and_never_edits_them(proj, env, tmp_path):
    from .conftest import run_scc
    kb = Path(env["SCC_VSCODE_KEYBINDINGS"])
    kb.parent.mkdir(parents=True)
    kb.write_text(KEYBINDINGS)
    out = run_scc(env, proj, "doctor", check=False).stdout
    assert 'keybindings.json runs the old kit\'s tasks: ctrl+alt+s "SCC: submit this job script"' in out, out
    assert "override the extension's Ctrl+Alt+S" in out
    assert kb.read_text() == KEYBINDINGS


@needs_linux
def test_init_ends_with_a_failed_extension_install_and_still_exits_0(proj, env, tmp_path):
    """The project is set up either way; the extension's failure is the last line, where it's seen."""
    from .conftest import run_scc
    e = {**env, "SCC_CODE": fake_code(tmp_path, "local.scc-status@0.4.0")}
    r = run_scc(e, proj, "init", "--yes", "--extension", "yes", check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    last = r.stdout.strip().splitlines()[-1]
    assert last.startswith("✗ the VS Code extension wasn't installed (VS Code still has 0.4.0"), last
    assert "ERR_FAKE" in last and "Install from VSIX" in last


def test_migration_names_old_keybindings_and_never_edits_them(tmp_path, env):
    from .conftest import run_scc
    from .test_init import make_old_project
    kb = Path(env["SCC_VSCODE_KEYBINDINGS"])
    kb.parent.mkdir(parents=True)
    kb.write_text(KEYBINDINGS)
    p = make_old_project(tmp_path / "old")
    out = run_scc(env, p, "init", "--yes", "--extension", "no").stdout
    assert "! your VS Code keybindings.json runs the old kit's tasks" in out and "Ctrl+Alt+S" in out, out
    assert kb.read_text() == KEYBINDINGS


@needs_linux
def test_a_newer_extension_is_left_alone(proj, env, tmp_path):
    """Another WSL distribution's newer kit, say: doctor warns, scc init doesn't downgrade it."""
    from .conftest import run_scc
    e = {**env, "SCC_CODE": fake_code(tmp_path, "local.scc-status@99.0.0")}
    out = run_scc(e, proj, "doctor", check=False).stdout
    assert "! extension SCC Jobs 99.0.0 is newer than the kit" in out and "older than" not in out, out
    r = run_scc(e, proj, "init", "--yes", "--extension", "yes", check=False)
    assert r.returncode == 0 and "newer than this kit" in r.stdout and "ERR_FAKE" not in r.stdout, r.stdout
