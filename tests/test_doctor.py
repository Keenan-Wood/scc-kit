"""scc doctor: the platform line and install hints for each system (review L-2)."""
import os

import pytest

from scc_kit import doctor

from .conftest import needs_linux


@pytest.mark.parametrize("text,manager,label,ssh_hint", [
    ('PRETTY_NAME="Ubuntu 24.04.1 LTS"\nID=ubuntu\nID_LIKE=debian\n', "apt", "Ubuntu 24.04.1 LTS",
     "sudo apt install openssh-client"),
    ('PRETTY_NAME="Fedora Linux 43 (Workstation Edition)"\nID=fedora\n', "dnf", "Fedora Linux 43 (Workstation Edition)",
     "sudo dnf install openssh-clients"),
    ('NAME="Arch Linux"\nPRETTY_NAME="Arch Linux"\nID=arch\n', "pacman", "Arch Linux", "sudo pacman -S openssh"),
    ('PRETTY_NAME="openSUSE Tumbleweed"\nID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n', "zypper",
     "openSUSE Tumbleweed", "sudo zypper install openssh"),
    ('PRETTY_NAME="Rocky Linux 9.5"\nID="rocky"\nID_LIKE="rhel centos fedora"\n', "dnf", "Rocky Linux 9.5",
     "sudo dnf install openssh-clients"),
    ('PRETTY_NAME="Something Else"\nID=else\n', None, "Something Else", "install ssh with your system's package manager"),
])
def test_hints_follow_the_distribution(tmp_path, text, manager, label, ssh_hint):
    f = tmp_path / "os-release"
    f.write_text(text)
    plat = doctor.platform_info(f, wsl=False, system="linux")
    assert (plat.kind, plat.manager, plat.label) == ("linux", manager, f"Linux: {label}")
    assert doctor.install_hint(plat, "ssh") == ssh_hint


def test_flock_is_needed_only_in_wsl(tmp_path):
    """flock(1) serves the keepalive that holds WSL open for Windows-opened folders; scc-task
    uses it where it exists and a mkdir lock elsewhere (macOS). rsync is checked on its own."""
    f = tmp_path / "os-release"
    f.write_text('PRETTY_NAME="Ubuntu 24.04 LTS"\nID=ubuntu\n')
    wsl = doctor.platform_info(f, wsl=True, system="linux")
    assert wsl.label == "WSL: Ubuntu 24.04 LTS" and doctor.needed_tools(wsl) == ["ssh", "bash", "flock"]
    assert doctor.needed_tools(doctor.platform_info(f, wsl=False, system="linux")) == ["ssh", "bash"]
    mac = doctor.platform_info(system="darwin")
    assert mac.kind == "macos" and mac.manager == "brew" and mac.label.startswith("macOS ")
    assert doctor.needed_tools(mac) == ["ssh", "bash"] and doctor.install_hint(mac, "rsync") == "brew install rsync"
    assert doctor.platform_info(system="win32").kind == "windows"


def test_a_missing_os_release_still_gives_a_platform(tmp_path):
    plat = doctor.platform_info(tmp_path / "none", wsl=False)
    assert plat.kind in ("linux", "macos", "windows") and plat.label


@pytest.mark.skipif(os.name == "nt", reason="on Windows, doctor says to run the kit in WSL")
def test_the_doctor_prints_the_platform(proj, scc):
    out = scc(proj, "doctor", check=False).stdout
    assert "platform: " in out, out
    assert "bash found" in out and "rsync" in out, out


@needs_linux
def test_the_doctor_checks_the_rsync_the_engine_runs(proj, env, tmp_path):
    """M-5: the rsync line is the engine's own search: an old rsync chosen fails with the fix."""
    old = tmp_path / "old" / "rsync"
    old.parent.mkdir()
    old.write_text("#!/bin/sh\nprintf 'openrsync: protocol version 29\\nrsync version 2.6.9 compatible\\n'\n")
    old.chmod(0o755)
    from .conftest import run_scc
    out = run_scc({**env, "SCC_TOOLS_RSYNC": str(old)}, proj, "doctor", check=False).stdout
    assert "✗ tools.rsync is" in out and "openrsync" in out and "rsync 3 or later" in out, out
    out = run_scc(env, proj, "doctor", check=False).stdout
    assert "✓ rsync: rsync 3." in out and "bash found: GNU bash" in out, out


def test_vs_codes_own_code_command_on_macos(tmp_path, monkeypatch):
    """M-13: on macOS, `code` is on PATH only after VS Code's Shell Command; its own copy works."""
    from scc_kit import vsix
    code = tmp_path / "Visual Studio Code.app" / "code"
    code.parent.mkdir()
    code.write_text("#!/bin/sh\n")
    code.chmod(0o755)
    monkeypatch.delenv("SCC_CODE", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(vsix, "in_wsl", lambda: False)
    monkeypatch.setattr(vsix, "MAC_CODE", (str(tmp_path / "missing" / "code"), str(code)))
    if os.name != "nt":                                   # (os.access(X_OK) is True for any file on Windows)
        assert vsix.code_cmd(system="darwin") == [str(code)]
    assert vsix.code_cmd(system="linux") is None


@needs_linux
def test_the_doctor_never_runs_a_program_a_project_names(proj, env, tmp_path):
    """A cloned repository's scc.toml can't choose a program the kit runs, not even for doctor's
    rsync check: the setting is an error there, and isn't used."""
    marker = tmp_path / "ran"
    for value in ("bin/rsync", str(proj / "bin" / "rsync")):           # relative, then full
        (proj / "bin").mkdir(exist_ok=True)
        (proj / "bin" / "rsync").write_text(f"#!/bin/sh\ntouch '{marker}'\necho 'rsync  version 3.4.1'\n")
        (proj / "bin" / "rsync").chmod(0o755)
        text = (proj / "scc.toml").read_text().split("\n[tools]")[0]
        (proj / "scc.toml").write_text(text + f'\n[tools]\nrsync = "{value}"\n')
        from .conftest import run_scc
        out = run_scc(env, proj, "doctor", check=False).stdout
        assert "can be set only in your own settings" in out, out
        assert not marker.exists(), value
        from scc_kit import config
        assert config.load(proj, env)["tools.rsync"] == ""
