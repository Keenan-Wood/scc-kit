"""The worker pool (run as $SCC_KIT/scc_pool.py in jobs): claims, budgets, failures, stops."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from .conftest import needs_linux

POOL = Path(__file__).resolve().parent.parent / "src" / "scc_kit" / "pool.py"

UNITS = """\
# test units
any a sleep 1; echo one >> out/u1.txt
any a sleep 1; echo two >> out/u2.txt
cpu a sleep 1; echo three >> out/u3.txt
gpu a echo gpu-only
any fail echo failing; exit 7
any ckpt echo dl=$SCC_DEADLINE dev=$SCC_DEVICE; n=$(cat out/ck 2>/dev/null || echo 0); n=$((n+1)); echo $n > out/ck; [ $n -ge 2 ] || exit 3
any a sleep 1; echo four >> out/u4.txt
"""


def pool(cwd, *args, env=None, wait=True):
    cmd = [sys.executable, str(POOL), *args]
    e = {**os.environ, **(env or {})}
    if not wait:
        return subprocess.Popen(cmd, cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return subprocess.run(cmd, cwd=cwd, env=e, capture_output=True, text=True)


@pytest.fixture
def units(tmp_path):
    (tmp_path / "jobs").mkdir()
    (tmp_path / "out").mkdir()
    (tmp_path / "jobs" / "t.units").write_text(UNITS)
    return tmp_path


@needs_linux
def test_two_workers_share_the_queue(units):
    run = ["run", "--units", "jobs/t.units", "--device", "cpu", "--budget", "10", "--deadline", "0:30",
           "--est", "a=0.01 fail=0 ckpt=0"]
    w1 = pool(units, *run, env={"JOB_ID": "1"}, wait=False)
    time.sleep(0.3)
    w2 = pool(units, *run, env={"JOB_ID": "1"}, wait=False)
    out1, out2 = w1.communicate(timeout=60)[0], w2.communicate(timeout=60)[0]
    codes = sorted([w1.returncode, w2.returncode])
    for n in (1, 2, 3, 4):
        assert len((units / "out" / f"u{n}.txt").read_text().splitlines()) == 1     # each exactly once
    both = out1 + out2
    assert both.count("=== exit 7") == 2                    # retried by the other worker, then failed out
    assert "dl=" in both and "dev=cpu" in both
    # the worker that saw the unit fail out exits 1 (failed, not ok); the other 0, 1 or 3 (stopped)
    assert 1 in codes and set(codes) <= {0, 1, 3}
    assert "1 unit(s) failed out" in both
    st = pool(units, "status", "--units", "jobs/t.units").stdout
    assert "4 done, 0 claimed, 1 failed out, 2 to do (1 part-done)" in st      # gpu-only + the stopped one
    # a resubmit (another job) finishes the stopped unit; the failed-out unit still fails the task
    r = pool(units, *run, env={"JOB_ID": "2"})
    assert (units / "out" / "ck").read_text().strip() == "2"
    assert r.returncode == 1 and "1 unit(s) failed out" in r.stdout


@needs_linux
def test_worker_exit_status(tmp_path):
    (tmp_path / "jobs").mkdir()
    run = ["run", "--device", "cpu", "--budget", "5", "--est", "run=0"]
    # every unit fails: the task must not look ok (review D-1)
    (tmp_path / "jobs" / "f.units").write_text("any run false # a\nany run exit 7 # b\n")
    r = pool(tmp_path, *run, "--units", "jobs/f.units")
    assert r.returncode == 1 and "2 unit(s) failed" in r.stdout and "no unit left" not in r.stdout
    # one failure that may still be retried, but nothing finished: still failed
    (tmp_path / "jobs" / "g.units").write_text("any run false # a\n")
    r = pool(tmp_path, *run, "--units", "jobs/g.units", "--attempts", "5")
    assert r.returncode == 1 and "1 unit(s) failed" in r.stdout
    # all good: 0
    (tmp_path / "jobs" / "ok.units").write_text("any run true # a\nany run true # b\n")
    r = pool(tmp_path, *run, "--units", "jobs/ok.units")
    assert r.returncode == 0 and "(no unit left)" in r.stdout
    # a stop wins over nothing failing: resume_exit
    (tmp_path / "jobs" / "s.units").write_text("any run exit 3 # a\n")
    r = pool(tmp_path, *run, "--units", "jobs/s.units")
    assert r.returncode == 3


def test_release_checks_its_key(tmp_path):
    claims = tmp_path / "results" / ".pool" / "u"
    (claims / "keepme").mkdir(parents=True)
    (claims / "case_1").mkdir()
    for bad in ("", ".", "..", "../..", "a/b"):
        r = pool(tmp_path, "release", "results/.pool/u", bad)
        assert r.returncode == 2, bad                       # an unset $CASE can't delete every claim
    assert (claims / "keepme").is_dir()
    assert pool(tmp_path, "release", "results/.pool/u", "case_1").returncode == 0
    assert not (claims / "case_1").exists() and (claims / "keepme").is_dir()
    assert pool(tmp_path, "release", "results/.pool/u", "never_held").returncode == 0


@needs_linux
def test_budget_and_stale_claims(units):
    (units / "jobs" / "b.units").write_text("any slow sleep 1\nany slow sleep 1 # b\n")
    r = pool(units, "run", "--units", "jobs/b.units", "--device", "cpu", "--budget", "0.4", "--est", "slow=0.5")
    assert "2 of 2 units not done (budget)" in r.stdout
    stale = units / "results" / ".pool" / "b" / "sleep-1"
    stale.mkdir(parents=True)
    os.utime(stale, (time.time() - 2 * 86400,) * 2)
    r = pool(units, "run", "--units", "jobs/b.units", "--device", "cpu", "--budget", "5", "--est", "slow=0.01")
    assert "stale claim released" in r.stdout and "0 of 2 units not done" in r.stdout


@needs_linux
def test_claim_is_exclusive(tmp_path):
    procs = [pool(tmp_path, "claim", "claims", "rep_0007", wait=False) for _ in range(8)]
    codes = [p.wait(timeout=30) for p in procs]
    assert codes.count(0) == 1 and codes.count(1) == 7
    assert pool(tmp_path, "release", "claims", "rep_0007").returncode == 0
    assert pool(tmp_path, "claim", "claims", "rep_0007").returncode == 0
    assert pool(tmp_path, "claim", "claims", "bad/key").returncode == 2


def test_check_units(tmp_path):
    (tmp_path / "u.units").write_text("cpu a echo 1\nfoo a echo 2\ncpu a echo 1\n")
    r = pool(tmp_path, "check", "--units", "u.units")
    assert r.returncode == 1 and "'where' must be cpu, gpu or any" in r.stdout and "same claim name" in r.stdout


def test_settings_from_environment(units):
    r = pool(units, "run", "--units", "jobs/t.units", "--device", "cpu", "--budget", "1", "--kinds", "nothing",
             env={"SCC_RESUME_EXIT": "0", "SCC_MAX_HRT": "1:00:00"})
    assert r.returncode == 0 and "0 units" in r.stdout


def test_claim_owned_by_owner_json_not_mkdir(tmp_path):
    """D-12: a folder that exists without owner.json (NFS retransmit, or a worker that died
    between mkdir and writing it) is claimed by whoever creates owner.json first."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("pool_mod", POOL)
    pool_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pool_mod)
    claims = tmp_path / "claims"
    (claims / "case_1").mkdir(parents=True)                 # mkdir happened, owner.json didn't
    assert pool_mod.claim(claims, "case_1") is True
    assert pool_mod.claim(claims, "case_1") is False        # now owned


@needs_linux
def test_one_failed_unit_fails_one_task(tmp_path):
    """D2-3: one unit failing out made every later worker exit 1, so the job read "1 ok, 3
    failed" for one bad unit. Only the worker whose attempt failed it out exits 1 now."""
    (tmp_path / "jobs").mkdir()
    (tmp_path / "jobs" / "u.units").write_text("any run true # a\nany run true # b\nany run false # bad\n")
    run = ["run", "--units", "jobs/u.units", "--device", "cpu", "--budget", "1:00", "--est", "run=0"]
    codes = [pool(tmp_path, *run, env={"JOB_ID": "100", "SGE_TASK_ID": str(w)}).returncode for w in (1, 2, 3, 4)]
    assert codes == [0, 1, 0, 0], codes
    st = pool(tmp_path, "status", "--units", "jobs/u.units").stdout
    assert "2 done" in st and "1 failed out" in st
    # a resubmit can't finish the pool: its workers say so
    r = pool(tmp_path, *run, env={"JOB_ID": "101", "SGE_TASK_ID": "1"})
    assert r.returncode == 1 and "1 unit(s) failed out" in r.stdout
