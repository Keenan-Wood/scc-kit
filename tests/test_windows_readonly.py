"""The job record's read-only commands, which jobs.py also runs on Windows Python (for folders
opened in Windows): status, active, dashboard, expect and cancel --check. Every other command
needs WSL and says so. Runs on any OS; CI runs it on Windows too (review P-5)."""
import json
import os
import subprocess
import sys
import time

RECORD = {"jobs": {"555": {"id": "555", "name": "sweep", "script": "jobs/sweep.sh", "submitted": 0, "expected_s": 3600,
                           "start": None, "expected_end": 0, "state": "qw", "ntasks": 4, "tasks_running": 0,
                           "tasks_queued": 4, "finished_at": None, "fetched_at": None, "tasks": {}}},
          "last_checked": 0}


def jobs(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SCC_")}
    env.update(SCC_ROOT=str(root), PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "-m", "scc_kit.jobs", *args], cwd=root, env=env,
                          capture_output=True, text=True, encoding="utf-8")


def project(tmp_path):
    now = time.time()
    rec = json.loads(json.dumps(RECORD))
    j = rec["jobs"]["555"]
    j.update(submitted=now - 60, expected_end=now + 3600, last_seen=now - 30)
    rec["last_checked"] = now - 30
    (tmp_path / ".scc").mkdir()
    (tmp_path / ".scc" / "jobs.json").write_text(json.dumps(rec), encoding="utf-8")
    (tmp_path / "jobs").mkdir()
    (tmp_path / "jobs" / "sweep.sh").write_text("#!/bin/bash -l\n# SUMMARY: s\n# EXPECT: 1:00:00\n", encoding="utf-8")
    return tmp_path


def test_status_active_dashboard(tmp_path):
    root = project(tmp_path)
    r = jobs(root, "status")
    assert r.returncode == 0 and "555" in r.stdout and "sweep" in r.stdout, r.stderr
    r = jobs(root, "active")
    assert r.returncode == 0 and r.stdout.split() == ["555"]
    r = jobs(root, "dashboard")
    assert r.returncode == 0 and (root / ".scc" / "dashboard.html").is_file(), r.stderr


def test_the_dashboard_judges_the_watcher_by_its_age_too(tmp_path):
    """The page is rewritten only every DERIVED_EVERY while the heartbeat beats every TICK: its
    watcher check (watcherAlive, tested in vscode/test/dashboard.test.js) needs page_max beyond
    that, or it says "watcher not running" between rewrites. Its polling text needs min_s."""
    import re

    from scc_kit import jobs as J
    root = project(tmp_path)
    assert jobs(root, "dashboard").returncode == 0
    html = (root / ".scc" / "dashboard.html").read_text(encoding="utf-8")
    d = json.loads(re.search(r'<script id="scc-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert d["page_max"] > J.DERIVED_EVERY + J.TICK and d["heartbeat_max"] == J.HEARTBEAT_MAX
    assert d["poll"]["min_s"] == 300 and d["poll"]["fast_s"] == 600
    assert "watcherAlive(D, now())" in html


def test_expect_and_cancel_check(tmp_path):
    root = project(tmp_path)
    r = jobs(root, "expect", "--script", "jobs/sweep.sh", "--hrt", "2:00:00", "--ntasks", "4", "--tc", "4")
    assert r.returncode == 0 and r.stdout.strip(), r.stderr
    r = jobs(root, "cancel", "--id", "555", "--check")
    assert r.returncode == 0 and "sweep (555)" in r.stdout
    r = jobs(root, "cancel", "--id", "999", "--check")
    assert r.returncode != 0 and "not tracked" in r.stdout + r.stderr


def test_a_corrupt_record_is_reported_not_emptied(tmp_path):
    root = project(tmp_path)
    (root / ".scc" / "jobs.json").write_text('{"jobs": {"555": ', encoding="utf-8")
    r = jobs(root, "status")
    assert r.returncode == 1 and "can't be read" in r.stderr
    assert (root / ".scc" / "jobs.json").read_text(encoding="utf-8") == '{"jobs": {"555": '


def test_other_commands_say_they_need_wsl_on_windows(tmp_path):
    if os.name != "nt":
        return
    root = project(tmp_path)
    r = jobs(root, "update")
    assert r.returncode != 0 and "run it inside WSL" in r.stdout + r.stderr
