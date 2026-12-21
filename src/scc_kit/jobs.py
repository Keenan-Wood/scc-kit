"""Local record of submitted SCC jobs, and the polling loop that fetches results.

Run through the `scc` command (scc status / dashboard / watch), or by the engine as
`python -m scc_kit.jobs SUBCOMMAND` with the project root in $SCC_ROOT (default: the current
folder) and the settings in the environment (QUEUE_POLL_SEC, LONG_POLL_MIN, SHARED_GPUS,
RESUME_EXIT, SCC_HOST), as the `scc` command passes them.

  python -m scc_kit.jobs register --id ID --name N --script S --hrt H:MM:SS --ntasks N --tc N
                       [--tasks SPEC --slots N --gpus N]
  python -m scc_kit.jobs expect   --script S --hrt H:MM:SS --ntasks N --tc N [--gpus N]   # print expected time
  python -m scc_kit.jobs update   < qstat-output     # record state; prints finished, unfetched job ids
  python -m scc_kit.jobs acct     < qacct-output     # per-task results ('### ID' before each job's output)
  python -m scc_kit.jobs mark-fetched --ids ID ...
  python -m scc_kit.jobs cancel --id ID [--check]    # record a qdel (--check: only verify ID is active)
  python -m scc_kit.jobs status                      # local only: no ssh, read-only
  python -m scc_kit.jobs active                      # read-only: print active job ids; exit 1 if none
  python -m scc_kit.jobs dashboard [--open]          # local only: write (and open) .scc/dashboard.html
  python -m scc_kit.jobs watch                       # polling loop (calls ssh via `scc queue`)
  python -m scc_kit.jobs start                       # start `watch` detached, if not already running

`status`, `active`, `dashboard`, `expect` and `cancel --check` also run on Windows Python, for folders opened in
Windows: they read jobs.json without the lock (it is always replaced atomically) and judge
the watcher by .scc/watch.heartbeat, since a lock held inside WSL isn't visible from
Windows. All other commands need fcntl, i.e. WSL/Linux.

The loop polls `scc queue` at one of three rates, counted from its last
automatic poll (`last_auto_poll`), whichever comes first:
  every QUEUE_POLL_SEC (60 s)  while a job waits in the queue, to catch it starting, for the
                               first 10 min after its submit; then every 5 min, or every
                               QUEUE_POLL_SEC if that is longer;
  every 5 min                  from 4 min before the earliest expected end;
  every LONG_POLL_MIN (15 min) otherwise (0 = off).
There is only ever one loop (watch.lock). A new submission only changes the record, which
the loop notices within seconds; a newly queued job then brings it back to the QUEUE_POLL_SEC rate
(a GPU job your running jobs' GPUs hold back, once seen in the queue, doesn't: see held_back).
Manual `--queue` runs also call `update`, but never change the loop's schedule.

The dashboard (.scc/dashboard.html, from the template data/engine/scc-dashboard.html) and
.scc/status.txt (the `status` text, for reading without running anything) are rewritten
whenever the record changes, and at least every DERIVED_EVERY (5 min) while the watcher runs:
not on every heartbeat, so a project in a synced folder isn't re-synced every 30 s. The page
judges the watcher by both its age and the heartbeat it was written with (PAGE_MAX).

Standard library only. Environment overrides (for testing):
  SCC_JOBS_FILE         state file (default .scc/jobs.json)
  SCC_WATCH_TICK        seconds between local checks in the loop (default 30)
  SCC_WATCH_SCALE       multiply the polling intervals and the 240 s lead (default 1)
  with SCC_TESTING=1 only (they run shell commands, so they are ignored otherwise):
  SCC_WATCH_QUEUE_CMD   command run to poll   (default: python -m scc_kit queue)
  SCC_WATCH_FETCH_CMD   command run to fetch  (default: python -m scc_kit fetch)
  SCC_WATCH_SSH_CHECK_CMD  command that succeeds if the SSH session is open
"""
import argparse
import contextlib
import datetime as dt
import functools
import json
import math
import os
import re
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

try:
    import fcntl
except ImportError:                 # Windows Python: only the read-only commands work
    fcntl = None  # type: ignore[assignment]

# Always run as part of the package (python -m scc_kit.jobs). A plain-script fallback would
# import CPython's built-in _io, not the kit's _io.py (review R2-5).
from ._common import OMP_CORES as _OMP_CORES
from ._common import hms, hrt_seconds, in_wsl
from ._io import atomic_write
from .scc_info import SHARED_GPU_QUEUES

ROOT = Path(os.environ.get("SCC_ROOT") or os.getcwd()).resolve()
STATE = Path(os.environ.get("SCC_JOBS_FILE", ROOT / ".scc" / "jobs.json"))
LOCK = STATE.with_name(STATE.name + ".lock")
WATCH_LOCK = STATE.with_name("watch.lock")
WATCH_LOG = STATE.with_name("watch.log")
HEARTBEAT = STATE.with_name("watch.heartbeat")
DASHBOARD = STATE.with_name("dashboard.html")
STATUS_TXT = STATE.with_name("status.txt")
BACKUP = STATE.with_name(STATE.name + ".bak")   # the last record that read correctly
ARCHIVE = STATE.with_name("jobs-archive.jsonl")  # finished jobs older than ARCHIVE_DAYS, one per line
ARCHIVE_DAYS = 30
DERIVED_EVERY = 300             # s: the dashboard and status.txt are rewritten at least this often
# s: an older dashboard means its watcher has gone. A live one rewrites it within DERIVED_EVERY
# plus a TICK; the 180 s more allow for the browser's clock differing from WSL's after sleep.
DASH_TEMPLATE = Path(__file__).resolve().parent / "data" / "engine" / "scc-dashboard.html"
DASH_KEEP = 3 * 86400           # finished (and fetched) jobs stay on the dashboard this long
FINAL_TASK_STATES = {"ended", "ok", "failed", "stopped"}

SCALE = float(os.environ.get("SCC_WATCH_SCALE", "1"))
MIN_INTERVAL = 300 * SCALE      # never poll automatically more often than this
LEAD = 240 * SCALE              # start polling this long before the expected end
QUEUE_FAST = 600 * SCALE        # a waiting job is checked every QUEUE_POLL_SEC this long after
                                # submit, then every MIN_INTERVAL (light on the scheduler)
TICK = float(os.environ.get("SCC_WATCH_TICK", "30"))
PAGE_MAX = DERIVED_EVERY + TICK + 180
HEARTBEAT_MAX = max(120, 4 * TICK)   # older heartbeat = watcher gone (Windows-side check)
HELD_POLL = 900 * SCALE         # a held-back job is still checked this often with the long poll off
RUNNING_STATES = {"r", "t", "Rr", "Rt"}


# ---------------------------------------------------------------- helpers
def secs(s):
    """'H:MM:SS', 'MM:SS' or seconds -> int seconds (None if unreadable)."""
    try:
        return hrt_seconds(s)
    except ValueError:
        return None


def fmt_t(t):
    return dt.datetime.fromtimestamp(t).strftime("%m-%d %H:%M") if t else "-"


def rel(t, now):
    d = int(round((t - now) / 60))
    return "now" if d == 0 else f"in {d} min" if d > 0 else f"overdue {-d} min"


def log(msg):
    print(f"[{dt.datetime.now():%F %T}] {msg}", flush=True)


def conf(key, default=""):
    """A setting as the scc command passes it in the environment (e.g. SHARED_GPUS)."""
    return os.environ.get(key) or default


def scc_zone():
    """The SCC's clock zone (setting scc_tz, SCC_TZ for the engine): qstat and qacct print
    wall-clock times without an offset, in that zone, whatever this computer's zone is."""
    return _zone(conf("SCC_TZ", "America/New_York"))


@functools.cache
def _zone(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:                                      # noqa: BLE001  (no tz database here)
        print(f"(time zone {name} unknown here: reading SCC times as local time)", file=sys.stderr)
        return None


def scc_time(text, fmt):
    """Epoch seconds of an SCC wall-clock time string."""
    naive = dt.datetime.strptime(text, fmt)
    zone = scc_zone()
    if zone is None:
        return time.mktime(naive.timetuple())
    return naive.replace(tzinfo=zone).timestamp()


def resume_exit():
    """RESUME_EXIT: a task exit status meaning 'saved its work and stopped; resubmit' (0 = off)."""
    try:
        return int(conf("RESUME_EXIT", "3"))
    except ValueError:
        return 3


class RecordError(Exception):
    """The job record can't be read: nothing is written until it is fixed (never replaced by
    an empty record, which would forget every job)."""


JOB_ID = re.compile(r"[0-9]+")


def _parse_record(text):
    st = json.loads(text)
    if not isinstance(st, dict) or not isinstance(st.get("jobs", {}), dict):
        raise ValueError("not a job record (expected an object with 'jobs')")
    jobs = st.setdefault("jobs", {})
    # Job IDs go into commands run on the SCC login node (qacct): anything but digits is not
    # a job this kit recorded, and is dropped before it can reach a shell (review E2-4).
    bad = [k for k, j in jobs.items() if not JOB_ID.fullmatch(k) or not isinstance(j, dict)]
    for k in bad:
        del jobs[k]
    if bad:
        shown = ", ".join(repr(k)[:40] for k in bad[:3]) + (" ..." if len(bad) > 3 else "")
        print(f"! the job record ({STATE.name}) has {len(bad)} entr{'y' if len(bad) == 1 else 'ies'} "
              f"that can't be SCC jobs (job IDs are digits), ignored: {shown}", file=sys.stderr)
    for k, j in jobs.items():
        j["id"] = k
    return st


def _recover():
    """Under the exclusive lock, with STATE unreadable: set it aside and restore the backup.
    Returns the restored record, or raises RecordError if there is no good backup."""
    try:
        st = _parse_record(BACKUP.read_text())
    except (OSError, ValueError):
        raise RecordError(
            f"the job record {STATE} can't be read, and there is no good backup "
            f"({BACKUP.name}). Nothing was written. Fix the file by hand (it is JSON), or "
            f"move it away to start a new record (tracked jobs are then forgotten)") from None
    aside = STATE.with_name(f"{STATE.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
    os.replace(STATE, aside)
    atomic_write(STATE, json.dumps(st, indent=2) + "\n")
    print(f"! the job record {STATE.name} couldn't be read: restored the last good copy "
          f"({BACKUP.name}); the unreadable file is {aside.name}. Jobs submitted since that "
          f"copy may be missing: check `scc status`", file=sys.stderr)
    return st


@contextlib.contextmanager
def state_rw():
    """Load state under an exclusive lock; save atomically (and durably) on exit, keeping the
    previous good record as jobs.json.bak."""
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            old = STATE.read_text()
        except FileNotFoundError:
            old = None
        except OSError as e:
            raise RecordError(f"can't read the job record {STATE}: {e}") from None
        try:
            st = _parse_record(old) if old is not None else {"jobs": {}}
        except ValueError:
            st, old = _recover(), None
        yield st
        if old is not None:
            atomic_write(BACKUP, old, durable=False)
        atomic_write(STATE, json.dumps(st, indent=2) + "\n")
    write_dashboard(st)
    write_status(st)


def load_unlocked():
    """The record, read-only. Missing: an empty record. Unreadable: RecordError."""
    try:
        text = STATE.read_text()
    except FileNotFoundError:
        return {"jobs": {}}
    except OSError as e:
        raise RecordError(f"can't read the job record {STATE}: {e}") from None
    try:
        return _parse_record(text)
    except ValueError as e:
        raise RecordError(f"the job record {STATE} can't be read ({e}); the next command "
                          f"that updates it restores {BACKUP.name} if that is good") from None


def load():
    if fcntl is None:            # read-only (Windows): state_rw replaces the file atomically
        return load_unlocked()
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_SH)
        return load_unlocked()


def shared_gpus():
    """Your share of the shared GPU queues: GPUs at once (SHARED_GPUS, setting limits.shared_gpus)."""
    try:
        return int(conf("SHARED_GPUS", "2"))
    except ValueError:
        return 2


def expected_seconds(script, hrt, ntasks, tc, gpus=0):
    """(seconds, source). EXPECT line in the script wins; else derive from h_rt.
    GPU arrays run at most SHARED_GPUS // gpus tasks at once (SCC quota
    shared_gpu_queue_limits), whatever -tc allows."""
    try:
        text = Path(script).read_text(errors="replace")
        m = re.search(r"^#\s*EXPECT:\s*(\S+)", text, re.M)
        if m and secs(m.group(1)):
            return secs(m.group(1)), "EXPECT line"
    except OSError:
        pass
    h = secs(hrt) or 0
    per_task = max(60, (h - 900) / 1.5)          # inverse of h_rt = 1.5 x expected + 15 min
    at_once = max(1, tc)
    if gpus > 0:
        at_once = min(at_once, max(1, shared_gpus() // gpus))
    waves = math.ceil(max(1, ntasks) / at_once) if ntasks > 1 else 1
    return int(per_task * waves), f"derived from h_rt={hrt} x {waves} wave(s)"


def script_meta(script):
    """SUMMARY, EST and DESCRIPTION lines of a job script, as submitted."""
    try:
        text = Path(script).read_text(errors="replace")
    except OSError:
        return {"summary": "", "est": "", "description": ""}

    def one(key):
        m = re.search(rf"^#[ \t]*{key}:[ \t]*(.*)$", text, re.M)
        return m.group(1).strip() if m else ""
    desc = [d.strip() for d in re.findall(r"^#[ \t]*DESCRIPTION:[ \t]*(.*)$", text, re.M)]
    return {"summary": one("SUMMARY"), "est": one("EST"),
            "description": "\n".join(d for d in desc if d)}


def interval_text(s: float) -> str:
    """60 -> "minute", 1800 -> "30 min", 90 -> "1m 30s", 45 -> "45s" (as every() on the dashboard)."""
    if s == 60:
        return "minute"
    if s % 60 == 0:
        return f"{s / 60:g} min"
    m, x = divmod(round(s), 60)
    return f"{m}m {x:02d}s" if m else f"{x}s"


def waiting_poll_text(gpu: bool = False) -> str:
    """How often a waiting job is polled, from the settings: QUEUE_POLL_SEC for its first
    QUEUE_FAST after submit, then the larger of that and MIN_INTERVAL (as next_poll does); a
    GPU job less often while your running jobs hold the GPUs it needs (held_back)."""
    queue_s = poll_settings()[0] / SCALE
    later = max(queue_s, MIN_INTERVAL / SCALE)
    text = f"polled every {interval_text(queue_s)} while it waits"
    after = f" (every {interval_text(later)} after {interval_text(QUEUE_FAST / SCALE)})"
    return text + (after if later != queue_s else "") + (", less often if your running jobs hold the GPUs it needs"
                                                         if gpu else "")


def poll_settings():
    """(queue, long) polling intervals in seconds, from QUEUE_POLL_SEC and LONG_POLL_MIN."""
    def num(key, default):
        try:
            return max(0.0, float(conf(key, str(default))))
        except ValueError:
            return float(default)
    return max(30.0, num("QUEUE_POLL_SEC", 60)) * SCALE, num("LONG_POLL_MIN", 15) * 60 * SCALE


_derived = {"mtime": None, "at": 0.0}


def beat():
    """Record that the watcher is alive (read by watcher_running on Windows). The dashboard and
    status.txt are rewritten only when the record changed, or every DERIVED_EVERY seconds for
    their relative times: a project in a synced folder (Dropbox) isn't re-synced every tick."""
    atomic_write(HEARTBEAT, f"{time.time()}\n", durable=False)
    try:
        mtime = STATE.stat().st_mtime
    except OSError:
        mtime = None
    now = time.time()
    if mtime != _derived["mtime"] or now - _derived["at"] >= DERIVED_EVERY:
        _derived.update(mtime=mtime, at=now)
        write_dashboard()
        write_status()


def archive_old(st, now):
    """Move jobs finished, fetched and accounted for more than ARCHIVE_DAYS ago to
    jobs-archive.jsonl, so the record (read every 30 s) stays small. Under the record's lock."""
    old = [jid for jid, j in st["jobs"].items()
           if j["state"] == "finished" and j.get("fetched_at") and not j.get("acct_pending")
           and now - (j.get("finished_at") or now) > ARCHIVE_DAYS * 86400]
    if not old:
        return
    with open(ARCHIVE, "a", encoding="utf-8") as f:
        for jid in old:
            f.write(json.dumps(st["jobs"][jid], separators=(",", ":")) + "\n")
        f.flush()
        os.fsync(f.fileno())
    for jid in old:
        del st["jobs"][jid]


def archived_jobs():
    """The archived jobs (newest last), each once: a crash between the archive append and the
    record write archives a job again next time (review R2-4); unreadable lines are skipped."""
    by_id = {}
    try:
        lines = ARCHIVE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if isinstance(j, dict):
            by_id.pop(str(j.get("id")), None)              # the later copy wins, in its place
            by_id[str(j.get("id"))] = j
    return list(by_id.values())


def watcher_running():
    if fcntl is None:            # a flock held inside WSL isn't visible here: use the heartbeat
        try:
            return time.time() - float(HEARTBEAT.read_text()) < HEARTBEAT_MAX
        except (OSError, ValueError):
            return False
    WATCH_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(WATCH_LOCK, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False


# ---------------------------------------------------------------- qstat parsing
def count_tasks(spec):
    """'1', '2-5:1', '4,6,8-9:1' -> number of tasks."""
    n = 0
    for part in spec.split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+)(?::(\d+))?)?", part)
        if not m:
            return 1
        a, b, s = int(m[1]), int(m[2] or m[1]), max(1, int(m[3] or 1))      # a :0 step: as 1
        n += (b - a) // s + 1
    return n


def expand_tasks(spec):
    """'1', '2-5:1', '4,6,8-9:1' -> ['1', '2', ...] (['1'] if empty or unreadable)."""
    out = []
    for part in (spec or "").split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+)(?::(\d+))?)?", part)
        if not m:
            return ["1"]
        a, b, s = int(m[1]), int(m[2] or m[1]), int(m[3] or 1)
        out.extend(str(i) for i in range(a, b + 1, max(1, s)))
    return out or ["1"]


def parse_qstat(text):
    """-> {id: {'states': set, 'start': earliest running start, 'running': n, 'queued': n,
                'tasks': {task_id: {'state', 'host', 'queue', 'start'}}}}
    'tasks' holds running tasks and tasks in a non-plain-'qw' state (Eqw, hqw, ...); plain
    queued tasks are implied. A non-array job is task '1'."""
    jobs = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) < 8 or not f[0].isdigit():
            continue                         # header, separator, blank
        jid, state = f[0], f[4]
        try:
            t = scc_time(f"{f[5]} {f[6]}", "%m/%d/%Y %H:%M:%S")
        except ValueError:
            t = None
        rest = f[7:]
        host = queue = None
        if rest and "@" in rest[0]:
            queue, host = rest[0].split("@", 1)
            host = host.split(".")[0]
            rest = rest[1:]                  # queue column (only for running/scheduled tasks)
        spec = rest[1] if len(rest) > 1 else ""
        ntask = count_tasks(spec) if spec else 1
        j = jobs.setdefault(jid, {"states": set(), "start": None, "running": 0, "queued": 0,
                                  "tasks": {}})
        j["states"].add(state)
        if state in RUNNING_STATES:
            j["running"] += ntask
            if t and (j["start"] is None or t < j["start"]):
                j["start"] = t
            for tid in expand_tasks(spec):
                j["tasks"][tid] = {"state": state, "host": host, "queue": queue, "start": t}
        else:
            j["queued"] += ntask
            if state != "qw":
                for tid in expand_tasks(spec):
                    j["tasks"][tid] = {"state": state}
    return jobs


def parse_date(s):
    s = " ".join(str(s).split())
    for fmt in ("%a %b %d %H:%M:%S %Y", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S",
                "%m/%d/%Y %H:%M:%S.%f", "%m/%d/%Y %H:%M:%S"):
        try:
            return scc_time(s, fmt)
        except ValueError:
            pass
    return None


SIZE_UNITS = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}


def parse_size(s):
    """qacct sizes ('167.363M', '1.2G', '0.000') -> bytes, or None."""
    m = re.match(r"^\s*([\d.]+)\s*([KMGT]?)", str(s or ""), re.I)
    return round(float(m.group(1)) * SIZE_UNITS[m.group(2).upper()]) if m else None


def num(s, kind=float):
    m = re.match(r"^\s*(-?[\d.]+)", str(s or ""))
    try:
        return kind(float(m.group(1))) if m else None
    except ValueError:
        return None


# SGE `failed` codes worth explaining, and exit statuses from signals (128 + signal).
FAILED_WHY = {
    26: "couldn't open the job's output/log file (does the -o folder exist on the SCC?)",
    27: "couldn't open the job's error file",
    28: "couldn't open the job's input file",
    37: "the scheduler stopped it at a limit (h_rt, or a memory or CPU limit)",
    100: "it ended through a signal (see the exit status)",
}
SIGNAL_WHY = {9: "killed (SIGKILL): a limit such as h_rt or memory, the process reaper, or qdel",
              15: "terminated (SIGTERM)", 6: "aborted (SIGABRT)", 11: "crashed (segmentation fault)",
              24: "CPU time limit reached (SIGXCPU)", 12: "soft run-time limit reached (SIGUSR2)",
              10: "soft limit warning (SIGUSR1)"}


def why_failed(failed, exit_s):
    """A plain explanation of an unsuccessful task, or None."""
    code = num(failed, int) or 0
    reasons = []
    if code and code in FAILED_WHY and code != 100:
        reasons.append(FAILED_WHY[code])
    elif code and code != 100:
        reasons.append("SGE couldn't run it: " + str(failed))
    ex = num(exit_s, int)
    if ex is not None and ex > 128 and ex - 128 in SIGNAL_WHY:
        reasons.append(SIGNAL_WHY[ex - 128])
    elif code == 100:
        reasons.append(FAILED_WHY[100])
    return "; ".join(reasons) or None


def parse_qacct(text):
    """'### ID' + `qacct -j ID` output, repeated -> {id: {'tasks': {tid: rec}, 'error': str}}"""
    jobs, cur, blocks = {}, None, None
    resume = str(resume_exit())

    def close():
        if cur is None:
            return
        tasks = {}
        for b in blocks:
            if "jobnumber" not in b:
                continue
            tid = b.get("taskid", "undefined")
            tid = tid if tid.isdigit() else "1"
            exit_s = (b.get("exit_status", "").split() or ["?"])[0]
            failed = b.get("failed", "0")
            m = re.match(r"[\d.]+", b.get("ru_wallclock", ""))
            if failed.startswith("0") and exit_s == "0":
                state = "ok"
            elif failed.startswith("0") and exit_s == resume and resume != "0":
                state = "stopped"               # saved its work before h_rt: resubmit
            else:
                state = "failed"
            rss_kb = num(b.get("ru_maxrss"))
            rec = {"state": state,
                   "exit": exit_s, "failed": failed,
                   "host": b.get("hostname", "").split(".")[0] or None,
                   "queue": b.get("qname") or None,
                   "qsub": parse_date(b.get("qsub_time", "")),
                   "start": parse_date(b.get("start_time", "")),
                   "end": parse_date(b.get("end_time", "")),
                   "wall": float(m.group(0)) if m else None,
                   "cpu": num(b.get("cpu")),                  # CPU seconds, all processes
                   "slots": num(b.get("slots"), int),
                   "rss": round(rss_kb * 1024) if rss_kb is not None else None,  # largest process
                   "vmem": parse_size(b.get("maxvmem")),      # all processes, virtual
                   "maxvmem": b.get("maxvmem") or None}
            if state == "failed":
                rec["why"] = why_failed(failed, exit_s)
            old = tasks.get(tid)               # a rescheduled task has several records: keep the last
            if old is None or (rec["end"] or 0) >= (old["end"] or 0):
                tasks[tid] = rec
        errs = [ln for ln in lines if ln.strip() and not ln.startswith("=")] if not tasks else []
        jobs[cur] = {"tasks": tasks, "error": " ".join(errs[:2])[:200] if errs else None}

    lines = []
    for line in text.splitlines():
        m = re.match(r"^### (\d+)\s*$", line)
        if m:
            close()
            cur, blocks, lines = m.group(1), [{}], []
            continue
        if cur is None:
            continue
        lines.append(line)
        if line.startswith("====="):
            blocks.append({})
            continue
        kv = re.match(r"^(\w+)\s+(.*?)\s*$", line)
        if kv:
            blocks[-1][kv.group(1)] = kv.group(2)
    close()
    return jobs


# ---------------------------------------------------------------- usage and advice
OMP_CORES = sorted(_OMP_CORES)


def human_bytes(n):
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def requested_memory(script, slots):
    """Bytes requested through '-l mem_per_core=' (times the slots), or None."""
    try:
        text = Path(script).read_text(errors="replace") if script else ""
    except OSError:
        return None
    m = re.search(r"^#\$.*\bmem_per_core=([\d.]+[KMGT]?)", text, re.M | re.I)
    per = parse_size(m.group(1)) if m else None
    return per * max(1, slots or 1) if per else None


def usage(j):
    """What the job's tasks used, from their accounting records (own jobs only)."""
    recs = [r for r in (j.get("tasks") or {}).values() if r.get("wall") is not None]
    if not recs:
        return None
    walls = sorted(r["wall"] for r in recs)
    slots = max([r.get("slots") or 0 for r in recs] + [j.get("slots") or 1])
    # cores busy on average = CPU seconds / wall seconds, for tasks long enough to tell
    loads = sorted(r["cpu"] / r["wall"] for r in recs if r.get("cpu") is not None and r["wall"] >= 60)
    starts = [r["start"] for r in recs if r.get("start")]
    qsubs = [r["qsub"] for r in recs if r.get("qsub")]
    vmem = [v for v in (r.get("vmem") or parse_size(r.get("maxvmem")) for r in recs) if v]   # older records: text
    rss = [r["rss"] for r in recs if r.get("rss")]
    vmem_max, rss_max = (max(vmem) if vmem else None), (max(rss) if rss else None)
    # The peak shown and compared with the request. A GPU job's virtual size counts the address
    # space CUDA reserves, and memory-mapped files (model weights) in full, far above what it
    # uses: GPU jobs take their largest process's resident memory instead, a lower bound when
    # there are several, so a warning that it nears the request is never a false one.
    gpu = bool(j.get("gpus"))
    u = {"tasks": len(recs), "wall_max": walls[-1], "wall_median": walls[len(walls) // 2],
         "hrt": secs(j.get("hrt")) if j.get("hrt") else None, "slots": slots,
         "cores_used": round(loads[len(loads) // 2], 2) if loads else None,
         "cores_used_max": round(loads[-1], 2) if loads else None,
         "wait": round(min(starts) - min(qsubs)) if starts and qsubs else None,
         "vmem_max": vmem_max, "rss_max": rss_max,
         "mem_peak": rss_max if gpu else vmem_max, "mem_kind": "rss" if gpu else "vmem",
         "mem_requested": requested_memory(j.get("script"), slots)}
    return u


def mem_peak(u):
    """(peak bytes or None, 'rss' or 'vmem'): the peak usage() chose; usage kept from before
    mem_peak was recorded has only vmem_max."""
    if "mem_peak" in u:
        return u["mem_peak"], u.get("mem_kind") or "vmem"
    return u.get("vmem_max"), "vmem"


def _round_up_5min(s):
    return int(math.ceil(s / 300.0) * 300)


def advice(j, u):
    """Short suggestions from a finished job's usage: h_rt, cores, memory, failures."""
    if not u:
        return []
    out = []
    recs = list((j.get("tasks") or {}).values())
    hrt = u["hrt"]
    killed = [r for r in recs if (num(r.get("exit"), int) or 0) == 137 or (num(r.get("failed"), int) or 0) == 37]
    at_limit = [r for r in killed if hrt and (r.get("wall") or 0) >= hrt - 60]
    early = [r for r in killed if r not in at_limit]
    if at_limit:
        out.append(f"{len(at_limit)} task(s) reached h_rt {hms(hrt)} and were stopped: raise h_rt (up to "
                   f"limits.max_hrt), or have the work save its progress and stop "
                   f"(exit {resume_exit() or 3}, resume_exit) so a resubmit continues it.")
    peak, kind = mem_peak(u)
    if early:
        of = f" of {human_bytes(u['mem_requested'])} requested" if u["mem_requested"] else ""
        if not peak:
            mem = "memory"
        elif kind == "vmem":
            mem = f"memory (peak {human_bytes(peak)} virtual{of})"
        else:      # a lower bound: the job's other processes add to it
            mem = f"memory (the largest process alone peaked at {human_bytes(peak)}{',' if of else ''}{of})"
        causes = [mem, "more processors than requested"]
        if j.get("gpus"):
            causes.append("GPUs left idle for 2 hours")         # BU's reaper stops those jobs too
        out.append(f"{len(early)} task(s) were killed before h_rt: often {', '.join(causes[:-1])} or "
                   f"{causes[-1]}; see the log.")
    no_log = [r for r in recs if (num(r.get("failed"), int) or 0) == 26]
    if no_log:
        out.append(f"{len(no_log)} task(s) couldn't open their log file: does the -o folder exist on the SCC?")
    other = [r for r in recs if r.get("why") and r not in killed and r not in no_log]
    if other:
        out.append(f"{len(other)} task(s) failed: {other[0]['why']}.")
    ok = [r for r in recs if r.get("state") == "ok"]
    if hrt and ok and len(ok) == len(recs) and hrt >= 3600 and u["wall_max"] < 0.4 * hrt:
        new = max(900, _round_up_5min(1.5 * u["wall_max"] + 900))
        if new < hrt:
            out.append(f"The longest task took {hms(u['wall_max'])} of h_rt {hms(hrt)}: h_rt {hms(new)} would do "
                       "(1.5x + 15 min), and shorter jobs often start sooner.")
    used, slots = u["cores_used"], u["slots"]
    if used is not None and slots:
        if (u["cores_used_max"] or 0) > slots * 1.05:
            out.append(f"Tasks kept up to {u['cores_used_max']:.1f} cores busy but requested {slots}: the SCC stops "
                       "jobs that use more processors than requested. Set OMP_NUM_THREADS=$NSLOTS (the kit's "
                       "scripts also pin tasks to their cores) or request more cores.")
        elif slots > 1 and not j.get("gpus") and u["wall_median"] >= 300 and used < 0.5 * slots:
            want = next(c for c in OMP_CORES if c >= max(1, math.ceil(used * 1.25)))
            if want < slots:
                out.append(f"Tasks kept about {used:.1f} of their {slots} cores busy: -pe omp {want} would do, "
                           "and smaller requests start sooner.")
    if u["mem_requested"] and peak and peak > 0.9 * u["mem_requested"]:
        out.append(f"Peak memory {human_bytes(peak)}{'' if kind == 'vmem' else ' (largest process)'} came within "
                   f"10% of the {human_bytes(u['mem_requested'])} requested: request more (mem_per_core) before "
                   "the data grows.")
    return out


def usage_line(u):
    """One line for status.txt and `scc status`."""
    if not u:
        return ""
    parts = [f"longest {hms(u['wall_max'])}" + (f" of h_rt {hms(u['hrt'])}" if u["hrt"] else "")]
    if u["cores_used"] is not None:
        parts.append(f"~{u['cores_used']:.1f} of {u['slots']} core(s) busy")
    peak, kind = mem_peak(u)
    if peak:
        parts.append(f"peak mem {human_bytes(peak)}" + (" (largest process)" if kind == "rss" else ""))
    if u["wait"] is not None:
        parts.append(f"waited {hms(u['wait'])} to start")
    return " · ".join(parts)


# ---------------------------------------------------------------- subcommands
def cmd_register(a):
    if not JOB_ID.fullmatch(a.id):
        print(f"✗ job ID {a.id!r}: expected digits (as qsub prints them)", file=sys.stderr)
        return 2
    exp, src = expected_seconds(a.script, a.hrt, a.ntasks, a.tc, a.gpus)
    now = time.time()
    with state_rw() as st:
        st["jobs"][a.id] = {
            "id": a.id, "name": a.name, "script": a.script, "submitted": now,
            "expected_s": exp, "expected_src": src, "start": None,
            "expected_end": now + exp, "state": "submitted", "ntasks": a.ntasks,
            "tasks_running": 0, "tasks_queued": a.ntasks, "last_seen": None,
            "finished_at": None, "fetched_at": None,
            "hrt": a.hrt, "slots": a.slots, "gpus": a.gpus, "buyin": bool(a.buyin), "task_spec": a.tasks or None,
            **script_meta(a.script), "tasks": {},
        }
        if a.summary:
            st["jobs"][a.id]["summary"] = a.summary
        if a.remote_dir:                  # where its results are, should remote_dir change (E2-6)
            st["jobs"][a.id]["remote_dir"] = a.remote_dir
    gpu = 0 < a.gpus <= shared_gpus() and not a.buyin       # a job held_back can apply to
    print(f" tracked job {a.id}: expected {hms(exp)} ({src}), ends ~{fmt_t(now + exp)}; {waiting_poll_text(gpu)}")


def cmd_remote_dirs(a):
    """The remote_dir of each finished, unfetched job (one per line, each once): a fetch reads
    them as well as the current remote_dir (review E2-6)."""
    seen = []
    for j in load()["jobs"].values():
        rd = j.get("remote_dir")
        if j["state"] == "finished" and not j.get("fetched_at") and isinstance(rd, str) and rd and rd not in seen:
            seen.append(rd)
    print("\n".join(seen))


def cmd_expect(a):
    exp, src = expected_seconds(a.script, a.hrt, a.ntasks, a.tc, a.gpus)
    print(f" expected {hms(exp)} ({src})")


def cmd_update(a):
    seen = parse_qstat(sys.stdin.read())
    now = time.time()
    unfetched = []
    with state_rw() as st:
        archive_old(st, now)
        st["last_checked"] = now
        st["session_closed"] = None              # qstat output came through ssh: session open
        for jid, j in st["jobs"].items():
            if j["state"] == "finished":
                pass
            elif jid in seen:
                q = seen[jid]
                j["last_seen"] = now
                j["tasks_running"], j["tasks_queued"] = q["running"], q["queued"]
                tasks = j.setdefault("tasks", {})
                for tid, rec in list(tasks.items()):
                    if tid in q["tasks"] or rec.get("state") in FINAL_TASK_STATES:
                        continue
                    if rec.get("state") in RUNNING_STATES:
                        rec["state"], rec["ended_by"] = "ended", now   # left the queue
                    else:
                        del tasks[tid]          # e.g. hqw released: plain queued again
                for tid, rec in q["tasks"].items():
                    old = tasks.get(tid, {})
                    if old.get("start") and rec.get("start"):
                        rec["start"] = min(old["start"], rec["start"])
                    tasks[tid] = {**old, **rec}
                if q["running"]:
                    j["state"] = "r"
                    if q["start"] and (j["start"] is None or q["start"] < j["start"]):
                        j["start"] = q["start"]
                else:
                    err = [s for s in q["states"] if "E" in s]
                    j["state"] = err[0] if err else sorted(q["states"])[0]
                if j["start"]:
                    j["expected_end"] = j["start"] + j["expected_s"]
                else:                                   # still queued: can't end before now + expected
                    j["expected_end"] = max(j["expected_end"], now + j["expected_s"])
            else:
                j["state"] = "finished"
                j["finished_at"] = now
                j["tasks_running"] = j["tasks_queued"] = 0
                for rec in j.get("tasks", {}).values():
                    if rec.get("state") not in FINAL_TASK_STATES:
                        rec["state"], rec["ended_by"] = "ended", now
            if j["state"] == "finished" and (not j["fetched_at"] or j.get("acct_pending")):
                unfetched.append(jid)            # to fetch, or to ask qacct again (D-8)
    print(" ".join(unfetched))


def cmd_acct(a):
    parsed = parse_qacct(sys.stdin.read())
    now = time.time()
    with state_rw() as st:
        for jid, info in parsed.items():
            j = st["jobs"].get(jid)
            if j is None:
                continue
            if info["tasks"]:
                tasks = j.setdefault("tasks", {})
                tasks.update(info["tasks"])
                bad = sum(1 for r in info["tasks"].values() if r["state"] == "failed")
                stop = sum(1 for r in info["tasks"].values() if r["state"] == "stopped")
                ok = len(info["tasks"]) - bad - stop
                j["acct"] = {"ok": ok, "failed": bad, "stopped": stop, "at": now}
                for k in ("acct_error", "acct_pending", "acct_tries"):
                    j.pop(k, None)
                j["usage"] = usage(j)
                j["advice"] = advice(j, j["usage"])
                more = f", {stop} stopped (resubmit to continue)" if stop else ""
                print(f" {jid}: {ok} task(s) ok, {bad} failed{more}")
                if j["usage"]:
                    print(f"   {usage_line(j['usage'])}")
                for tip in j["advice"]:
                    print(f"   -> {tip}")
            else:
                # SGE writes the record when the job ends; on a shared filesystem it can lag
                # behind qstat, so ask again at the next checks before giving up (review D-8)
                j["acct_tries"] = j.get("acct_tries", 0) + 1
                why = info["error"] or "no accounting record"
                if j["acct_tries"] < ACCT_TRIES:
                    j["acct_pending"] = True
                    print(f" {jid}: no accounting record yet ({why}); asked again at the next check")
                else:
                    j.pop("acct_pending", None)
                    j["acct_error"] = why
                    print(f" {jid}: no accounting record ({why})")


def cmd_active(a):
    """Exit 0 with the active jobs' IDs, 1 with none; 2 when the record can't be read (main)."""
    ids = [j["id"] for j in load()["jobs"].values() if j["state"] != "finished"]
    print(" ".join(ids))
    sys.exit(0 if ids else 1)


def cmd_cancel(a):
    """--check: verify ID is an active job of this project and describe it (read-only).
    Otherwise record the qdel (cancelled_at), so the job is shown as cancelled, not failed."""
    if a.check:
        j = load()["jobs"].get(a.id)
        if j is None:
            sys.exit(f"✗ job {a.id} is not tracked by this project (see `scc status`)")
        if j["state"] == "finished":
            sys.exit(f"✗ job {a.id} ({j['name']}) has already finished")
        print(f"{j['name']} ({a.id}): {j['tasks_running']} running, {j['tasks_queued']} queued"
              f"{'  (cancel already requested)' if j.get('cancelled_at') else ''}")
        return
    with state_rw() as st:
        j = st["jobs"].get(a.id)
        if j is None:
            sys.exit(f"✗ job {a.id} is not tracked by this project")
        j.setdefault("cancelled_at", time.time())
    print(f" recorded job {a.id} as cancelled")


def cmd_mark_fetched(a):
    now = time.time()
    with state_rw() as st:
        for jid in a.ids:
            if jid in st["jobs"]:
                st["jobs"][jid]["fetched_at"] = now


def cmd_status(a):
    print(status_text(load()), end="")


def write_status(st=None):
    """.scc/status.txt: the `status` text, for reading without running anything (e.g. by
    Claude Code in a folder opened in Windows). Never raises."""
    try:
        try:
            text = status_text(load() if st is None else st)
        except RecordError as e:
            text = f"✗ {e}\n"
        atomic_write(STATUS_TXT, f"(written {dt.datetime.now():%F %T}; `scc status` prints the same)\n"
                     + text, durable=False)
    except Exception as e:                                 # noqa: BLE001
        print(f"(status.txt not updated: {e})", file=sys.stderr)


def status_text(st):
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _print_status(st)
    return buf.getvalue()


def _print_status(st):
    now = time.time()
    jobs = sorted(st["jobs"].values(), key=lambda j: j["submitted"])
    active = [j for j in jobs if j["state"] != "finished"]
    done = [j for j in jobs if j["state"] == "finished"
            and (not j["fetched_at"] or now - j["finished_at"] < 86400)]

    print(f"SCC jobs (local record, last checked {fmt_t(st.get('last_checked'))})")
    if active:
        print(f"\n{'job':>9}  {'name':<14} {'state':<10} {'tasks r/q':>9}  {'submitted':<11}  "
              f"{'started':<11}  {'expected end':<25}  last seen")
        for j in active:
            tasks = f"{j['tasks_running']}/{j['tasks_queued']}"
            end = f"{fmt_t(j['expected_end'])} ({rel(j['expected_end'], now)})"
            state = "cancelling" if j.get("cancelled_at") else j["state"]
            print(f"{j['id']:>9}  {j['name'][:14]:<14} {state:<10} {tasks:>9}  "
                  f"{fmt_t(j['submitted']):<11}  {fmt_t(j['start']):<11}  {end:<25}  "
                  f"{fmt_t(j['last_seen'])}")
    else:
        print("\nno active jobs")
    if done:
        print("\nfinished (last 24 h or not yet fetched):")
        for j in done:
            f = f"fetched {fmt_t(j['fetched_at'])}" if j["fetched_at"] else "NOT FETCHED"
            ac = j.get("acct")
            if j.get("cancelled_at"):
                res = "  cancelled" + (f", {ac['ok']} ok before cancel" if ac else "")
            else:
                stop = f", {ac['stopped']} stopped (resubmit)" if ac and ac.get("stopped") else ""
                res = f"  {ac['ok']} ok{stop}, {ac['failed']} failed" if ac else ""
            print(f"{j['id']:>9}  {j['name'][:14]:<14} finished ~{fmt_t(j['finished_at'])}  {f}{res}")
            if j.get("usage"):
                print(f"{'':>11}{usage_line(j['usage'])}")
            for tip in j.get("advice") or []:
                print(f"{'':>11}-> {tip}")

    try:
        from . import cluster
        line = cluster.status_line(cluster.load())
    except Exception:                       # noqa: BLE001 (status must never fail over this)
        line = ""
    if line:
        print(f"\nSCC: {line}")

    if watcher_running():
        due, why = next_poll(st, now)
        when = fmt_t(due) + f" ({rel(due, now)}; {POLL_REASONS[why]})" if due else "-"
        print(f"\nwatcher: running; next automatic poll {when}")
    else:
        hint = "  -> run `scc watch --start` (or SCC: Watch Jobs)" if active else ""
        print(f"\nwatcher: not running{hint}")


def waiting(j):
    """In the queue and able to start: not started, held, in error or being cancelled."""
    s = j["state"]
    return (s != "finished" and not j.get("tasks_running") and not j.get("cancelled_at")
            and "E" not in s and "h" not in s)


def share_held(active, shared):
    """GPUs your running tasks hold in your share of the shared GPU queues (SHARED): tasks on those
    queues (SHARED_GPU_QUEUES; a task whose queue isn't known counts too). Not a job asking for
    more than the share, a buy-in job (-l buyin), or a task on a buy-in node (*-pub, a group's own)."""
    held = 0
    for k in active:
        g = k.get("gpus") or 0
        if g <= 0 or g > shared or k.get("buyin"):
            continue
        running = [r for r in (k.get("tasks") or {}).values() if r.get("state") in RUNNING_STATES]
        n = (sum(1 for r in running if r.get("queue") in (None, *SHARED_GPU_QUEUES)) if running
             else k.get("tasks_running") or 0)
        held += g * n
    return held


def held_back(j, active, shared):
    """A waiting GPU job unlikely to start before one of your running jobs ends: its GPUs and
    those your running tasks hold exceed your share of the shared GPU queues (only idle buy-in
    GPUs could take it sooner). Only once the watcher has seen it in the queue (so a rejected
    job, Eqw, shows at once), and only when every GPU record is from 1.3.1 or later, which
    records -l buyin. (as heldBack in the extension's model.js)"""
    need = j.get("gpus") or 0
    if need <= 0 or need > shared or j.get("buyin") or not j.get("last_seen"):
        return False
    if any("buyin" not in k for k in active if k.get("gpus")):
        return False                     # recorded before 1.3.1: buy-in jobs can't be told apart
    held = share_held(active, shared)
    return held > 0 and held + need > shared


POLL_REASONS = {"queue": "a job is waiting to start", "end": "a job may finish soon",
                "long": "routine check", "cancel": "a cancelled job is leaving",
                "acct": "a finished job's accounting record isn't written yet"}
ACCT_TRIES = 3                  # qacct is asked this many times before "no accounting record"


def next_poll(st, now):
    """(due, reason) of the next automatic poll, or (None, None) with no active jobs.
    The earliest of: every QUEUE_POLL_SEC while a job waits in the queue (for its first
    QUEUE_FAST after submit; after that every MIN_INTERVAL, or QUEUE_POLL_SEC if longer, so
    long waits don't load the scheduler), unless it is held back (held_back: unlikely to start
    before your running jobs free GPUs, so their ends are what to watch); every 5 min from
    LEAD before the earliest expected end; every LONG_POLL_MIN. All are counted from the
    last automatic poll. A closed SSH session slows every rate to 5 min."""
    active = [j for j in st["jobs"].values() if j["state"] != "finished"]
    last = st.get("last_auto_poll") or 0
    if not active:
        if any(j.get("acct_pending") for j in st["jobs"].values()):   # ask qacct again shortly
            return max(last + MIN_INTERVAL, now), "acct"
        return None, None
    queue_s, long_s = poll_settings()
    end = min(j["expected_end"] for j in active) - LEAD
    options = [(max(end, last + MIN_INTERVAL), "end")]
    if long_s > 0:
        options.append((last + long_s, "long"))
    shared = shared_gpus()
    waits = [j for j in active if waiting(j) and not held_back(j, active, shared)]
    if long_s <= 0 and any(waiting(j) and held_back(j, active, shared) for j in active):
        options.append((last + HELD_POLL, "long"))   # its job may end early, or idle buy-in GPUs take it
    if waits:
        fresh = any(now - (j.get("submitted") or 0) < QUEUE_FAST for j in waits)
        options.append((last + (queue_s if fresh else max(queue_s, MIN_INTERVAL)), "queue"))
    cancelled = [j["cancelled_at"] for j in active if j.get("cancelled_at")]
    if cancelled:                   # a qdel'd job leaves within moments: look again soon
        options.append((max(min(cancelled) + 120 * SCALE, last + queue_s), "cancel"))
    due, why = min(options)
    if st.get("session_closed"):    # nothing to gain from trying every minute
        due = max(due, last + MIN_INTERVAL)
    return max(due, now), why           # overdue (e.g. never polled yet) means now


def next_due(st, now):
    return next_poll(st, now)[0]


# ---------------------------------------------------------------- dashboard
def find_logs(j):
    """Existing local log files of a job -> [{'path': relative to the dashboard, 'task'}]."""
    logs = ROOT / "logs"
    if not logs.is_dir():
        return []
    name, jid = j.get("name", "?"), j["id"]
    found = {}
    p = logs / f"{name}.{jid}.log"
    if p.is_file():
        found[p] = None
    tids = expand_tasks(j.get("task_spec")) if j.get("task_spec") else []
    for tid in tids[:2000]:
        for p in (logs / f"{name}.{jid}.{tid}.log", logs / f"{name}.{tid}.log"):
            if p.is_file():
                found.setdefault(p, tid)
                break
    return [{"path": os.path.relpath(p, DASHBOARD.parent).replace(os.sep, "/"), "task": t}
            for p, t in found.items()]


def dashboard_data(st, now):
    jobs = []
    for j in sorted(st["jobs"].values(), key=lambda j: j["submitted"]):
        if (j["state"] == "finished" and j.get("fetched_at")
                and now - (j.get("finished_at") or 0) > DASH_KEEP):
            continue
        jobs.append({**j, "logs": find_logs(j)})
    try:
        hb = float(HEARTBEAT.read_text())
    except (OSError, ValueError):
        hb = None
    return {"project": ROOT.name, "generated": now, "last_checked": st.get("last_checked"),
            "session_closed": st.get("session_closed"),
            # the page's watcher check needs both: the heartbeat when it was written, and its age
            "heartbeat": hb, "heartbeat_max": HEARTBEAT_MAX, "page_max": PAGE_MAX, "next_due": next_due(st, now),
            "poll": {**dict(zip(("queue_s", "long_s"), (x / SCALE for x in poll_settings()), strict=True)),
                     "min_s": MIN_INTERVAL / SCALE, "fast_s": QUEUE_FAST / SCALE},
            "jobs": jobs}


def write_dashboard(st=None, explicit=False):
    """Rewrite .scc/dashboard.html from the record. Never raises: tracking matters more."""
    if not explicit and not DASH_TEMPLATE.is_file():
        return False             # older install without the template: stay quiet
    try:
        if st is None:
            st = load()
        data = json.dumps(dashboard_data(st, time.time()), separators=(",", ":"))
        data = data.replace("<", chr(92) + "u003c")       # no '</script>' inside the page
        html = DASH_TEMPLATE.read_text(encoding="utf-8").replace("__SCC_DATA__", data, 1)
        atomic_write(DASHBOARD, html, durable=False)
        return True
    except Exception as e:                                 # noqa: BLE001
        print(f"(dashboard not updated: {e})", file=sys.stderr)
        return False


def open_file(p):
    if os.name == "nt":
        os.startfile(p)                                    # noqa: S606 (Windows only)
        return
    if in_wsl():                      # hand the file to Windows' default browser
        win = subprocess.run(["wslpath", "-w", str(p)], capture_output=True, text=True).stdout.strip()
        subprocess.run(["explorer.exe", win], capture_output=True)   # exits 1 even on success
        return
    webbrowser.open(p.resolve().as_uri())


def cmd_dashboard(a):
    if not write_dashboard(explicit=True):
        sys.exit(1)
    print(f" dashboard: {DASHBOARD}")
    if a.open:
        open_file(DASHBOARD)


def run(cmd_env, default):
    cmd = test_hook(cmd_env)
    # SCC_BATCH=1: ssh may only use an open session, never try a login (nobody can type a
    # password or answer Duo here, and failed attempts could count against the account)
    p = subprocess.Popen(cmd if cmd else default, shell=bool(cmd), cwd=ROOT,
                         env={**os.environ, "SCC_BATCH": "1"}, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    while True:                      # keep the heartbeat fresh during a long fetch
        try:
            out, _ = p.communicate(timeout=TICK)
            break
        except subprocess.TimeoutExpired:   # retrying communicate() loses no output
            beat()
    return p.returncode == 0, (out or "").strip()


def show(out):
    if out:
        print("    " + out.replace("\n", "\n    "), flush=True)


def test_hook(name):
    """A command replacing one of the watcher's (tests only: needs SCC_TESTING=1), or None."""
    return os.environ.get(name) if os.environ.get("SCC_TESTING") == "1" else None


def ssh_open():
    cmd = test_hook("SCC_WATCH_SSH_CHECK_CMD")
    if cmd:
        return subprocess.run(cmd, shell=True, cwd=ROOT).returncode == 0
    host = conf("SCC_HOST", "scc")
    return subprocess.run(["ssh", "-O", "check", host], capture_output=True).returncode == 0


def cmd_watch(a):
    WATCH_LOCK.parent.mkdir(parents=True, exist_ok=True)
    lk = open(WATCH_LOCK, "a")
    try:
        fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("watcher already running")
        return
    queue_s, long_s = poll_settings()
    log(f"watcher started (pid {os.getpid()}; polls every {queue_s:.0f} s while a job waits "
        f"(every {max(queue_s, MIN_INTERVAL):.0f} s once it has waited {QUEUE_FAST:.0f} s; not for a GPU job "
        f"your running jobs' GPUs hold back), "
        f"every {MIN_INTERVAL:.0f} s from {LEAD:.0f} s before an expected end, "
        f"else every {long_s:.0f} s)")
    try:
        while True:
            watch_loop()
            # A submit between "nothing left" and releasing the lock saw a watcher running and
            # started none: look once more after letting go, and carry on if a job arrived (R-3).
            fcntl.flock(lk, fcntl.LOCK_UN)
            if not has_work(load()):
                break
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                break                       # another watcher took over
            log("a job arrived while the watcher was stopping; carrying on")
    finally:
        with contextlib.suppress(OSError):
            HEARTBEAT.unlink()
        write_dashboard()                  # shows the watcher as stopped right away


def has_work(st):
    """Anything the watcher is still needed for: active, unfetched or awaiting accounting."""
    return any(j["state"] != "finished" or not j.get("fetched_at") or j.get("acct_pending")
               for j in st["jobs"].values())


def snapshot(st):
    """What a poll can change that's worth a log line: each job's state and task counts."""
    return {jid: (j["state"], j.get("tasks_running"), j.get("tasks_queued"))
            for jid, j in st["jobs"].items()}


def wait_until(t):
    """Sleep until t, at most TICK (heartbeat), but wake early when the record changes,
    e.g. a new submission, so a queued job gets its first poll right away."""
    try:
        seen = STATE.stat().st_mtime
    except OSError:
        seen = None
    end = time.time() + max(1.0, min(TICK, t - time.time()))
    while time.time() < end:
        time.sleep(min(2.0, max(0.1, end - time.time())))
        try:
            if STATE.stat().st_mtime != seen:
                return
        except OSError:
            pass


def fetch_retry_delay(failures):
    """Seconds before the watcher's next fetch attempt after `failures` failed ones in a row:
    MIN_INTERVAL, doubling up to an hour (review R2-1)."""
    return min(3600.0, MIN_INTERVAL * 2 ** max(0, failures - 1))


def watch_loop():
    next_fetch_retry = 0
    fetch_failures = 0
    announced = None
    rate = None
    while True:
        beat()
        st = load()
        now = time.time()
        active = [j for j in st["jobs"].values() if j["state"] != "finished"]
        unfetched = [j["id"] for j in st["jobs"].values()
                     if j["state"] == "finished" and not j["fetched_at"]]
        pending = [j["id"] for j in st["jobs"].values() if j.get("acct_pending")]
        if not active and not unfetched and not pending:
            log("no jobs left to track; watcher exiting")
            return

        if unfetched and now >= next_fetch_retry:       # e.g. an earlier fetch failed
            if not ssh_open():
                # As for polling: with no session, each fetch would be a fresh login that nobody
                # can answer (password, Duo), and failed logins count against the account. Wait
                # for the next session instead (review R2-1).
                if not st.get("session_closed"):
                    log("SCC session closed - finished job(s) "
                        f"{' '.join(unfetched)} are fetched once you run `scc session`")
                    with state_rw() as s:
                        s["session_closed"] = s.get("session_closed") or time.time()
                next_fetch_retry = now + MIN_INTERVAL
                continue
            log(f"fetching for finished job(s) {' '.join(unfetched)}")
            ok, out = run("SCC_WATCH_FETCH_CMD", [sys.executable, "-m", "scc_kit", "fetch"])
            show(out)
            if ok:
                fetch_failures = 0
                with state_rw() as s:
                    for jid in unfetched:
                        if jid in s["jobs"]:
                            s["jobs"][jid]["fetched_at"] = time.time()
                    s["session_closed"] = None
                    s.pop("fetch_failed_at", None)
                    s.pop("fetch_error", None)
                log("fetched")
            else:
                fetch_failures += 1
                wait = fetch_retry_delay(fetch_failures)
                log(f"fetch failed; will retry in {wait / 60:.0f} min")
                next_fetch_retry = now + wait
                lines = [ln for ln in (out or "").splitlines() if ln.strip()]
                with state_rw() as s:        # for the status bar: fetches are failing (X2-8)
                    s["fetch_failed_at"] = time.time()
                    s["fetch_error"] = lines[-1][:300] if lines else "fetch failed"
            continue

        due, why = next_poll(st, now)
        if why != rate and why is not None:          # e.g. "polling every 60 s: a job is waiting to start"
            queue_s, long_s = poll_settings()
            every = {"queue": f"every {queue_s:.0f} s", "end": f"every {MIN_INTERVAL / 60:.0f} min",
                     "long": f"every {long_s / 60:.0f} min", "cancel": "once more shortly",
                     "acct": f"in {MIN_INTERVAL / 60:.0f} min"}[why]
            log(f"polling {every}: {POLL_REASONS[why]}")
            rate = why
        if due is not None and now >= due:
            closed = not ssh_open()
            if not closed:
                before = snapshot(st)
                ok, out = run("SCC_WATCH_QUEUE_CMD", [sys.executable, "-m", "scc_kit", "queue"])
                if not ok:
                    log("polling queue: failed")
                    show(out)
                elif snapshot(load()) != before:                # log the queue when it changed
                    log("polling queue")
                    show(out)
                elif why != "queue":                            # quiet while waiting each minute
                    log("polling queue: no change")
            else:
                log("SCC session closed - run `scc session` (or SCC: Open Session) to log in")
            with state_rw() as s:
                s["last_auto_poll"] = time.time()
                s.pop("next_auto_poll", None)                   # older records' schedule field
                # for the status bar: when the session was first found closed (None = open)
                s["session_closed"] = (s.get("session_closed") or time.time()) if closed else None
            announced = None
            continue
        if due is not None and due != announced and due - now > 120:
            log(f"next poll at {fmt_t(due)} ({rel(due, now)})")
            announced = due
        wait_until(due if due is not None else now + TICK)


def cmd_start(a):
    if watcher_running():
        print(" watcher already running")
        return
    WATCH_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(WATCH_LOG, "a") as out:
        subprocess.Popen([sys.executable, "-m", "scc_kit", "watch"], cwd=ROOT,
                         stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         start_new_session=True)
    print(f" watcher started in the background (log: {WATCH_LOG.relative_to(ROOT)})")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="scc", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("register", "expect"):
        p = sub.add_parser(name)
        if name == "register":
            p.add_argument("--id", required=True)
            p.add_argument("--name", default="?")
        p.add_argument("--script", required=True)
        p.add_argument("--hrt", default="")
        p.add_argument("--ntasks", type=int, default=1)
        p.add_argument("--tc", type=int, default=1)
        p.add_argument("--gpus", type=int, default=0)
        if name == "register":
            p.add_argument("--tasks", default="", help="the -t spec (empty for a single job)")
            p.add_argument("--slots", type=int, default=1)
            p.add_argument("--summary", default="", help="instead of the script's SUMMARY line")
            p.add_argument("--remote-dir", default="", help="the remote_dir it was submitted to")
            p.add_argument("--buyin", type=int, default=0, help="1: it requested -l buyin (the GPU share doesn't apply)")
    sub.add_parser("update")
    sub.add_parser("acct")
    p = sub.add_parser("mark-fetched")
    p.add_argument("--ids", nargs="*", default=[])
    p = sub.add_parser("cancel")
    p.add_argument("--id", required=True)
    p.add_argument("--check", action="store_true", help="only verify the job is active (read-only)")
    p = sub.add_parser("dashboard")
    p.add_argument("--open", action="store_true", help="open it in the default browser")
    for name in ("status", "active", "watch", "start", "remote-dirs"):
        sub.add_parser(name)
    a = ap.parse_args(argv)
    if fcntl is None and a.cmd not in ("status", "active", "expect", "dashboard") \
            and not (a.cmd == "cancel" and a.check):
        sys.exit(f"error: 'scc {a.cmd}' needs Linux file locks: run it inside WSL "
                 f"(only 'status', 'active', 'dashboard', 'expect' and 'cancel --check' run on Windows Python)")
    run = {"register": cmd_register, "expect": cmd_expect, "update": cmd_update,
           "acct": cmd_acct, "mark-fetched": cmd_mark_fetched, "cancel": cmd_cancel,
           "active": cmd_active, "status": cmd_status,
           "dashboard": cmd_dashboard, "watch": cmd_watch, "start": cmd_start,
           "remote-dirs": cmd_remote_dirs}[a.cmd]
    try:
        return run(a) or 0
    except RecordError as e:
        print(f"✗ {e}", file=sys.stderr)
        # `active` says 1 for "no active jobs": an unreadable record must not look like that,
        # or a submit goes ahead and its job is never tracked (review D2-1)
        return 2 if a.cmd == "active" else 1


if __name__ == "__main__":
    sys.exit(main())
