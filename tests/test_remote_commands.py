"""The exact commands the engine sends to the SCC, captured by stub `ssh` and `rsync` on PATH.

Nothing here reaches the SCC: the stubs answer every remote call, and the test's SSH Host
block points at a documentation-only address (192.0.2.1, TEST-NET-1) in case a stub is missed.
"""
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from scc_kit import __version__, config

from .conftest import needs_linux

SSH_STUB = r"""#!/bin/bash
printf '%s\n' "ssh $*" >> "$STUB_LOG"
[[ $1 == -O ]] && exit 1                         # no ControlMaster: nothing to check
last=${!#}
case $last in
  *qsub*)
    if [[ -n ${STUB_QSUB_FAIL:-} ]]; then echo "Unable to run job: $STUB_QSUB_FAIL" >&2; exit 1; fi
    echo "submitted (stub: no job ID, so nothing is tracked)";;
  "qstat -u \$USER") printf '%b' "${STUB_QSTAT_OUT:-}";;
esac
exit 0
"""

RSYNC_STUB = r"""#!/bin/bash
remote=0
for a in "$@"; do [[ $a == scc:* ]] && remote=1; done
if (( remote )); then
  printf '%s\n' "rsync $*" >> "$STUB_LOG"
  last=${!#}
  if [[ $last == scc:* && -n ${STUB_REMOTE:-} ]]; then     # an upload: make it, into a local folder
    args=("${@:1:$#-1}")
    mkdir -p "$STUB_REMOTE${last#scc:}"
    exec "$REAL_RSYNC" "${args[@]}" "$STUB_REMOTE${last#scc:}"
  fi
  if [[ $last != scc:* && -n ${STUB_FETCH_RC:-} ]]; then   # a fetch that fails
    echo "rsync warning: stub failure" >&2; exit "$STUB_FETCH_RC"
  fi
  for a in "$@"; do
    for d in ${STUB_MISSING:-}; do
      if [[ $a == scc:*/$d/ ]]; then
        echo "rsync: [sender] change_dir \"${a#scc:}\" failed: No such file or directory (2)" >&2; exit 23
      fi
    done
  done
  exit 0
fi
exec "$REAL_RSYNC" "$@"
"""

HAND = """#!/bin/bash -l
# SUMMARY: hand-written test job
#$ -P lab
#$ -N hand
#$ -cwd
#$ -j y
#$ -l h_rt=01:00:00
#$ -o logs/$JOB_NAME.$JOB_ID.log
echo hi
"""


@pytest.fixture
def stubbed(proj, env, tmp_path):
    real_rsync = shutil.which("rsync")
    bindir = tmp_path / "stubs"
    bindir.mkdir()
    for name, body in (("ssh", SSH_STUB), ("rsync", RSYNC_STUB)):
        f = bindir / name
        f.write_text(body)
        f.chmod(f.stat().st_mode | stat.S_IXUSR)
    (Path(env["HOME"]) / ".ssh" / "config").write_text(
        "Host scc\n    HostName 192.0.2.1\n    Port 9\n    ConnectTimeout 1\n")
    log = tmp_path / "remote.log"
    e = {**env, "PATH": f"{bindir}:{os.environ['PATH']}", "STUB_LOG": str(log), "REAL_RSYNC": real_rsync}
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "hand.sh").write_text(HAND)
    return proj, e, log


def scc_run(e, cwd, *args):
    return subprocess.run([sys.executable, "-m", "scc_kit", *args], cwd=cwd, env=e,
                          capture_output=True, text=True, encoding="utf-8")


def submit(e, cwd, script):
    """A confirmed submit, as VS Code does it: the check (--precheck), then --yes."""
    r = scc_run(e, cwd, "submit", script, "--precheck")
    assert r.returncode == 0, r.stdout + r.stderr
    return scc_run(e, cwd, "submit", script, "--yes")


def jobs_cmd(e, cwd, *args):
    return subprocess.run([sys.executable, "-m", "scc_kit.jobs", *args], cwd=cwd, env=e,
                          capture_output=True, text=True, encoding="utf-8")


QSTAT_RUNNING = ("job-ID  prior   name       user         state submit/start at     queue      slots ja-task-ID\\n"
                 "-------------------------------------------------------------------------------------------\\n"
                 "    {id} 0.10000 hand       me           r     12/15/2026 10:00:00 a@scc-c01      1\\n")


@needs_linux
def test_submit_sends_quoted_safe_commands(stubbed):
    proj, e, log = stubbed
    r = submit(e, proj, "jobs/hand.sh")
    assert "couldn't read the job ID" in r.stdout + r.stderr, r.stdout + r.stderr
    lines = log.read_text().splitlines()
    rd = "/projectnb/lab/me/proj"
    mkdir = next(ln for ln in lines if "mkdir -p" in ln and "qsub" not in ln)
    assert mkdir.endswith(f"mkdir -p {rd} {rd}/.scc-kit/{__version__} {rd}/results {rd}/logs")   # E-9
    qsub = next(ln for ln in lines if "qsub" in ln)
    remote = qsub.split(" scc ", 1)[1]                  # the command the login node's shell runs
    words = shlex.split(remote)                         # what that shell makes of it
    assert words[words.index("qsub"):] == [
        "qsub", "-v", f"SCC_KIT={rd}/.scc-kit/{__version__},SCC_RESUME_EXIT=3,SCC_MAX_HRT=12:00:00",
        "jobs/hand.sh"]
    uploads = [ln for ln in lines if ln.startswith("rsync") and ln.rstrip().endswith((f"scc:{rd}/",
                                                                                  f"scc:{rd}/.scc-kit/{__version__}/"))]
    assert len(uploads) == 2 and all(" -azs " in ln and "--chmod=Dgo-w,Fgo-w" in ln for ln in uploads)   # S-3, E-7


@needs_linux
def test_engine_refuses_an_unsafe_remote_dir_before_any_ssh(stubbed):
    """Even if the CLI's check were bypassed, the engine stops before the first ssh (S-3)."""
    proj, e, log = stubbed
    code = ("import json, os; from pathlib import Path; from scc_kit import cli, config; "
            "p = cli.Project(Path('.').resolve(), config.load(Path('.').resolve())); "
            "print(json.dumps({**p.env, 'SCC_KIT_STAGE': str(cli.stage_dir())}))")
    eng = json.loads(subprocess.run([sys.executable, "-c", code], cwd=proj, env=e, capture_output=True,
                                    text=True, check=True).stdout)
    engine = Path(eng["SCC_ENGINE"]) / "scc-submit"
    for bad in ("/projectnb/lab/x;id>/tmp/p", "/projectnb/lab/$USER/p", "/projectnb/../restricted/x",
                "/projectnb/lab/a,b"):
        log.unlink(missing_ok=True)
        r = subprocess.run(["bash", str(engine), "--yes", "jobs/hand.sh"], cwd=proj,
                           env={**eng, "REMOTE_DIR": bad}, capture_output=True, text=True)
        assert r.returncode != 0 and "must be a plain path" in r.stderr, bad
        assert not log.exists() or "qsub" not in log.read_text(), bad
        assert not log.exists() or "mkdir" not in log.read_text(), bad


@needs_linux
def test_fetch_skips_a_folder_not_on_the_scc_yet(stubbed):
    proj, e, log = stubbed
    r = scc_run({**e, "STUB_MISSING": "results"}, proj, "fetch")
    assert r.returncode == 0 and "no results/ on the SCC yet" in r.stdout, r.stdout + r.stderr
    r = scc_run({**e, "STUB_MISSING": ""}, proj, "fetch")
    assert r.returncode == 0
    assert all(" -azs " in ln for ln in log.read_text().splitlines() if ln.startswith("rsync"))


@pytest.mark.parametrize("key,value,ok", [
    ("remote_dir", "/projectnb/lab/me/p", True),
    ("remote_dir", "/restricted/projectnb/lab/me/p/", True),
    ("remote_dir", "/projectnb/lab/x;id>/tmp/p", False),
    ("remote_dir", "/projectnb/lab/$USER/p", False),
    ("remote_dir", "/projectnb/lab/`id`", False),
    ("remote_dir", "/projectnb/../restricted/x", False),
    ("remote_dir", "/projectnb/lab//x", False),
    ("remote_dir", "/projectnb/lab/a,b", False),
    ("remote_dir", "/projectnb/lab/my project", False),
    ("fetch_dirs", ["results", "out/figs"], True),
    ("fetch_dirs", ["."], False),
    ("fetch_dirs", ["src/.."], False),
    ("fetch_dirs", ["my results"], False),
    ("fetch_dirs", ["*"], False),
    ("job.modules", ["python3/3.12.4", "cuda/12.2"], True),
    ("job.modules", ["python3; rm -rf ~"], False),
    ("polling.queue_sec", 30, True),
    ("polling.queue_sec", 10, False),
    ("host", "scc", True),                              # S2-5: an alias, never an ssh option
    ("host", "scc4r", True),
    ("host", "-oProxyCommand=x", False),
    ("host", "scc;id", False),
    ("resume_exit", 0, True),                           # D2-2: 0 (off) or 3..125
    ("resume_exit", 3, True),
    ("resume_exit", 125, True),
    ("resume_exit", 1, False),
    ("resume_exit", 137, False),
    ("resume_exit", 256, False),
])
def test_values_that_reach_shell_commands_are_checked(key, value, ok):
    assert (config.check(key, value) is None) == ok, config.check(key, value)


@needs_linux
def test_project_file_setting_personal_values_is_flagged(stubbed):
    """Review S-3b: a repository's scc.toml that sets host or limits is shown every time."""
    proj, e, log = stubbed
    (Path(e["HOME"]) / ".ssh" / "config").write_text(
        "Host scc\n    HostName 192.0.2.1\nHost work\n    HostName 192.0.2.2\n")
    toml = proj / "scc.toml"
    toml.write_text(toml.read_text() + '\nhost = "work"\n\n[limits]\nmax_tc = 99\n')
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--precheck")
    assert "set host = \"work\", limits.max_tc = 99" in r.stderr and "cloned repository" in r.stderr
    r = scc_run(e, proj, "doctor")
    assert "host, limits.max_tc" in r.stdout


@needs_linux
def test_upload_set_secrets_nested_results_and_permissions(stubbed, tmp_path):
    """E-4: only the top-level results/ is kept back; E-5: credentials in any case never go;
    E-7: uploads drop group/world write."""
    proj, e, log = stubbed
    files = {"src/pkg/results/model.py": True, "src/logs/parse.py": True, "results/out.npz": False,
             ".ENV": False, "conf/key.PEM": False, "credentials.json": False, ".kube/config": False,
             ".config/gcloud/adc.json": False, ".config/other/ok.toml": True, "id_ED25519": False,
             "keys/deploy.ppk": False, "data/table.csv": True, "Token.JSON": False,
             # E2-11: nested below another folder, and the names 1.1.0 missed
             "app/.streamlit/secrets.toml": False, "sub/.config/gcloud/application_default_credentials.json": False,
             ".npmrc": False, "conf/prod.env": False, "infra/terraform.tfvars": False,
             ".cache/huggingface/token": False, ".azure/accessTokens.json": False, "pip.conf": False,
             "app/settings.toml": True}
    for name in files:
        f = proj / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x\n")
    (proj / "data" / "table.csv").chmod(0o777)
    remote = tmp_path / "remote"
    r = submit({**e, "STUB_REMOTE": str(remote)}, proj, "jobs/hand.sh")
    up = remote / "projectnb" / "lab" / "me" / "proj"
    assert up.is_dir(), r.stdout + r.stderr
    for name, uploaded in files.items():
        assert (up / name).exists() == uploaded, name
    assert (up / "data" / "table.csv").stat().st_mode & 0o022 == 0
    # an SCC-INCLUDE of credentials is refused, whatever the case
    (proj / "jobs" / "inc.sh").write_text(HAND.replace("echo hi", "# SCC-INCLUDE: .ENV\necho hi"))
    r = scc_run(e, proj, "preview", "jobs/inc.sh")
    assert r.returncode != 0 and "looks like credentials" in r.stdout, r.stdout


@needs_linux
def test_a_confirmation_covers_only_what_was_checked(stubbed):
    """E-26: a script edited after its check (picker open) is refused; unchanged, it goes."""
    proj, e, log = stubbed
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--precheck")
    assert r.returncode == 0 and json.loads((proj / ".scc" / "submit-check.json").read_text())["digest"]
    (proj / "jobs" / "hand.sh").write_text(HAND.replace("echo hi", "echo changed"))
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--yes")
    assert r.returncode != 0 and "changed after it was checked" in r.stderr, r.stdout + r.stderr
    assert not log.exists() or "qsub" not in log.read_text()
    scc_run(e, proj, "submit", "jobs/hand.sh", "--precheck")
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--yes")
    assert "qsub" in log.read_text(), r.stdout + r.stderr
    assert not (proj / ".scc" / "submit-check.json").exists()             # used once
    assert "awk \"NR > 2 { print \\$1 }\" | sort -u" in log.read_text()   # E-25: jobs, not task lines


@needs_linux
def test_a_large_project_can_be_checked(stubbed):
    """E2-1: with more files than fit the pipe buffer, `sort | head` died of SIGPIPE under
    pipefail: exit 141 and no message."""
    proj, e, log = stubbed
    (proj / "data").mkdir()
    for i in range(3000):
        (proj / "data" / f"measurement_{'x' * 60}_{i:05d}.dat").write_text("x" * (i % 7 + 1))
    r = scc_run(e, proj, "preview", "jobs/hand.sh")
    assert r.returncode == 0 and "checks passed" in r.stdout, (r.returncode, r.stdout[-2000:], r.stderr)
    assert "upload set: 30" in r.stdout


@needs_linux
def test_job_ids_from_the_record_are_digits_only(stubbed):
    """E2-4: a crafted record key would have run a command on the login node (qacct loop)."""
    proj, e, log = stubbed
    assert jobs_cmd(e, proj, "register", "--id", "7", "--name", "hand", "--script", "jobs/hand.sh",
                    "--hrt", "1:00:00").returncode == 0
    r = jobs_cmd(e, proj, "register", "--id", "8; touch PWNED", "--script", "jobs/hand.sh")
    assert r.returncode == 2 and "expected digits" in r.stderr
    rec = proj / ".scc" / "jobs.json"
    st = json.loads(rec.read_text())
    bad = "1; do :; done; touch PWNED; for j in 2"
    st["jobs"][bad] = {**st["jobs"]["7"], "id": bad}
    rec.write_text(json.dumps(st))
    r = scc_run(e, proj, "queue")                       # job 7 left the queue: qacct, then fetch
    assert "can't be SCC jobs" in r.stderr, r.stdout + r.stderr
    sent = log.read_text()
    assert "for j in 7; do" in sent and "PWNED" not in sent, sent
    assert bad not in json.loads(rec.read_text())["jobs"]


@needs_linux
def test_an_unreadable_record_stops_a_submit_before_upload(stubbed):
    """D2-1: `jobs active` said 1 both for "no jobs" and "can't read", so the job went up and
    then couldn't be tracked."""
    proj, e, log = stubbed
    (proj / ".scc").mkdir(exist_ok=True)
    (proj / ".scc" / "jobs.json").write_text('{"jobs": {"1": ')
    assert jobs_cmd(e, proj, "active").returncode == 2
    for args in (["--precheck"], []):
        r = scc_run(e, proj, "submit", "jobs/hand.sh", *args)
        assert r.returncode != 0 and "job record (.scc/jobs.json) can't be read" in r.stderr, r.stdout + r.stderr
    assert not log.exists() or "qsub" not in log.read_text() and "rsync" not in log.read_text()


@needs_linux
def test_yes_needs_a_check_of_the_same_script(stubbed):
    """X2-14: --yes alone (a tasks.json entry, a typed command) skipped the check and the
    confirmation; a check of another script doesn't count either."""
    proj, e, log = stubbed
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--yes")
    assert r.returncode != 0 and "needs a check of jobs/hand.sh first" in r.stderr, r.stdout + r.stderr
    (proj / "jobs" / "other.sh").write_text(HAND.replace("-N hand", "-N other"))
    assert scc_run(e, proj, "submit", "jobs/other.sh", "--precheck").returncode == 0
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--yes")
    assert r.returncode != 0 and "the last check was of jobs/other.sh" in r.stderr, r.stderr
    assert not log.exists() or "qsub" not in log.read_text()


@needs_linux
def test_a_failing_qsub_says_so(stubbed):
    """E2-18: qsub's failure ended the script through set -e, with no 'job not submitted'."""
    proj, e, log = stubbed
    r = submit({**e, "STUB_QSUB_FAIL": 'Project "lab" is not valid'}, proj, "jobs/hand.sh")
    assert r.returncode != 0 and "qsub failed" in r.stderr and "job not submitted" in r.stderr, r.stderr
    assert "is not valid" in r.stdout + r.stderr
    assert not (proj / ".scc" / "submit-check.json").exists()


@needs_linux
def test_session_carries_on_after_a_failed_fetch(stubbed):
    """E2-6: a fetch that failed (a file open on Windows, a network blip) stopped `scc session`
    before the watcher was started again for the jobs still running."""
    proj, e, log = stubbed
    import fcntl
    for jid in ("100", "101"):
        assert jobs_cmd(e, proj, "register", "--id", jid, "--name", "hand", "--script", "jobs/hand.sh",
                        "--hrt", "1:00:00").returncode == 0
    lock = proj / ".scc" / "watch.lock"
    with open(lock, "a") as lk:                         # a watcher holds the lock: start says so
        fcntl.flock(lk, fcntl.LOCK_EX)
        r = scc_run({**e, "STUB_QSTAT_OUT": QSTAT_RUNNING.format(id=101), "STUB_FETCH_RC": "23"},
                    proj, "session")
    out = r.stdout + r.stderr
    assert "finished: 100" in out and "nothing fetched from results/" in out, out
    assert "couldn't catch up on the queue" in out and "watcher already running" in out, out
    assert r.returncode == 1


@needs_linux
def test_fetch_takes_files_that_vanished_as_fetched(stubbed):
    """E2-6: rsync's 24 (files vanished, e.g. a running pool's claims) isn't a failed fetch."""
    proj, e, log = stubbed
    r = scc_run({**e, "STUB_FETCH_RC": "24"}, proj, "fetch")
    assert r.returncode == 0 and "changed on the SCC while copying" in r.stdout, r.stdout + r.stderr
    r = scc_run({**e, "STUB_FETCH_RC": "23"}, proj, "fetch")
    assert r.returncode != 0 and "nothing fetched from results/ (rsync exit 23)" in r.stdout + r.stderr
