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
[[ $1 == -O ]] && exit "${STUB_MASTER_RC:-1}"    # no ControlMaster (0: one is open)
last=${!#}
if [[ $last == "bash -s"* ]]; then               # a script on stdin (remote_bash): log it too
  body=$(cat)
  printf '%s\n%s\n%s\n' "--- stdin" "$body" "---" >> "$STUB_LOG"
  [[ $body == *"-iname"* && -n ${STUB_SECRETS:-} ]] && printf '%b' "$STUB_SECRETS"
  [[ $body == *"pquota -u"* && -n ${STUB_QUOTA:-} ]] && printf '%b' "$STUB_QUOTA"
  exit 0
fi
case $last in
  *scc-env*) echo "READY /projectnb/lab/me/proj/.envs/0123456789ab";;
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


def jobs_cmd(e, cwd, *args, input=""):
    return subprocess.run([sys.executable, "-m", "scc_kit.jobs", *args], cwd=cwd, env=e, input=input,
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
def test_the_scripts_own_v_settings_reach_qsub_with_the_kits(stubbed):
    """The kit passes its settings with qsub -v, and a command-line option may replace the script's
    own (as -hold_jid's does, E2-10): the script's -v settings go with the kit's. BU documents
    `-v COMPUTE_MODE=Default` for GPU jobs."""
    proj, e, log = stubbed
    (proj / "jobs" / "v.sh").write_text(HAND.replace("-N hand", "-N v\n#$ -v COMPUTE_MODE=Default\n#$ -v A=1,,B  # note"))
    r = scc_run(e, proj, "preview", "jobs/v.sh")
    assert r.returncode == 0 and " environment COMPUTE_MODE=Default A=1 B (-v," in r.stdout, r.stdout + r.stderr
    r = submit(e, proj, "jobs/v.sh")
    qsub = next(ln for ln in log.read_text().splitlines() if "qsub" in ln)
    words = shlex.split(qsub.split(" scc ", 1)[1])
    rd = "/projectnb/lab/me/proj"
    assert words[words.index("qsub"):] == [
        "qsub", "-v", f"COMPUTE_MODE=Default,A=1,B,SCC_KIT={rd}/.scc-kit/{__version__},SCC_RESUME_EXIT=3,"
                      "SCC_MAX_HRT=12:00:00", "jobs/v.sh"], r.stdout + r.stderr


@needs_linux
@pytest.mark.parametrize("line,says", [
    ("#$ -v X=$HOME", "-v 'X=$HOME': expected NAME=value with plain characters"),
    ('#$ -v "X=a b"', "-v '\"X=a': expected NAME=value"),
    ("#$ -v 1X=y", "-v '1X=y': expected NAME=value"),
    ("#$ -v SCC_ENV=/tmp/x", "-v SCC_ENV: names starting with SCC_ are the kit's own"),
    # the check for CUDA_VISIBLE_DEVICES assignments skips #$ lines: -v is checked here (review of 1.3.4)
    ("#$ -v CUDA_VISIBLE_DEVICES=0", "-v CUDA_VISIBLE_DEVICES: never set it"),
    ("#$ -v A=1,NSLOTS=4", "-v NSLOTS: the scheduler sets it"),
    # qsub's command line and `qstat -j` show -v values: no credentials there
    ("#$ -v VLLM_API_KEY=abc123", "-v VLLM_API_KEY: looks like a credential"),
    ("#$ -v hf_token=hf_x", "-v hf_token: looks like a credential"),
])
def test_v_settings_the_kit_cant_pass_on_are_refused(stubbed, line, says):
    proj, e, log = stubbed
    (proj / "jobs" / "v.sh").write_text(HAND.replace("-N hand", "-N v\n" + line))
    r = scc_run(e, proj, "preview", "jobs/v.sh")
    assert r.returncode != 0 and says in r.stdout, r.stdout + r.stderr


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
    assert "bash -s -- 7\n" in sent and 'qacct -j "$j"' in sent and "PWNED" not in sent, sent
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


# ---------------------------------------------------------------- 1.2.0
def remote_commands(log):
    """The command lines the stub ssh got (what the login shell reads), without -O checks."""
    out = []
    for ln in log.read_text().splitlines():
        if ln.startswith("ssh ") and " -O " not in ln and " scc " in ln:
            out.append(ln.split(" scc ", 1)[1])
    return out


@needs_linux
def test_remote_command_lines_read_the_same_in_any_login_shell(stubbed):
    """E2-5: sshd runs the command with the user's login shell; under tcsh, `VAR=value cmd`
    and bash loops fail. Anything more than plain commands goes to `bash -s` on stdin."""
    import re
    proj, e, log = stubbed
    (proj / "uv.lock").write_text("version = 1\n")
    (proj / "jobs" / "mods.sh").write_text(HAND.replace("-N hand", "-N mods").replace(
        "echo hi", "module load python3/3.12.4 # for numpy\nmodule load gcc && module load cuda/12.2\n"
                   "  module load -s openmpi\necho hi"))
    r = submit(e, proj, "jobs/mods.sh")
    assert "qsub" in log.read_text(), r.stdout + r.stderr
    assert jobs_cmd(e, proj, "register", "--id", "7", "--name", "x", "--script", "", "--hrt", "1:00:00").returncode == 0
    scc_run(e, proj, "queue")                                     # job 7 left: qacct through bash -s
    cmds = remote_commands(log)
    assert any(c.startswith("bash -s -- 7") for c in cmds), cmds
    env_call = next(c for c in cmds if "scc-env" in c)
    assert " env PY_ENV=" in env_call                             # env VAR=value cmd: any shell
    assert r"ENV_MODULES=python3/3.12.4\ gcc\ cuda/12.2\ openmpi " in env_call, env_call   # E2-14
    for c in cmds:
        for part in re.split(r"&&|\|\||[;|]", c):
            words = part.split()
            assert words and "=" not in words[0], (c, "VAR=value cmd")
        assert not re.search(r"\b(for|while|do|done)\b|\$\(|`|\$'|<<", c), c


@needs_linux
def test_fetch_reads_each_unfetched_jobs_remote_dir(stubbed):
    """E2-6: a job submitted before remote_dir changed is fetched from where it ran."""
    proj, e, log = stubbed
    for jid, rd in (("9", "/projectnb/lab/me/old"), ("10", "/projectnb/lab/x;id")):
        assert jobs_cmd(e, proj, "register", "--id", jid, "--name", "x", "--script", "", "--hrt", "1:00:00",
                        "--remote-dir", rd).returncode == 0
    assert jobs_cmd(e, proj, "update").returncode == 0           # both left the queue
    r = scc_run(e, proj, "fetch")
    sent = log.read_text()
    assert "scc:/projectnb/lab/me/old/results/" in sent and "scc:/projectnb/lab/me/proj/results/" in sent
    assert "x;id" not in sent and "isn't a plain path" in r.stdout + r.stderr


@needs_linux
def test_credentials_left_on_the_scc_are_reported_once(stubbed):
    """E2-11: files an older kit uploaded stay in remote_dir (uploads never delete)."""
    proj, e, log = stubbed
    r = submit({**e, "STUB_SECRETS": "./old/.env\\n./conf/key.pem\\n"}, proj, "jobs/hand.sh")
    out = r.stdout + r.stderr
    assert "look like credentials or keys" in out and "old/.env" in out, out
    assert (proj / ".scc" / "secrets-checked").read_text().strip() == __version__
    submit(e, proj, "jobs/hand.sh")
    assert log.read_text().count("-iname") == 1                  # once per kit version


@needs_linux
@pytest.mark.parametrize("ignore,include,ok", [("/data/\n", "", False), ("data/\n", "", False),
                                               ("/data/\n", "# SCC-INCLUDE: data/\n", True), ("", "", True)])
def test_companion_file_checked_against_the_real_upload_set(stubbed, ignore, include, ok):
    """E2-7: a tasks file whose folder .sccignore excludes isn't uploaded."""
    proj, e, log = stubbed
    (proj / "data").mkdir()
    (proj / "data" / "tasks.txt").write_text("echo a\n")
    (proj / ".sccignore").write_text(ignore)
    (proj / "jobs" / "arr.sh").write_text(HAND.replace("-N hand", "-N arr\n#$ -t 1-1\n#$ -tc 1").replace(
        "echo hi", include + "TASKS=data/tasks.txt\nCHUNK=1\necho hi"))
    r = scc_run(e, proj, "preview", "jobs/arr.sh")
    assert (r.returncode == 0) == ok, r.stdout + r.stderr
    assert ok or "data/tasks.txt isn't uploaded" in r.stdout


@needs_linux
@pytest.mark.parametrize("lines,ok,says", [
    ("#$ -t 5\n#$ -tc 1", True, "array 1 tasks"),                       # E2-15: -t N is an array of one
    ("#$ -t 08-09\n#$ -tc 1", True, "array 2 tasks"),                   # base 10, not octal
    ("#$ -t 1-10:0\n#$ -tc 1", False, "step is at least 1"),
    ("#$ -t 1-10\n#$ -tc 08", True, "at most 8 at once"),
    ("TASKS=${TASKS:-jobs/x.tasks}\n#$ -t 1-3\n#$ -tc 1", True, "uses a variable"),   # E2-8
])
def test_task_ranges_and_values_are_read_as_sge_does(stubbed, lines, ok, says):
    proj, e, log = stubbed
    (proj / "jobs" / "r.sh").write_text(HAND.replace("-N hand", "-N r").replace("echo hi", lines + "\necho hi")
                                        if lines.startswith("TASKS") else HAND.replace("-N hand", "-N r\n" + lines))
    r = scc_run(e, proj, "preview", "jobs/r.sh")
    assert (r.returncode == 0) == ok and says in r.stdout + r.stderr, r.stdout + r.stderr


@needs_linux
def test_an_overflowing_h_rt_is_refused(stubbed):
    proj, e, log = stubbed
    (proj / "jobs" / "h.sh").write_text(HAND.replace("h_rt=01:00:00", "h_rt=2562047788015216:00:00"))
    r = scc_run(e, proj, "preview", "jobs/h.sh")
    assert r.returncode != 0 and "can't read h_rt" in r.stdout, r.stdout


@needs_linux
def test_task_log_rotation_keeps_every_line(stubbed):
    """E2-12: truncating in place lost lines other tasks wrote meanwhile; a rename doesn't."""
    proj, e, log = stubbed
    (proj / ".scc").mkdir(exist_ok=True)
    big = "x" * 1100000 + "\nlast line of the old log\n"
    (proj / ".scc" / "tasks.log").write_text(big)
    r = scc_run(e, proj, "task", "t", "--", "status")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (proj / ".scc" / "tasks.log.1").read_text() == big
    assert "=== " in (proj / ".scc" / "tasks.log").read_text()


@needs_linux
def test_the_check_file_has_what_the_extension_reads(stubbed):
    """X2-9: .scc/submit-check.json, as --precheck writes it, against what the extension reads."""
    proj, e, log = stubbed
    assert scc_run(e, proj, "submit", "jobs/hand.sh", "--precheck").returncode == 0
    d = json.loads((proj / ".scc" / "submit-check.json").read_text())
    assert d["script"] == "jobs/hand.sh" and isinstance(d["at"], float) and d["to"] == "scc:/projectnb/lab/me/proj"
    assert isinstance(d["points"], list) and isinstance(d["warnings"], list) and d["digest"]


PQUOTA_ROOMY = "## pquota\\n/project/lab  200 6553600  1.00 10\\n/projectnb/lab  800 26214400  10.00 4000\\n"
PQUOTA_FULL = "## pquota\\n/projectnb/lab  800 26214400  800.00 4000\\n"


def check_json(proj):
    return json.loads((proj / ".scc" / "submit-check.json").read_text(encoding="utf-8"))


@needs_linux
def test_the_quota_is_checked_before_the_confirmation(stubbed):
    """Without an SCC session at the check, submit checks the quota once logged in (--yes),
    for the project space holding remote_dir, before anything is uploaded."""
    proj, e, log = stubbed
    (proj / "jobs" / "hand.sh").write_text(HAND.replace("# SUMMARY", "# SCC-RESULTS: 2G  # a test\n# SUMMARY"))
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--precheck")
    assert r.returncode == 0, r.stdout + r.stderr
    assert " results expected: ~2.0 GB on the SCC (SCC-RESULTS)" in r.stdout
    d = check_json(proj)
    assert d["quota"] is False and any(pt.startswith("quota: checked once you confirm") for pt in d["points"]), d
    assert any(pt.startswith("results expected") for pt in d["points"]), d
    assert "pquota" not in log.read_text() if log.exists() else True        # no SCC contact at the check
    r = scc_run({**e, "STUB_QUOTA": PQUOTA_ROOMY}, proj, "submit", "jobs/hand.sh", "--yes")
    assert " quota: /projectnb/lab: 790.0 GB free of 800.0 GB; this job: up to " in r.stdout, r.stdout + r.stderr
    assert "+ ~2.0 GB results" in r.stdout
    text = log.read_text()
    assert text.index("pquota -u") < text.index("mkdir -p")                  # before anything is made
    assert "ssh -o ServerAliveInterval=60 -o ServerAliveCountMax=3 -o ConnectTimeout=20 scc bash -s -- " \
           "/projectnb/lab/me/proj lab" in text


@needs_linux
def test_a_job_that_may_not_fit_is_asked_about_again(stubbed):
    """Confirmed in VS Code before the quota was known: in the submit's terminal it asks again,
    and without an answer nothing is uploaded."""
    proj, e, log = stubbed
    assert scc_run(e, proj, "submit", "jobs/hand.sh", "--precheck").returncode == 0
    r = subprocess.run([sys.executable, "-m", "scc_kit", "submit", "jobs/hand.sh", "--yes"], cwd=proj,
                       env={**e, "STUB_QUOTA": PQUOTA_FULL}, capture_output=True, text=True,
                       encoding="utf-8", start_new_session=True)     # no terminal to answer from
    assert r.returncode != 0 and "not submitted: free space in /projectnb/lab/me/proj first" in r.stderr, \
        r.stdout + r.stderr
    assert "! quota: this job's upload" in r.stdout and "0 B free of 800.0 GB" in r.stdout
    text = log.read_text()
    assert "qsub" not in text and "mkdir -p" not in text and not any(
        ln.startswith("rsync") for ln in text.splitlines())


@needs_linux
def test_with_a_session_open_the_check_shows_the_quota(stubbed):
    """With an SCC session open, the check itself shows the quota (through that session, never
    a login), the picker lists the warning, and --yes doesn't ask again."""
    proj, e, log = stubbed
    e = {**e, "STUB_MASTER_RC": "0", "STUB_QUOTA": PQUOTA_FULL}
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--precheck")
    assert r.returncode == 0, r.stdout + r.stderr
    d = check_json(proj)
    assert d["quota"] is True
    assert any(w.startswith("quota: this job's upload") for w in d["warnings"]), d
    assert any(pt.startswith("quota: /projectnb/lab: 0 B free") for pt in d["points"]), d
    first = [ln for ln in log.read_text().splitlines() if ln.startswith("ssh ") and "bash -s" in ln]
    assert first and all("BatchMode=yes" in ln for ln in first), first
    r = scc_run(e, proj, "submit", "jobs/hand.sh", "--yes")
    assert "couldn't read the job ID" in r.stdout + r.stderr, r.stdout + r.stderr    # submitted (stub qsub)
    assert log.read_text().count("pquota -u") == 1
