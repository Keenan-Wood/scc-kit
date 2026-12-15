"""The SCC Python env: where it is built (envplan) and scc-env's login/build-job steps.

scc-env runs here against scratch projects with no dependencies (uv works offline) and
stand-ins for qsub, qstat, qdel and curl that record their arguments: nothing reaches
the SCC or the network.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scc_kit import envplan

from .conftest import needs_linux

SCC_ENV = Path(__file__).resolve().parent.parent / "src" / "scc_kit" / "data" / "engine" / "scc-env"
UV = shutil.which("uv") or str(Path(sys.executable).parent / "uv")
needs_uv = pytest.mark.skipif(not Path(UV).is_file(), reason="needs uv")

WHEEL_ONLY = """
version = 1
requires-python = ">=3.11"

[[package]]
name = "proj"
version = "0.1"
source = { virtual = "." }
dependencies = [{ name = "numpy" }, { name = "six" }]

[package.dev-dependencies]
dev = [{ name = "docopt" }]

[[package]]
name = "numpy"
version = "2.3.0"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://files.pythonhosted.org/numpy-2.3.0.tar.gz" }
wheels = [
    { url = "https://files.pythonhosted.org/numpy-2.3.0-cp312-cp312-macosx_14_0_arm64.whl" },
    { url = "https://files.pythonhosted.org/numpy-2.3.0-cp312-cp312-manylinux_2_28_x86_64.whl" },
]

[[package]]
name = "six"
version = "1.17.0"
source = { registry = "https://pypi.org/simple" }
wheels = [{ url = "https://files.pythonhosted.org/six-1.17.0-py2.py3-none-any.whl" }]

[[package]]
name = "docopt"
version = "0.6.2"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://files.pythonhosted.org/docopt-0.6.2.tar.gz" }
"""


def test_wheel_tags():
    fits = envplan.wheel_fits_scc
    assert fits("six-1.17.0-py2.py3-none-any.whl")
    assert fits("numpy-2.3.0-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl")
    assert fits("x-1-cp312-cp312-manylinux2010_x86_64.whl")
    assert not fits("x-1-cp312-cp312-manylinux_2_34_x86_64.whl")          # glibc newer than the SCC's
    assert not fits("x-1-cp312-cp312-manylinux_2_28_aarch64.whl")
    assert not fits("x-1-cp312-cp312-musllinux_1_2_x86_64.whl")
    assert not fits("x-1-cp312-cp312-win_amd64.whl")


def test_plan_wheels_only_ignores_dev_groups(tmp_path):
    (tmp_path / "uv.lock").write_text(WHEEL_ONLY)
    kind, summary = envplan.plan(tmp_path)
    assert kind == "login" and "prebuilt" in summary              # docopt is dev-only: not installed


def test_plan_compiles(tmp_path):
    lock = WHEEL_ONLY.replace('dependencies = [{ name = "numpy" }, { name = "six" }]',
                              'dependencies = [{ name = "numpy" }, { name = "docopt" }]')
    lock = lock.replace("manylinux_2_28_x86_64", "manylinux_2_34_x86_64")
    (tmp_path / "uv.lock").write_text(lock)
    kind, summary = envplan.plan(tmp_path)
    assert kind == "job" and "docopt, numpy" in summary


def test_plan_compiling_backend_and_no_lock(tmp_path):
    assert envplan.plan(tmp_path) == ("", "")
    (tmp_path / "uv.lock").write_text(WHEEL_ONLY)
    (tmp_path / "pyproject.toml").write_text('[build-system]\nrequires = ["maturin"]\nbuild-backend = "maturin"\n')
    kind, summary = envplan.plan(tmp_path)
    assert kind == "job" and "this project (maturin)" in summary


# ---------------------------------------------------------------- scc-env
STUB = """#!/bin/bash
echo "$(basename "$0") $*" >> "$STUB_LOG"
case $(basename "$0") in
  qsub) echo "${STUB_QSUB_ID:-4242}";;
  qstat) exit "${STUB_QSTAT_RC:-1}";;
esac
exit 0
"""


@pytest.fixture
def envproj(tmp_path):
    """A project with an offline uv.lock (no dependencies), stub scheduler tools, scc-env's env."""
    p = tmp_path / "proj"
    p.mkdir()
    (p / "pyproject.toml").write_text('[project]\nname = "proj"\nversion = "0.1"\nrequires-python = ">=3.8"\n'
                                      "dependencies = []\n")
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for tool in ("qsub", "qstat", "qdel", "curl"):
        (stubs / tool).write_text(STUB)
        (stubs / tool).chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "VIRTUAL_ENV", "SCC_"))}
    env.update(PATH=f"{stubs}:{Path(UV).parent}:/usr/bin:/bin", HOME=str(home), STUB_LOG=str(tmp_path / "calls"),
               SCC_ENV_PYTHON_PREFERENCE="only-system", PROJECT="lab", ENV_CORES="4", ENV_HRT="2:00:00",
               ENV_MODULES="python3 gcc/13.2.0")
    subprocess.run([UV, "lock", "-q"], cwd=p, env=env, check=True)
    return p, env


def run_env(p, env, *args, **extra):
    r = subprocess.run(["bash", str(SCC_ENV), *args], cwd=p, env={**env, **extra},
                       capture_output=True, text=True)
    last = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    return r, last


def calls(p):
    f = p.parent / "calls"
    return f.read_text().splitlines() if f.exists() else []


@needs_linux
@needs_uv
def test_login_install_then_reuse(envproj):
    p, env = envproj
    r, last = run_env(p, env)
    assert r.returncode == 0, r.stderr
    kind, path = last.split()
    assert kind == "READY" and Path(path, ".complete").is_file() and "installing prebuilt" in r.stderr
    r, last = run_env(p, env)
    assert last == f"READY {path}" and "reused" in r.stderr
    assert not any(c.startswith("qsub") for c in calls(p))


@needs_linux
@needs_uv
def test_build_job_submitted_waited_for_and_built(envproj):
    p, env = envproj
    r, last = run_env(p, env, ENV_PLAN="job")
    assert r.returncode == 0, r.stderr
    kind, jid, new, path = last.split()
    assert (kind, jid, new) == ("HOLD", "4242", "new") and not Path(path).exists()
    key = Path(path).name
    assert (p / ".envs" / f".building-{key}").read_text().strip() == "4242"
    qsub = [c for c in calls(p) if c.startswith("qsub")][0]
    for part in ("-P lab", f"-N scc_env_{key}", "-l h_rt=2:00:00", "-pe omp 4", "-cwd",
                 "ENV_MODULES=python3 gcc/13.2.0", f"SCC_ENV_KEY={key}", "-b y bash -l", "scc-env --build"):
        assert part in qsub, (part, qsub)
    # a second submit while the build job is queued waits for the same job
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSTAT_RC="0")
    assert last.split()[:3] == ["HOLD", "4242", "old"]
    assert len([c for c in calls(p) if c.startswith("qsub")]) == 1
    # the build job: loads the modules (here: a stand-in), checks the network, builds
    r = subprocess.run(["bash", "-c", f'module() {{ echo "module $*" >> "$STUB_LOG"; }}; export -f module; '
                        f'bash "{SCC_ENV}" --build'], cwd=p, env={**env, "SCC_ENV_KEY": key, "JOB_ID": "4242",
                                                                     "NSLOTS": "2"},
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert Path(path, ".complete").is_file() and not (p / ".envs" / f".building-{key}").exists()
    assert "module load python3" in calls(p) and "module load gcc/13.2.0" in calls(p)
    assert any(c.startswith("curl") and "pypi.org" in c for c in calls(p))
    r, last = run_env(p, env, ENV_PLAN="job")
    assert last == f"READY {path}"


@needs_linux
@needs_uv
def test_failed_build_holds_then_retries(envproj):
    p, env = envproj
    _, last = run_env(p, env, ENV_PLAN="job")
    key = Path(last.split()[3]).name
    (p / "uv.lock").write_text((p / "uv.lock").read_text() + "\n")      # the lock changed meanwhile
    r = subprocess.run(["bash", str(SCC_ENV), "--build"], cwd=p, env={**env, "SCC_ENV_KEY": key, "JOB_ID": "4242"},
                       capture_output=True, text=True)
    assert r.returncode == 100 and "uv.lock changed" in r.stderr     # exit 100: SGE error state, dependents held
    assert (p / ".envs" / f".failed-{key}").read_text().strip() == "4242"
    # the next submit (with that same lockfile again) removes the failed build job and starts another
    (p / "uv.lock").write_text((p / "uv.lock").read_text()[:-1])
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSUB_ID="4343")
    assert "qdel 4242" in calls(p) and last.split()[:3] == ["HOLD", "4343", "new"], r.stderr
    assert not (p / ".envs" / f".failed-{key}").exists()


@needs_linux
@needs_uv
def test_prune_keeps_envs_being_built(envproj):
    p, env = envproj
    envs = p / ".envs"
    (envs / "aaaaaaaaaaaa").mkdir(parents=True)                       # unfinished, a build job on it
    (envs / ".building-aaaaaaaaaaaa").write_text("77\n")
    (envs / "bbbbbbbbbbbb").mkdir()                                   # unfinished, abandoned
    r, _ = run_env(p, env)
    assert (envs / "aaaaaaaaaaaa").is_dir() and not (envs / "bbbbbbbbbbbb").exists(), r.stderr


@needs_linux
@needs_uv
def test_login_falls_back_to_a_build_job_when_something_compiles(envproj):
    """Even when the preview predicted wheels only, uv's --no-build refusal sends it to a job."""
    p, env = envproj
    lib = p.parent / "lib"
    lib.mkdir()
    (lib / "pyproject.toml").write_text('[project]\nname = "lib"\nversion = "0.1"\n'
                                        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n')
    (p / "pyproject.toml").write_text('[project]\nname = "proj"\nversion = "0.1"\nrequires-python = ">=3.8"\n'
                                      'dependencies = ["lib"]\n[tool.uv.sources]\nlib = { path = "../lib" }\n')
    subprocess.run([UV, "lock", "-q"], cwd=p, env={**env, "UV_OFFLINE": "1"}, check=True)
    r, last = run_env(p, env, ENV_PLAN="login", UV_OFFLINE="1")
    assert r.returncode == 0 and last.split()[:3] == ["HOLD", "4242", "new"], r.stderr
    assert "lib==0.1" in r.stderr and "needs compiling" in r.stderr
    assert not (p / ".envs" / Path(last.split()[3]).name).exists()
