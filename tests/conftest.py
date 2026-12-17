"""Shared fixtures: a scratch project with its own user config, run through the real CLI."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"
LINUX = os.name != "nt" and shutil.which("bash") and shutil.which("rsync")
# Skipped on Windows Python, and on Linux outside CI when a tool is missing; never on Linux in
# CI: there a missing rsync must fail the run, not leave the engine untested behind green.
needs_linux = pytest.mark.skipif(not LINUX and (os.name == "nt" or not os.environ.get("CI")),
                                 reason="needs bash, rsync and fcntl (run the tests in WSL)")
# scc-env runs on the SCC, which is Linux: its tests run it here with GNU tools (flock, sha256sum,
# /proc/stat) from /usr/bin:/bin. Skipped on Windows and macOS; on Linux, as needs_linux.
needs_scc_linux = pytest.mark.skipif(sys.platform != "linux" or (not LINUX and not os.environ.get("CI")),
                                     reason="scc-env runs on the SCC (Linux): its tests need GNU tools")

MODEL = '''\
def run_case(phi, seed, out=None):
    """A sweep function: returns its arguments."""
    return {"phi": phi, "seed": seed, "out": out}


def boom(x):
    raise ValueError(f"bad x {x}")


def stopper():
    raise SystemExit(3)
'''


SSH_CONFIG = """\
Host scc
    HostName scc1.bu.edu
    User bu_me
    ControlMaster auto
    ControlPath ~/.ssh/cm-%r@%h-%p
    ControlPersist 10h
"""


@pytest.fixture
def env(tmp_path):
    # without SCC_* from your shell, nor the engine's names for settings (QUEUE_POLL_SEC, ...)
    from scc_kit import config
    engine_names = {k.env for k in config.KEYS.values() if k.env}
    e = {k: v for k, v in os.environ.items() if not k.startswith("SCC_") and k not in engine_names}
    e.update(PYTHONPATH=str(SRC), SCC_USER_CONFIG=str(tmp_path / "user" / "config.toml"),
             XDG_CACHE_HOME=str(tmp_path / "cache"), PYTHONIOENCODING="utf-8", HOME=str(tmp_path / "home"),
             SCC_SSH_G="0",      # never run ssh in tests (ssh -G would also read the real ~/.ssh/config)
             SCC_CODE="scc-tests-have-no-code",   # nor VS Code's code command (doctor, extension)
             SCC_VSCODE_KEYBINDINGS=str(tmp_path / "vscode" / "keybindings.json"),   # nor your keybindings
             SCC_WINDOWS_PROFILE=str(tmp_path / "winprofile"))    # nor your Windows profile (in WSL)
    (tmp_path / "home" / ".ssh").mkdir(parents=True)
    (tmp_path / "home" / ".ssh" / "config").write_text(SSH_CONFIG)
    return e


def run_scc(env, cwd, *args, input=None, check=True):
    r = subprocess.run([sys.executable, "-m", "scc_kit", *args], cwd=cwd, env=env, input=input,
                       capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode != 0:
        raise AssertionError(f"scc {' '.join(args)} -> {r.returncode}\n{r.stdout}\n{r.stderr}")
    return r


@pytest.fixture
def scc(env):
    def call(cwd, *args, **kw):
        return run_scc(env, cwd, *args, **kw)
    return call


@pytest.fixture
def proj(tmp_path, scc):
    """A project set up with `scc init` (project 'lab'), with src/model.py."""
    p = tmp_path / "proj"
    (p / "src").mkdir(parents=True)
    (p / "src" / "model.py").write_text(MODEL)
    scc(p, "init", "--yes", "--project", "lab", "--remote-dir", "/projectnb/lab/me/proj", "--extension", "no")
    return p
