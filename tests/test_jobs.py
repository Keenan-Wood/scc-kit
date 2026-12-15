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


# ---------------------------------------------------------------- usage and advice (own jobs' qacct)
DATA = __import__("pathlib").Path(__file__).parent / "data"


def test_parse_real_qacct_record():
    """A real `qacct -j` record (names replaced): the fields the kit keeps."""
    from scc_kit import jobs
    rec = jobs.parse_qacct("### 1001\n" + (DATA / "qacct_single.txt").read_text())["1001"]["tasks"]["1"]
    assert rec["state"] == "ok" and rec["queue"] == "general" and rec["slots"] == 1
    assert rec["wall"] == 15.0 and rec["cpu"] == 1.319 and rec["start"] - rec["qsub"] == 41
    assert rec["rss"] == 43776 * 1024 and abs(rec["vmem"] - 167.363 * 1024 ** 2) < 1
    u = jobs.usage({"tasks": {"1": rec}, "hrt": "00:15:00", "slots": 1, "script": ""})
    assert u["wait"] == 41 and u["cores_used"] is None          # too short to judge core use
    assert jobs.usage_line(u) == "longest 0:00:15 of h_rt 0:15:00 · peak mem 167.4 MB · waited 0:00:41 to start"


def task(wall, cpu=None, slots=1, exit="0", failed="0", state="ok", vmem=None):
    from scc_kit import jobs
    r = {"state": state, "exit": exit, "failed": failed, "wall": wall, "cpu": cpu, "slots": slots,
         "start": 1000.0, "qsub": 900.0, "vmem": vmem}
    if state == "failed":
        r["why"] = jobs.why_failed(failed, exit)
    return r


def advise(tasks, hrt="12:00:00", slots=1, gpus=0, script=""):
    from scc_kit import jobs
    j = {"tasks": {str(i): t for i, t in enumerate(tasks, 1)}, "hrt": hrt, "slots": slots, "gpus": gpus,
         "script": script}
    return jobs.advice(j, jobs.usage(j))


def test_advice_h_rt_and_cores():
    tips = advise([task(1800, 1.2 * 1800, 8), task(1500, 1.1 * 1500, 8)], slots=8)
    assert any("h_rt 1:00:00 would do" in t for t in tips)                 # 1.5 x 30 min + 15 min
    assert any("-pe omp 2 would do" in t for t in tips)                    # ~1.2 of 8 cores busy
    assert advise([task(1800, 1.2 * 1800, 8)], slots=8, gpus=1) == [       # GPU jobs: CPU idle is normal
        "The longest task took 0:30:00 of h_rt 12:00:00: h_rt 1:00:00 would do (1.5x + 15 min), "
        "and shorter jobs often start sooner."]
    over = advise([task(1800, 5.0 * 1800, 4)], hrt="1:00:00", slots=4)
    assert len(over) == 1 and "more processors than requested" in over[0]


def test_advice_kills_and_failures(tmp_path):
    at_limit = advise([task(3600, exit="137", failed="100 : assumedly after job", state="failed")], hrt="1:00:00")
    assert len(at_limit) == 1 and "reached h_rt 1:00:00" in at_limit[0]
    script = tmp_path / "x.sh"
    script.write_text("#!/bin/bash -l\n#$ -l mem_per_core=2G\n#$ -pe omp 2\n")
    early = advise([task(300, exit="137", failed="100 : assumedly after job", state="failed", vmem=3.9 * 1024 ** 3)],
                   hrt="1:00:00", slots=2, script=str(script))
    assert any("killed before h_rt" in t and "of 4.0 GB requested" in t for t in early)
    assert any("within 10% of the 4.0 GB requested" in t for t in early)
    no_log = advise([task(0, exit="0", failed="26 : opening output file", state="failed")], hrt="1:00:00")
    assert no_log == ["1 task(s) couldn't open their log file: does the -o folder exist on the SCC?"]
    crash = advise([task(60, exit="139", failed="0", state="failed")], hrt="1:00:00")
    assert crash == ["1 task(s) failed: crashed (segmentation fault)."]
    assert advise([task(60, exit="1", failed="0", state="failed")], hrt="1:00:00") == []   # an ordinary error: see the log


@needs_linux
def test_acct_records_usage_and_advice_in_status(proj, env):
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "x.sh").write_text("#!/bin/bash -l\n# SUMMARY: s\n#$ -pe omp 8\n")
    jobs_py(proj, env, "register", "--id", "123", "--name", "x", "--script", "jobs/x.sh", "--hrt", "12:00:00",
            "--slots", "8")
    jobs_py(proj, env, "update", input="")
    rec = ("==============================================================\nqname a\nhostname scc-a1.scc.bu.edu\n"
           "jobnumber 123\ntaskid undefined\nqsub_time Mon Dec 14 09:00:00 2026\nstart_time Mon Dec 14 10:00:00 2026\n"
           "end_time Mon Dec 14 10:30:00 2026\nslots 8\nfailed 0\nexit_status 0\nru_wallclock 1800\ncpu 2160.0\n"
           "ru_maxrss 1048576\nmaxvmem 2.000G\n")
    r = jobs_py(proj, env, "acct", input="### 123\n" + rec)
    assert "~1.2 of 8 core(s) busy" in r.stdout and "-pe omp 2 would do" in r.stdout, r.stdout + r.stderr
    j = json.loads((proj / ".scc" / "jobs.json").read_text())["jobs"]["123"]
    assert j["usage"]["wait"] == 3600 and j["usage"]["vmem_max"] == 2 * 1024 ** 3 and len(j["advice"]) == 2
    status = (proj / ".scc" / "status.txt").read_text()
    assert "waited 1:00:00 to start" in status and "-> The longest task took 0:30:00" in status
