"""The SCC Python env: where it is built (envplan) and scc-env's login/build-job steps.

scc-env runs here against scratch projects with no dependencies (uv works offline) and
stand-ins for qsub, qstat, qdel and curl that record their arguments: nothing reaches
the SCC or the network.
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scc_kit import envplan

from .conftest import needs_scc_linux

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


def test_wheel_python_tags():
    fits = envplan.wheel_fits_python
    assert fits("six-1.17.0-py2.py3-none-any.whl", (3, 10))
    assert fits("x-1-cp312-cp312-manylinux_2_28_x86_64.whl", (3, 12))
    assert not fits("x-1-cp312-cp312-manylinux_2_28_x86_64.whl", (3, 10))
    assert fits("x-1-cp38-abi3-manylinux_2_28_x86_64.whl", (3, 12))       # stable ABI: 3.8 and later
    assert not fits("x-1-cp313-abi3-manylinux_2_28_x86_64.whl", (3, 12))
    assert not fits("x-1-cp313-cp313t-manylinux_2_28_x86_64.whl", (3, 13))  # free-threaded build
    assert fits("x-1-cp312-cp312-manylinux_2_28_x86_64.whl", None)        # Python not pinned


def test_plan_follows_the_pinned_python(tmp_path):
    """R-7: numpy has only cp312 wheels; a project pinned to 3.10 would compile it."""
    (tmp_path / "uv.lock").write_text(WHEEL_ONLY)
    (tmp_path / ".python-version").write_text("3.12\n")
    assert envplan.plan(tmp_path)[0] == "login"
    (tmp_path / ".python-version").write_text("3.10.14\n")
    kind, summary = envplan.plan(tmp_path)
    assert kind == "job" and "numpy" in summary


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
  qstat)
    rc=${STUB_QSTAT_RC:-1}
    if (( rc == 0 )); then printf '%b' "${STUB_QSTAT_OUT:-}"
    elif (( rc == 1 )); then echo "Following jobs do not exist: ${!#}" >&2
    else echo "error: commlib error: got read error" >&2; fi
    exit "$rc";;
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
    for tool in ("qsub", "qstat", "qdel", "qalter", "curl"):
        (stubs / tool).write_text(STUB)
        (stubs / tool).chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "VIRTUAL_ENV", "SCC_"))}
    env.update(PATH=f"{stubs}:{Path(UV).parent}:/usr/bin:/bin", HOME=str(home), STUB_LOG=str(tmp_path / "calls"),
               SCC_ENV_PYTHON_PREFERENCE="only-system", PROJECT="lab", ENV_CORES="4", ENV_HRT="2:00:00",
               ENV_MODULES="python3 gcc/13.2.0", SCC_ENV_RETRY_S="0")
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


@needs_scc_linux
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


@needs_scc_linux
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


@needs_scc_linux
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
    # jobs 5001 and 5002 wait for the failed build: they move to the new one before it's deleted (E-17)
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSUB_ID="4343", STUB_QSTAT_RC="0",
                      STUB_QSTAT_OUT="job_number: 4242\\njid_successor_list: 5001,5002\\n")
    c = calls(p)
    assert last.split()[:3] == ["HOLD", "4343", "new"], r.stderr
    # each waiting job moves on its own, keeping its other holds (E2-10)
    assert c.index("qalter -hold_jid 4343 5001") < c.index("qdel 4242"), c
    assert c.index("qalter -hold_jid 4343 5002") < c.index("qdel 4242"), c
    assert "now wait for build job 4343" in r.stderr
    assert not (p / ".envs" / f".failed-{key}").exists()


def failed_build(p, env):
    """A lockfile whose build job 4242 failed: .failed-<key> holds its ID. Returns the key."""
    _, last = run_env(p, env, ENV_PLAN="job")
    key = Path(last.split()[3]).name
    (p / ".envs" / f".building-{key}").unlink()
    (p / ".envs" / f".failed-{key}").write_text("4242\n")
    return key


@needs_scc_linux
@needs_uv
def test_a_failed_build_that_is_gone_doesnt_block_its_lockfile(envproj):
    """E2-2: the failed build job was qdel'd (or cleaned up): qstat -j fails, and the retry
    must still go ahead, every time, instead of aborting with no message."""
    p, env = envproj
    key = failed_build(p, env)
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSTAT_RC="1", STUB_QSUB_ID="4343")
    assert r.returncode == 0 and last.split()[:3] == ["HOLD", "4343", "new"], r.stderr
    assert "qdel 4242" in calls(p) and not (p / ".envs" / f".failed-{key}").exists()


@needs_scc_linux
@needs_uv
def test_a_failed_retry_keeps_the_failed_build_on_record(envproj):
    """E2-3: when the retry fails too, the next submit still retires the failed build job and
    moves the jobs waiting on it, instead of forgetting them."""
    p, env = envproj
    key = failed_build(p, env)
    waiting = {"STUB_QSTAT_RC": "0", "STUB_QSTAT_OUT": "job_number: 4242\\njid_successor_list: 5001,5002\\n"}
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSUB_ID="Unable to run job: denied", **waiting)
    assert r.returncode == 1 and "qsub said: Unable to run job: denied" in r.stderr, r.stderr
    assert (p / ".envs" / f".failed-{key}").read_text().strip() == "4242"
    assert "qdel 4242" not in calls(p)
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSUB_ID="4343", **waiting)
    c = calls(p)
    assert last.split()[:3] == ["HOLD", "4343", "new"], r.stderr
    # each waiting job moves on its own, keeping its other holds (E2-10)
    assert c.index("qalter -hold_jid 4343 5001") < c.index("qdel 4242"), c
    assert c.index("qalter -hold_jid 4343 5002") < c.index("qdel 4242"), c
    assert not (p / ".envs" / f".failed-{key}").exists()


@needs_scc_linux
@needs_uv
def test_a_build_is_dead_only_when_the_scheduler_says_so(envproj):
    """E-16: a qstat that fails (scheduler busy) doesn't make a live build look finished."""
    p, env = envproj
    _, last = run_env(p, env, ENV_PLAN="job")
    env_dir = Path(last.split()[3])
    (env_dir / "partial").mkdir(parents=True, exist_ok=True)            # the build is writing here
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSTAT_RC="2", STUB_QSUB_ID="4343")
    assert last.split()[:3] == ["HOLD", "4242", "old"], r.stderr
    assert (env_dir / "partial").is_dir() and "couldn't ask the scheduler" in r.stderr
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSTAT_RC="1", STUB_QSUB_ID="4343")   # really gone
    assert last.split()[:3] == ["HOLD", "4343", "new"], r.stderr


@needs_scc_linux
@needs_uv
def test_prune_respects_use_and_run_times(envproj):
    """E-8: an env used by a submit is fresh; none is pruned sooner than MAX_HRT + a week; 0 = never."""
    p, env = envproj
    envs = p / ".envs"
    old = time.time() - 30 * 86400
    for k in ("cccccccccccc", "dddddddddddd"):
        (envs / k).mkdir(parents=True)
        (envs / k / ".complete").touch()
        os.utime(envs / k / ".complete", (old, old))
    r, last = run_env(p, env, ENV_PRUNE_DAYS="0")                        # never
    assert (envs / "cccccccccccc").is_dir(), r.stderr
    here = Path(last.split()[1])
    assert (here / ".last_used").is_file()                              # this submit counts as use
    r, _ = run_env(p, env, ENV_PRUNE_DAYS="1", MAX_HRT="720:00:00")     # 30 days + a week: kept
    assert (envs / "cccccccccccc").is_dir(), r.stderr
    r, _ = run_env(p, env, ENV_PRUNE_DAYS="1", MAX_HRT="12:00:00")      # 12 h + a week: pruned
    assert not (envs / "cccccccccccc").exists() and "unused for 7 days" in r.stderr, r.stderr
    assert here.is_dir()
    assert "uv's cache pruned" in r.stderr, r.stderr                    # E2-17: the space comes back


@needs_scc_linux
@needs_uv
def test_prune_keeps_envs_being_built(envproj):
    p, env = envproj
    envs = p / ".envs"
    (envs / "aaaaaaaaaaaa").mkdir(parents=True)                       # unfinished, a build job on it
    (envs / ".building-aaaaaaaaaaaa").write_text("77\n")
    (envs / "bbbbbbbbbbbb").mkdir()                                   # unfinished, abandoned
    r, _ = run_env(p, env)
    assert (envs / "aaaaaaaaaaaa").is_dir() and not (envs / "bbbbbbbbbbbb").exists(), r.stderr


@needs_scc_linux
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


@needs_scc_linux
@needs_uv
def test_moving_waiting_jobs_keeps_their_other_holds(envproj):
    """E2-10: qalter -hold_jid replaces the whole list; a job that also waits for job 777
    must keep waiting for it."""
    p, env = envproj
    failed_build(p, env)
    out = ("job_number: 4242\\njid_successor_list: 5001\\n"
           "jid_predecessor_list: 4242,777\\n")
    r, last = run_env(p, env, ENV_PLAN="job", STUB_QSUB_ID="4343", STUB_QSTAT_RC="0", STUB_QSTAT_OUT=out)
    assert "qalter -hold_jid 777,4343 5001" in calls(p), (calls(p), r.stderr)


@needs_scc_linux
@needs_uv
def test_a_failed_build_of_an_older_lockfile_is_reported(envproj):
    """E2-9: the lockfile changed while its build job waited; that build failed, and the job
    held on it can never start. The next submit says so; with nothing waiting, it cleans up."""
    p, env = envproj
    envs = p / ".envs"
    envs.mkdir(exist_ok=True)
    (envs / ".failed-0123456789ab").write_text("4100\n")
    r, _ = run_env(p, env, STUB_QSTAT_RC="0", STUB_QSTAT_OUT="job_number: 4100\\njid_successor_list: 5009\\n")
    assert "job(s) 5009 wait for env build job 4100" in r.stderr, r.stderr
    assert (envs / ".failed-0123456789ab").exists() and "qdel 4100" not in calls(p)
    r, _ = run_env(p, env, STUB_QSTAT_RC="0", STUB_QSTAT_OUT="job_number: 4100\\n")
    assert "qdel 4100" in calls(p) and not (envs / ".failed-0123456789ab").exists(), r.stderr
