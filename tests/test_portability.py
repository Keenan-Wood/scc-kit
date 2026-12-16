"""The local engine on macOS's /bin/bash (3.2) and BSD tools: the paths the rest of the suite
doesn't reach (review of the macOS port, Appendix B, and its fallbacks for timeout(1) and
sha256sum). CI's macOS job runs them under the real thing.

Nothing reaches the SCC: the stub ssh and rsync answer every remote call, and the test Host is
192.0.2.1.
"""
import hashlib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .conftest import needs_linux
from .test_remote_commands import scc_run, stubbed, submit  # noqa: F401  (fixture)

ENGINE = Path(__file__).resolve().parent.parent / "src" / "scc_kit" / "data" / "engine"
LIB = ENGINE / "scc-lib.sh"

LIVE_SSH = r"""#!/bin/bash
printf '%s\n' "ssh $*" >> "$STUB_LOG"
if [[ $1 == -O ]]; then [[ $2 == check ]] && exit 0; exit 0; fi   # a master is running
if [[ ${!#} == true && -n ${STUB_HANG:-} ]]; then sleep 30; fi   # a master whose link died
if [[ ${!#} == "qstat -u \$USER" ]]; then exit 0; fi
exit 0
"""


def live_master(e, tmp_path):
    (tmp_path / "stubs" / "ssh").write_text(LIVE_SSH)
    return {**e, "SCC_SESSION_TIMEOUT": "2"}


@needs_linux
def test_a_healthy_session_is_kept(stubbed, tmp_path):  # noqa: F811
    """M-3: without timeout(1), every command closed a live session."""
    proj, e, log = stubbed
    e = live_master(e, tmp_path)
    r = scc_run(e, proj, "queue")
    out = r.stdout + r.stderr
    assert "not responding" not in out, out
    assert not any(" -O exit" in ln or " -O stop" in ln for ln in log.read_text().splitlines()), log.read_text()


@needs_linux
def test_a_dead_session_is_closed_in_time(stubbed, tmp_path):  # noqa: F811
    proj, e, log = stubbed
    e = {**live_master(e, tmp_path), "STUB_HANG": "1"}
    t = time.time()
    r = scc_run(e, proj, "queue")
    out = r.stdout + r.stderr
    assert time.time() - t < 15, "the session check waited for the hung ssh"
    assert "not responding" in out, out
    assert any(" -O exit" in ln for ln in log.read_text().splitlines()), log.read_text()


@needs_linux
def test_local_envs_and_mac_metadata_stay_home(stubbed):  # noqa: F811
    """M-7 (BSD find has no -printf: envs were uploaded), M-9 (.DS_Store, ._*), M-18 (wc pads)."""
    proj, e, log = stubbed
    (proj / "myenv" / "lib").mkdir(parents=True)
    (proj / "myenv" / "pyvenv.cfg").write_text("home = /usr/bin\n")
    (proj / "myenv" / "lib" / "big.so").write_bytes(b"x" * 300_000)
    (proj / "sub" / "env2" / "conda-meta").mkdir(parents=True)
    (proj / ".DS_Store").write_bytes(b"y" * 200_000)
    (proj / "src").mkdir(exist_ok=True)
    (proj / "src" / "._model.py").write_bytes(b"z" * 100_000)
    r = scc_run(e, proj, "preview", "jobs/hand.sh")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "not uploaded (local Python envs): myenv sub/env2" in out, out
    assert "couldn't search every folder" not in out, out
    for name in ("big.so", ".DS_Store", "._model.py"):
        assert name not in out, out
    assert " upload set: " in out and "  " not in out.split(" upload set: ", 1)[1].split(" files", 1)[0], out


@needs_linux
def test_the_env_key_is_the_lockfiles_sha256(stubbed):  # noqa: F811
    """M-4: sha256sum or shasum -a 256, the same key: an env built from one is found by the other."""
    proj, e, log = stubbed
    lock, pyver = b'version = 1\nrequires-python = ">=3.10"\n', b"3.12\n"
    (proj / "uv.lock").write_bytes(lock)
    (proj / ".python-version").write_bytes(pyver)
    r = scc_run(e, proj, "preview", "jobs/hand.sh")
    out = r.stdout + r.stderr
    m = re.search(r"uv\.lock -> \.envs/([0-9a-f]+) on the SCC", out)
    assert m, out
    assert m.group(1) == hashlib.sha256(lock + pyver).hexdigest()[:12]


def tools_only(bindir, *tools):
    """BINDIR holding only TOOLS (as links), for a PATH without the others (timeout, flock)."""
    bindir.mkdir(parents=True)
    for tool in tools:
        (bindir / tool).symlink_to(shutil.which(tool))
    return str(bindir)


def limited(tmp_path, snippet, with_timeout):
    """Run SNIPPET after sourcing scc-lib.sh, with or without timeout(1) on PATH."""
    bindir = tools_only(tmp_path / "bin", "sleep", "sh", *(["timeout"] if with_timeout else []))
    bash = shutil.which("bash")
    t = time.time()
    r = subprocess.run([bash, "-c", f'source "$1"; {snippet}', "_", str(LIB)], capture_output=True,
                       text=True, env={**os.environ, "PATH": bindir}, timeout=30)
    return r, time.time() - t


@needs_linux
def test_run_limited_stops_a_hung_command_quietly(tmp_path):
    """M-3: the watchdog used where timeout(1) is missing stops the command in time, gives a
    non-zero status, and leaves nothing in the caller's output (no "Terminated", no sleep
    holding the pipe open)."""
    for with_timeout in (False, True) if shutil.which("timeout") else (False,):   # (macOS: none)
        r, took = limited(tmp_path / str(with_timeout), 'run_limited 1 sleep 20; echo "rc=$?"', with_timeout)
        assert took < 8, (with_timeout, took)
        assert r.stderr == "" and re.fullmatch(r"rc=(\d+)\n", r.stdout), (with_timeout, r.stdout, r.stderr)
        assert r.stdout != "rc=0\n", with_timeout


@needs_linux
def test_run_limited_passes_a_quick_commands_status(tmp_path):
    r, took = limited(tmp_path, "run_limited 20 sh -c 'echo out; exit 3'; echo \"rc=$?\"", False)
    assert took < 5, "run_limited waited for its watchdog"
    assert r.stdout == "out\nrc=3\n" and r.stderr == "", (r.stdout, r.stderr)


@needs_linux
def test_a_submit_with_no_fetch_folders(stubbed):  # noqa: F811
    """fetch_dirs = [] is allowed: its empty array mustn't stop a submit under bash 3.2's set -u."""
    proj, e, log = stubbed
    r = scc_run(e, proj, "config", "set", "fetch_dirs", "")
    assert r.returncode == 0, r.stdout + r.stderr
    r = submit(e, proj, "jobs/hand.sh")
    assert r.returncode == 0 and "unbound variable" not in r.stderr, r.stdout + r.stderr


@needs_linux
def test_the_task_log_rotates_without_flock(tmp_path):
    """M-18: without flock(1) (macOS), a mkdir lock guards the rotation. A fresh lock is another
    task rotating: left alone. One over a minute old was left by a killed task: cleared, so the
    log still rotates."""
    bindir = tools_only(tmp_path / "bin", "date", "wc", "mv", "mkdir", "rmdir", "find", "tee")
    root = tmp_path / "p"
    (root / ".scc").mkdir(parents=True)
    log, lock, old = root / ".scc" / "tasks.log", root / ".scc" / "tasks.log.lockdir", root / ".scc" / "tasks.log.1"
    big = "x" * 1100000 + "\n"

    def task():
        r = subprocess.run([shutil.which("bash"), str(ENGINE / "scc-task"), "t", "--", "true"], capture_output=True,
                           text=True, env={"PATH": bindir, "SCC_ROOT": str(root)}, stdin=subprocess.DEVNULL, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr

    log.write_text(big)
    lock.mkdir()
    task()
    assert not old.exists() and lock.is_dir()
    then = time.time() - 120
    os.utime(lock, (then, then))
    task()
    assert old.read_text().startswith(big) and not lock.exists()
    assert log.read_text().startswith("\n=== ")


@needs_linux
def test_a_single_job_with_the_old_pinning_is_refused(stubbed):  # noqa: F811
    """1.3.0's generated scripts read SGE_TASK_ID as a number, which Grid Engine sets to
    "undefined" in a single job: such a script must be made again, not sent. Arrays are fine."""
    proj, e, log = stubbed
    old = 'CORES=$(python3 -c \'\no = (int(os.environ.get("SGE_TASK_ID", "1")) - 1)\n\')\n'
    base = "#!/bin/bash -l\n# SUMMARY: s\n#$ -P lab\n#$ -N one\n#$ -cwd\n#$ -j y\n#$ -l h_rt=01:00:00\n"
    (proj / "jobs" / "one.sh").write_text(base + "#$ -o logs/$JOB_NAME.$JOB_ID.log\n" + old + "echo hi\n")
    r = scc_run(e, proj, "preview", "jobs/one.sh")
    assert r.returncode != 0 and "make the script again with scc new" in r.stdout + r.stderr, r.stdout + r.stderr
    (proj / "jobs" / "many.sh").write_text(base + "#$ -t 1-2\n#$ -o logs/$JOB_NAME.$JOB_ID.$TASK_ID.log\n"
                                           + old + "echo hi\n")
    r = scc_run(e, proj, "preview", "jobs/many.sh")
    assert "make the script again" not in r.stdout + r.stderr, r.stdout + r.stderr
