"""The local job record: qacct parsing, polling schedule, status.txt (no SCC contact)."""
import json
import os
import subprocess
import sys
import time

from .conftest import needs_linux


def jobs_py(proj, env, *args, input=None, extra=None):
    e = {**env, "SCC_ROOT": str(proj), **(extra or {})}
    return subprocess.run([sys.executable, "-m", "scc_kit.jobs", *args], cwd=proj, env=e, input=input,
                          capture_output=True, text=True)


def blk(t, ex, failed="0"):
    return (f"==============================================================\nqname a\nhostname scc-a1.scc.bu.edu\n"
            f"jobnumber 123\ntaskid {t}\nfailed {failed}\nexit_status {ex}\nru_wallclock 100s\n"
            f"start_time Mon Dec 14 10:00:00 2026\nend_time Mon Dec 14 10:01:40 2026\nmaxvmem 1.0G\n")


@needs_linux
def test_register_acct_stopped_and_status_txt(proj, env):
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "x.sh").write_text("#!/bin/bash -l\n# SUMMARY: s\n# EXPECT: 0:30:00\n")
    r = jobs_py(proj, env, "register", "--id", "123", "--name", "x", "--script", "jobs/x.sh", "--hrt", "1:00:00",
                "--ntasks", "4", "--tc", "4", "--tasks", "1-4")
    assert r.returncode == 0, r.stderr
    status = (proj / ".scc" / "status.txt").read_text()
    assert "123" in status and "`scc status` prints the same" in status
    qstat = ""                                          # the job left the queue
    r = jobs_py(proj, env, "update", input=qstat)
    assert r.stdout.strip() == "123"
    text = "### 123\n" + blk(1, 0) + blk(2, 3) + blk(3, 1) + blk(4, 3, "100 : assumedly after job")
    r = jobs_py(proj, env, "acct", input=text, extra={"RESUME_EXIT": "3"})
    assert "1 task(s) ok, 2 failed, 1 stopped" in r.stdout, r.stdout + r.stderr
    rec = json.loads((proj / ".scc" / "jobs.json").read_text())["jobs"]["123"]
    assert {t: v["state"] for t, v in rec["tasks"].items()} == {"1": "ok", "2": "stopped", "3": "failed", "4": "failed"}
    assert "1 stopped (resubmit)" in (proj / ".scc" / "status.txt").read_text()
    assert (proj / ".scc" / "dashboard.html").is_file()


def test_polling_schedule():
    os.environ.pop("SCC_ROOT", None)
    from scc_kit import jobs
    now = 1_800_000_000.0
    base = {"state": "qw", "tasks_running": 0, "expected_end": now + 7200, "submitted": now - 100}
    due, why = jobs.next_poll({"jobs": {"1": base}, "last_auto_poll": now - 10}, now)
    assert why == "queue" and abs(due - (now + 50)) < 1
    long_wait = {**base, "submitted": now - 3600}           # waiting > 10 min: every 5 min
    due, why = jobs.next_poll({"jobs": {"1": long_wait}, "last_auto_poll": now - 10}, now)
    assert why == "queue" and abs(due - (now + 290)) < 1
    running = {**base, "state": "r", "tasks_running": 2}
    due, why = jobs.next_poll({"jobs": {"1": running}, "last_auto_poll": now}, now)
    assert why == "long" and abs(due - (now + 900)) < 1
    near = {**running, "expected_end": now + 200}
    due, why = jobs.next_poll({"jobs": {"1": near}, "last_auto_poll": now - 400}, now)
    assert why == "end" and due == now
