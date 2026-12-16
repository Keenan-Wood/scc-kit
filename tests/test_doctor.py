"""scc doctor: the platform line and install hints for each system (review L-2)."""
import os

import pytest

from scc_kit import doctor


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
    plat = doctor.platform_info(f, wsl=False)
    if doctor.sys.platform == "darwin" or doctor.os.name == "nt":
        pytest.skip("os-release is read on Linux and WSL only")
    assert (plat.kind, plat.manager, plat.label) == ("linux", manager, f"Linux: {label}")
    assert doctor.install_hint(plat, "ssh") == ssh_hint


def test_flock_is_needed_in_wsl_and_on_linux(tmp_path):
    """flock(1) locks scc-task's log rotation everywhere, and in WSL the keepalive too."""
    f = tmp_path / "os-release"
    f.write_text('PRETTY_NAME="Ubuntu 24.04 LTS"\nID=ubuntu\n')
    if doctor.sys.platform == "darwin" or doctor.os.name == "nt":
        pytest.skip("os-release is read on Linux and WSL only")
    wsl = doctor.platform_info(f, wsl=True)
    assert wsl.label == "WSL: Ubuntu 24.04 LTS" and "flock" in doctor.needed_tools(wsl)
    assert "flock" in doctor.needed_tools(doctor.platform_info(f, wsl=False))


def test_a_missing_os_release_still_gives_a_platform(tmp_path):
    plat = doctor.platform_info(tmp_path / "none", wsl=False)
    assert plat.kind in ("linux", "macos", "windows") and plat.label


@pytest.mark.skipif(os.name == "nt", reason="on Windows, doctor says to run the kit in WSL")
def test_the_doctor_prints_the_platform(proj, scc):
    out = scc(proj, "doctor", check=False).stdout
    assert "platform: " in out, out
    assert "flock found" in out or "flock not found" in out, out
