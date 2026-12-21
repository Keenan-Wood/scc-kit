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


def test_a_waiting_job_held_back_by_your_running_gpus_doesnt_set_the_pace(monkeypatch):
    """Your share of the shared GPU queues (SHARED_GPUS) is in use by your running job: the
    waiting GPU job can't start before it ends, so the watcher polls at the long rate (and from
    shortly before that end), not every few minutes. Buy-in jobs aren't held to the share."""
    monkeypatch.delenv("SCC_ROOT", raising=False)
    monkeypatch.setenv("SHARED_GPUS", "2")
    from scc_kit import jobs
    now = 1_800_000_000.0
    running = {"state": "r", "gpus": 2, "buyin": False, "tasks_running": 1, "expected_end": now + 7200,
               "submitted": now - 7200, "last_seen": now - 60}
    waits = {"state": "qw", "gpus": 1, "buyin": False, "tasks_running": 0, "expected_end": now + 10800,
             "submitted": now - 3600, "last_seen": now - 60}

    def why(*js, last=now):
        return jobs.next_poll({"jobs": {str(i): j for i, j in enumerate(js)}, "last_auto_poll": last}, now)[1]
    assert why(running, waits) == "long"                         # 2 held + 1 wanted > 2
    assert why({**running, "gpus": 1}, waits) == "queue"         # 1 + 1 fits
    assert why(running, {**waits, "buyin": True}) == "queue"     # not held to the share
    assert why({**running, "buyin": True}, waits) == "queue"     # its GPUs aren't in the share
    assert why(running, {**waits, "gpus": 0}) == "queue"
    assert why(running, waits, {**waits, "gpus": 0}) == "queue"  # another waiting job can start
    near = {**running, "expected_end": now + 200}                # its end is near: watch it
    assert why(near, waits, last=now - 400) == "end"
    assert why(running, {**waits, "last_seen": None}) == "queue"  # not seen in the queue yet (Eqw?)
    assert why({**running, "gpus": 4}, waits) == "queue"         # beyond the share: idle buy-in GPUs only
    pub = {"1": {"state": "r", "queue": "a40-pub", "start": now - 600}}
    assert why({**running, "tasks": pub}, waits) == "queue"      # on a buy-in node's idle GPUs
    shared = {"1": {"state": "r", "queue": "a40", "start": now - 600}}
    assert why({**running, "tasks": shared}, waits) == "long"
    group = {"1": {"state": "r", "queue": "mylab-gpu", "start": now - 600}}
    assert why({**running, "tasks": group}, waits) == "queue"    # a group's own buy-in queue
    monkeypatch.setenv("LONG_POLL_MIN", "0")                      # long poll off: still every 15 min
    assert jobs.next_poll({"jobs": {"1": running, "2": waits}, "last_auto_poll": now}, now) == (now + 900, "long")
    monkeypatch.delenv("LONG_POLL_MIN")
    old_record = {k: v for k, v in running.items() if k != "buyin"}
    assert why(old_record, waits) == "queue"                     # from 1.3.0: keep the old rates
    monkeypatch.setenv("SHARED_GPUS", "4")
    assert why(running, waits) == "queue"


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


def task(wall, cpu=None, slots=1, exit="0", failed="0", state="ok", vmem=None, rss=None):
    from scc_kit import jobs
    r = {"state": state, "exit": exit, "failed": failed, "wall": wall, "cpu": cpu, "slots": slots,
         "start": 1000.0, "qsub": 900.0, "vmem": vmem, "rss": rss}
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


GB = 1024 ** 3


def test_a_gpu_jobs_memory_is_its_largest_process(tmp_path):
    """A GPU job's virtual size counts the address space CUDA reserves and memory-mapped model
    files: far above what it uses. Its peak is the largest process's resident memory instead."""
    from scc_kit import jobs
    script = tmp_path / "g.sh"
    script.write_text("#!/bin/bash -l\n#$ -l gpus=1\n#$ -pe omp 8\n#$ -l mem_per_core=4G\n")
    j = {"tasks": {"1": task(3600, 3600, 8, vmem=60 * GB, rss=2 * GB)}, "hrt": "2:00:00", "slots": 8, "gpus": 1,
         "script": str(script)}
    u = jobs.usage(j)
    assert (u["mem_peak"], u["mem_kind"], u["vmem_max"], u["rss_max"]) == (2 * GB, "rss", 60 * GB, 2 * GB)
    assert "peak mem 2.0 GB (largest process)" in jobs.usage_line(u)
    assert not any("Peak memory" in t for t in jobs.advice(j, u))            # 60 GB virtual of 32 GB: no warning
    near = {**j, "tasks": {"1": task(3600, 3600, 8, vmem=60 * GB, rss=30 * GB)}}
    assert any("Peak memory 30.0 GB (largest process) came within 10% of the 32.0 GB requested" in t
               for t in jobs.advice(near, jobs.usage(near)))
    killed = {**j, "tasks": {"1": task(300, exit="137", failed="100 : assumedly after job", state="failed",
                                       vmem=60 * GB, rss=2 * GB)}}
    tips = jobs.advice(killed, jobs.usage(killed))
    assert any("often memory (the largest process alone peaked at 2.0 GB, of 32.0 GB requested), more processors "
               "than requested or GPUs left idle for 2 hours; see the log." in t for t in tips), tips
    no_rss = {**j, "tasks": {"1": task(3600, 3600, 8, vmem=60 * GB)}}        # never the virtual size instead
    assert "peak mem" not in jobs.usage_line(jobs.usage(no_rss))


def test_cpu_jobs_keep_the_virtual_peak_and_old_usage_still_reads(tmp_path):
    from scc_kit import jobs
    j = {"tasks": {"1": task(3600, 3600, 1, vmem=3 * GB, rss=1 * GB)}, "hrt": "2:00:00", "slots": 1, "script": ""}
    u = jobs.usage(j)
    assert (u["mem_peak"], u["mem_kind"]) == (3 * GB, "vmem")
    assert "peak mem 3.0 GB ·" in jobs.usage_line(u) and "largest process" not in jobs.usage_line(u)
    killed = advise([task(300, exit="137", failed="100 : assumedly after job", state="failed", vmem=3 * GB)],
                    hrt="1:00:00")
    assert any("often memory (peak 3.0 GB virtual) or more processors than requested; see the log." in t
               for t in killed), killed
    old = {k: v for k, v in u.items() if k not in ("mem_peak", "mem_kind")}  # kept in jobs.json by 1.3.3
    assert "peak mem 3.0 GB" in jobs.usage_line(old)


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


@needs_linux
def test_corrupt_record_is_never_replaced_by_an_empty_one(proj, env):
    """Review D-2: a truncated jobs.json is not silently emptied; a good backup is restored."""
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "x.sh").write_text("#!/bin/bash -l\n# SUMMARY: s\n")
    state = proj / ".scc" / "jobs.json"
    reg = ["register", "--name", "x", "--script", "jobs/x.sh", "--hrt", "1:00:00", "--ntasks", "1", "--tc", "1"]
    assert jobs_py(proj, env, *reg, "--id", "123").returncode == 0
    broken = '{"jobs": {"123": {"id": "123", "name": "x", "state": "r"'
    # no backup yet (one write so far): refuse, keep the file as it is
    (proj / ".scc" / "jobs.json.bak").unlink(missing_ok=True)
    state.write_text(broken)
    r = jobs_py(proj, env, "update", input="")
    assert r.returncode == 1 and "can't be read" in r.stderr and "Nothing was written" in r.stderr
    assert state.read_text() == broken
    r = jobs_py(proj, env, "status")
    assert r.returncode == 1 and "can't be read" in r.stderr
    # with a good backup: restored loudly, the broken file kept aside
    state.write_text(json.dumps({"jobs": {}}))
    assert jobs_py(proj, env, *reg, "--id", "124").returncode == 0     # backup: the empty record
    assert jobs_py(proj, env, *reg, "--id", "125").returncode == 0     # backup: has 124
    state.write_text(broken)
    r = jobs_py(proj, env, "status")                    # read-only: reports, changes nothing
    assert r.returncode == 1 and state.read_text() == broken
    r = jobs_py(proj, env, *reg, "--id", "126")
    assert r.returncode == 0 and "restored the last good copy" in r.stderr, r.stderr
    rec = json.loads(state.read_text())["jobs"]
    assert set(rec) == {"124", "126"}                   # 125 was only in the broken file
    aside = list((proj / ".scc").glob("jobs.json.corrupt-*"))
    assert len(aside) == 1 and aside[0].read_text() == broken
    assert not list((proj / ".scc").glob("*.tmp")) and not list((proj / ".scc").glob(".*.tmp"))


QSTAT = """job-ID  prior   name       user         state submit/start at     queue                          slots ja-task-ID
-----------------------------------------------------------------------------------------------------------------
9246257 0.10000 sweep      me           r     12/15/2026 10:00:00 a@scc-x01.scc.bu.edu               1
"""


def test_scheduler_times_are_read_in_the_scc_zone():
    """Review D-5: the same qstat line is the same instant whatever this computer's zone is."""
    code = ("import json; from scc_kit import jobs; "
            "print(json.dumps([jobs.parse_qstat(open(0).read())['9246257']['start'], "
            "jobs.parse_date('Tue Dec 15 10:00:00 2026')]))")
    seen = set()
    for tz in ("America/New_York", "UTC", "Europe/Berlin", "Asia/Tokyo"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("SCC_")}
        r = subprocess.run([sys.executable, "-c", code], input=QSTAT, capture_output=True, text=True,
                           env={**env, "TZ": tz}, check=True)
        start, end = json.loads(r.stdout)
        seen.add((start, end))
    assert seen == {(1797346800.0, 1797346800.0)}           # 2026-12-15 15:00 UTC = 10:00 in Boston
    env = {k: v for k, v in os.environ.items() if not k.startswith("SCC_")}
    r = subprocess.run([sys.executable, "-c", code], input=QSTAT, capture_output=True, text=True,
                       env={**env, "TZ": "UTC", "SCC_TZ": "UTC"}, check=True)
    assert json.loads(r.stdout)[0] == 1797328800.0          # the setting is honoured


@needs_linux
def test_missing_accounting_is_asked_again(proj, env):
    """D-8: qacct can lag behind qstat; the record is asked for again before giving up."""
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "x.sh").write_text("#!/bin/bash -l\n# SUMMARY: s\n")
    jobs_py(proj, env, "register", "--id", "123", "--name", "x", "--script", "jobs/x.sh", "--hrt", "1:00:00",
            "--ntasks", "1", "--tc", "1")
    assert jobs_py(proj, env, "update", input="").stdout.strip() == "123"
    missing = "### 123\nerror: job id 123 not found\n"
    r = jobs_py(proj, env, "acct", input=missing)
    assert "asked again at the next check" in r.stdout
    jobs_py(proj, env, "mark-fetched", "--ids", "123")
    assert jobs_py(proj, env, "update", input="").stdout.strip() == "123"      # still asked for
    from scc_kit import jobs as jobs_mod
    st = json.loads((proj / ".scc" / "jobs.json").read_text())
    assert jobs_mod.next_poll(st, time.time())[1] == "acct"                   # the watcher stays on
    jobs_py(proj, env, "acct", input=missing)
    r = jobs_py(proj, env, "acct", input=missing)                             # third time: given up
    assert "no accounting record (" in r.stdout
    assert jobs_py(proj, env, "update", input="").stdout.strip() == ""
    rec = json.loads((proj / ".scc" / "jobs.json").read_text())["jobs"]["123"]
    assert rec["acct_error"] and "acct_pending" not in rec


@needs_linux
def test_old_jobs_are_archived(proj, env):
    """R-4: finished, fetched jobs older than 30 days leave the record for jobs-archive.jsonl."""
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "x.sh").write_text("#!/bin/bash -l\n# SUMMARY: s\n")
    for jid in ("1", "2"):
        jobs_py(proj, env, "register", "--id", jid, "--name", "x", "--script", "jobs/x.sh", "--hrt", "1:00:00",
                "--ntasks", "1", "--tc", "1")
    jobs_py(proj, env, "update", input="")
    jobs_py(proj, env, "mark-fetched", "--ids", "1", "2")
    state = proj / ".scc" / "jobs.json"
    st = json.loads(state.read_text())
    st["jobs"]["1"]["finished_at"] = time.time() - 40 * 86400
    state.write_text(json.dumps(st))
    jobs_py(proj, env, "update", input="")
    assert set(json.loads(state.read_text())["jobs"]) == {"2"}
    archived = [json.loads(ln) for ln in (proj / ".scc" / "jobs-archive.jsonl").read_text().splitlines()]
    assert [j["id"] for j in archived] == ["1"]


@needs_linux
def test_watcher_doesnt_fetch_with_the_session_closed(proj, env):
    """R2-1: the fetch-retry path made a fresh (non-interactive) login every 5 minutes while
    the session was closed; now it waits for the session, as polling does, and backs off."""
    from scc_kit import jobs
    assert [jobs.fetch_retry_delay(n) for n in (1, 2, 3, 10)] == [300, 600, 1200, 3600]
    assert jobs_py(proj, env, "register", "--id", "5", "--name", "x", "--script", "",
                   "--hrt", "1:00:00").returncode == 0
    assert jobs_py(proj, env, "update", input="").stdout.strip() == "5"        # finished, not fetched
    marker = proj / "fetched.marker"
    # every command the watcher could run is a stand-in: nothing here may reach ssh
    hooks = {"SCC_TESTING": "1", "SCC_WATCH_TICK": "0.2", "SCC_WATCH_FETCH_CMD": f"touch {marker}",
             "SCC_WATCH_QUEUE_CMD": "false"}
    e = {**env, "SCC_ROOT": str(proj), **hooks, "SCC_WATCH_SSH_CHECK_CMD": "false"}
    p = subprocess.Popen([sys.executable, "-m", "scc_kit.jobs", "watch"], cwd=proj, env=e,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(3)
    finally:
        p.kill()
        out = p.communicate()[0]
    assert not marker.exists(), out
    assert "fetched once you run `scc session`" in out, out
    assert json.loads((proj / ".scc" / "jobs.json").read_text())["session_closed"]
    # with the session open, it fetches, and then has nothing left to do
    r = jobs_py(proj, env, "watch", extra={**hooks, "SCC_WATCH_SSH_CHECK_CMD": "true"})
    assert marker.exists() and "no jobs left to track" in r.stdout, r.stdout + r.stderr
    st = json.loads((proj / ".scc" / "jobs.json").read_text())
    assert st["jobs"]["5"]["fetched_at"] and not st["session_closed"]


@needs_linux
def test_new_files_follow_the_umask(tmp_path):
    """R2-4: new files were 0644 whatever the umask, so umask 077 still left the job record and
    the settings readable by others."""
    code = ("import os, sys; os.umask(0o077); from scc_kit._io import atomic_write; "
            "atomic_write(sys.argv[1], 'x')")
    subprocess.run([sys.executable, "-c", code, str(tmp_path / "new.json")], check=True)
    assert (tmp_path / "new.json").stat().st_mode & 0o777 == 0o600


def test_the_archive_lists_each_job_once(tmp_path, monkeypatch):
    """R2-4: a crash between the archive append and the record write archived jobs twice."""
    from scc_kit import jobs
    arch = tmp_path / "jobs-archive.jsonl"
    arch.write_text('{"id": "1", "name": "a"}\n{"id": "2", "name": "b"}\n{"id": "1", "name": "a2"}\nnot json\n')
    monkeypatch.setattr(jobs, "ARCHIVE", arch)
    got = jobs.archived_jobs()
    assert [j["id"] for j in got] == ["2", "1"] and got[1]["name"] == "a2"


@needs_linux
def test_the_tracked_message_tells_the_real_polling(proj, env):
    """polling.queue_sec reaches the engine as QUEUE_POLL_SEC; the message used to say "every
    minute" whatever it was. After 10 minutes: every 5 minutes, or queue_sec if longer."""
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "x.sh").write_text("#!/bin/bash -l\n# SUMMARY: s\n")
    reg = ["register", "--name", "x", "--script", "jobs/x.sh", "--hrt", "1:00:00", "--ntasks", "1", "--tc", "1"]
    r = jobs_py(proj, env, *reg, "--id", "1")
    assert "polled every minute while it waits (every 5 min after 10 min)" in r.stdout, r.stdout + r.stderr
    r = jobs_py(proj, env, *reg, "--id", "2", extra={"QUEUE_POLL_SEC": "1800"})
    assert r.stdout.rstrip().endswith("polled every 30 min while it waits"), r.stdout + r.stderr
    jobs_py(proj, env, *reg, "--id", "9", "--gpus", "1", "--buyin", "1")
    rec = json.loads((proj / ".scc" / "jobs.json").read_text())["jobs"]
    assert rec["9"]["buyin"] is True and rec["1"]["buyin"] is False          # -l buyin, recorded
    r = jobs_py(proj, env, *reg, "--id", "3", extra={"QUEUE_POLL_SEC": "90"})
    assert "polled every 1m 30s while it waits (every 5 min after 10 min)" in r.stdout, r.stdout + r.stderr
    # the whole way: the setting, through the scc command, to the job record's message
    from .conftest import run_scc
    run_scc(env, proj, "config", "set", "--user", "polling.queue_sec", "1800")
    r = run_scc(env, proj, "_jobs", *reg, "--id", "4", check=False)
    assert r.stdout.rstrip().endswith("polled every 30 min while it waits"), r.stdout + r.stderr
