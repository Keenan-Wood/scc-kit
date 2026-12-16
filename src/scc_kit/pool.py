#!/usr/bin/env python3
"""scc_pool: a worker pool for SCC array jobs (see README "Worker pools and checkpoints").

Every array task runs one *worker*. It claims the next unfinished unit of a units file that
suits its device, runs it, and repeats while the next unit fits in its time budget. So
whichever resource starts first does the work, a CPU array and a GPU array can share one
queue, and resubmitting a job runs only what is missing.

Units file (``jobs/NAME.units``): one unit per line, ``<where> <kind> <command>``, in
priority order; ``#`` comments and blank lines are skipped.

- ``where``: ``cpu`` or ``gpu`` (only workers of that device take it), or ``any``;
- ``kind``: the label its time estimate is kept under (``--est kind=MIN``; ``--kinds``);
- ``command``: one shell command, run from the project root; outputs go under ``results/``.

**Claims.** A worker claims a unit by creating the folder ``<claims>/<slug>`` and, exclusively
(O_EXCL, atomic on NFS even when a request is retransmitted), its ``owner.json``: the worker
that creates owner.json owns the claim; on exit 0 it
writes ``done.json`` there. A nonzero exit writes ``<slug>.fail<N>.json`` and releases the
claim, so another worker retries it; after ``--attempts`` failures the unit is skipped. A
claim older than ``--stale-hours`` (default: MAX_HRT + 30 min) without ``done.json``
belongs to a task that was killed and is released. Claims default to
``results/.pool/<units file name>/``: on the SCC they persist between submits, and
fetching copies them back so that ``status`` can report progress locally.

**Budget.** A worker takes a unit only if its elapsed minutes plus the unit's estimate fit
in ``--budget``. The estimate is ``--est kind=MIN`` until the worker has timed a unit of
that kind, then 1.2 x the longest it ran; with ``--est-floor`` the given value stays a lower
bound (for units whose times vary widely).

**Checkpoints.** Each unit gets ``SCC_DEADLINE`` (epoch seconds: worker start +
``--deadline``), ``SCC_DEVICE``, ``SCC_POOL_SLOT`` and ``SCC_POOL_UNIT``. A unit that saves
its state and stops before the deadline exits with RESUME_EXIT (3, the ``resume_exit`` setting): its
claim is released without counting as a failure (``<slug>.stopped<N>.json``), the worker
takes no more units, and exits 3 itself, which the kit shows as "stopped · resubmit". Other
workers of the same job leave that unit alone (they are as near their deadlines); the
resubmitted job continues it.

**Exit status.** A worker exits 1 when a unit has failed out (``--attempts`` failures), or
when its own units failed and it finished none, so the job shows as failed rather than ok;
otherwise 3 if a unit stopped at the deadline, else 0.

Log lines: ``=== start <command>``, the command's output, ``=== exit N after S s |
<command>``, and at the end ``=== worker done: ...``.

    python3 "$SCC_KIT/scc_pool.py" run --units jobs/sweep.units --device cpu --budget 4:00 \\
        --deadline 5:30 --est "run=30 big=90" [--est-floor] [--kinds run] [--slots 1]
    python3 "$SCC_KIT/scc_pool.py" claim results/sweep/claims case_17   # exit 0: yours, 1: taken
    python3 "$SCC_KIT/scc_pool.py" release results/sweep/claims case_17
    scc pool status --units jobs/sweep.units                       # local, read-only
    scc pool check --units jobs/sweep.units                        # local, read-only

In jobs this file is $SCC_KIT/scc_pool.py: submitting uploads it with the kit's other job-side
files to REMOTE_DIR/.scc-kit/<version>/ and passes that folder to the job as $SCC_KIT. Its
settings come from the environment: SCC_RESUME_EXIT and SCC_MAX_HRT in jobs, RESUME_EXIT and
MAX_HRT when run through `scc`.

Standard library only (Python 3.8+), so it runs under the SCC's ``module load python3``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WHERE = {"gpu": ("gpu", "any"), "cpu": ("cpu", "any")}  # what each device takes
SAFETY = 1.2  # observed minutes x this, as the estimate of the next unit of the kind
# A unit that ends sooner did no real work (its results exist, or another worker had claimed
# its pieces), so its time says nothing about the next one.
MIN_TIMED_S = 60.0


# ---------------------------------------------------------------- settings
def conf(key: str, default: str) -> str:
    """A setting from the environment: SCC_<KEY> (as qsub passes it to jobs), else <KEY> (as
    the scc command passes it), else ``default``."""
    return os.environ.get("SCC_" + key) or os.environ.get(key) or default


def resume_exit() -> int:
    """RESUME_EXIT: a unit's 'saved and stopped, resubmit' exit status (0 = off)."""
    try:
        return int(conf("RESUME_EXIT", "3"))
    except ValueError:
        return 3


def hms_minutes(text: str) -> float:
    """``H:MM``, ``H:MM:SS`` or plain minutes, as minutes."""
    parts = text.strip().split(":")
    if len(parts) == 1:
        return float(parts[0])
    if len(parts) == 2:
        return 60 * int(parts[0]) + int(parts[1])
    if len(parts) == 3:
        return 60 * int(parts[0]) + int(parts[1]) + int(parts[2]) / 60
    raise ValueError(f"expected H:MM or minutes, got {text!r}")


def default_stale_hours() -> float:
    """Longer than any task may run: MAX_HRT + 30 min."""
    try:
        return hms_minutes(conf("MAX_HRT", "12:00:00")) / 60 + 0.5
    except ValueError:
        return 12.5


def fmt_min(minutes: float) -> str:
    return f"{int(minutes) // 60}:{int(minutes) % 60:02d}"


# ---------------------------------------------------------------- units
class Unit:
    """One line of the units file."""

    def __init__(self, where: str, kind: str, command: str, line: int) -> None:
        self.where, self.kind, self.command, self.line = where, kind, command, line

    @property
    def slug(self) -> str:
        """Folder-safe name of the unit, from the first 120 characters of its command."""
        cmd = re.sub(r"^python3?\s+(scripts/)?", "", self.command)
        return re.sub(r"[^A-Za-z0-9]+", "-", cmd).strip("-")[:120]


def read_units(path: Path) -> Tuple[List[Unit], List[str]]:
    """The units of ``path`` in file order, and the problems found (empty if none)."""
    units: List[Unit] = []
    problems: List[str] = []
    data = path.read_bytes()
    if b"\r" in data:
        problems.append(f"{path} has Windows (CRLF) line endings: each command would end in a "
                        "stray CR on the SCC; switch it to LF")
    for n, raw in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split(maxsplit=2)
        if len(fields) < 3:
            problems.append(f"{path}:{n}: expected '<where> <kind> <command>': {line}")
            continue
        where, kind, command = fields
        if where not in ("cpu", "gpu", "any"):
            problems.append(f"{path}:{n}: 'where' must be cpu, gpu or any, not {where!r}")
            continue
        units.append(Unit(where, kind, command, n))
    seen: Dict[str, Unit] = {}
    for u in units:
        if u.slug in seen:
            problems.append(
                f"{path}:{u.line}: same claim name as line {seen[u.slug].line} (the first 120 "
                "characters of the command); put what differs first")
        else:
            seen[u.slug] = u
    return units, problems


def default_claims(units: Path) -> Path:
    return Path("results/.pool") / units.stem


# ---------------------------------------------------------------- claims
def who(device: str = "-", slot: int = 0) -> Dict[str, Any]:
    """Who holds a claim: job, array task, host, device, slot and time."""
    return {
        "job": os.environ.get("JOB_ID", "local"),
        "task": task if (task := os.environ.get("SGE_TASK_ID", "")).isdigit() else "-",   # "undefined": single job
        "host": socket.gethostname(),
        "device": device,
        "slot": slot,
        "time": time.time(),
    }


def release_stale(folder: Path, stale_s: float, done_file: Optional[str] = "done.json") -> None:
    """Rename a claim older than ``stale_s`` (without ``done_file``): its task was killed."""
    try:
        age = time.time() - folder.stat().st_mtime
    except OSError:
        return
    if age > stale_s and not (done_file and (folder / done_file).is_file()):
        # rename is atomic: if two workers try, one wins and the other finds no folder
        with contextlib.suppress(OSError):
            folder.rename(folder.with_name(f"{folder.name}.stale{int(time.time())}"))
            print(f"=== stale claim released: {folder}", flush=True)


def take(folder: Path, owner: Dict[str, Any]) -> bool:
    """Own the claim folder: whoever creates its owner.json first (O_EXCL). The mkdir alone
    can't decide it on NFS, where a retransmitted mkdir may tell its own creator 'exists'."""
    try:
        folder.mkdir()
    except FileExistsError:
        pass                                    # someone's claim, or ours on a retransmit
    try:
        fd = os.open(str(folder / "owner.json"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    except FileNotFoundError:                   # renamed away as stale meanwhile
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(owner))
    return True


def check_key(key: str) -> None:
    """A claim key names one folder directly under the claims folder: never '', '.' or '..'."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", key) or key in (".", ".."):
        raise ValueError(f"claim key must be letters, digits, '.', '_' or '-': {key!r}")


def claim(claims: Path, key: str, stale_hours: Optional[float] = None,
          device: str = "-") -> bool:
    """Claim ``key`` under ``claims`` for this process; False if someone else holds it.

    For pieces of work that two units can both name (GPU blocks and CPU singles of the same
    cases): claim each piece inside the unit, after checking its own result, and
    :func:`release` the pieces it did not finish. A claim stays after the work is done; the
    caller's own result is the done marker.
    """
    check_key(key)
    claims.mkdir(parents=True, exist_ok=True)
    folder = claims / key
    stale = default_stale_hours() if stale_hours is None else stale_hours
    release_stale(folder, stale * 3600, done_file=None)  # pieces keep no done.json
    return take(folder, who(device))


def release(claims: Path, key: str) -> None:
    """Give up a claim of :func:`claim` (its work was not finished). The key is checked as in
    :func:`claim`, so an empty or unset key can't remove the claims folder itself."""
    check_key(key)
    folder = claims / key
    if folder.resolve().parent != claims.resolve():
        raise ValueError(f"claim key {key!r} is not a folder directly under {claims}")
    shutil.rmtree(folder, ignore_errors=True)


class Queue:
    """The claims of one units file, shared by every worker through the filesystem."""

    def __init__(self, claims: Path, attempts: int, stale_hours: float) -> None:
        self.claims = claims
        self.attempts = attempts
        self.stale_s = stale_hours * 3600
        self._snap = None  # type: Optional[Tuple[set, Dict[str, int], Dict[str, int]]]
        # units seen done: done never reverts while a worker runs, so each is looked up once
        # instead of once per pass (O(units^2) metadata calls on the shared disk; review R2-3)
        self._done = set()  # type: set

    def refresh(self) -> None:
        """List the claims folder once for a pass over the units (one directory read instead
        of a glob per unit on the shared filesystem); clear() goes back to live checks."""
        try:
            names = set(os.listdir(str(self.claims)))
        except OSError:
            names = set()
        fails = {}  # type: Dict[str, int]
        stops = {}  # type: Dict[str, int]
        for n in names:
            m = re.match(r"(.+)\.(fail|stopped)\d+\.json$", n)
            if m:
                d = fails if m.group(2) == "fail" else stops
                d[m.group(1)] = d.get(m.group(1), 0) + 1
        self._snap = (names, fails, stops)

    def clear(self) -> None:
        self._snap = None

    def done(self, unit: Unit) -> bool:
        if unit.slug in self._done:
            return True
        if self._snap is not None and unit.slug not in self._snap[0]:
            return False
        if (self.claims / unit.slug / "done.json").is_file():
            self._done.add(unit.slug)
            return True
        return False

    def failures(self, unit: Unit) -> int:
        if self._snap is not None:
            return self._snap[1].get(unit.slug, 0)
        return len(list(self.claims.glob(f"{unit.slug}.fail*.json")))

    def stops(self, unit: Unit) -> int:
        if self._snap is not None:
            return self._snap[2].get(unit.slug, 0)
        return len(list(self.claims.glob(f"{unit.slug}.stopped*.json")))

    def stopped_in_job(self, unit: Unit, job: str) -> bool:
        """Whether the unit stopped at a deadline in job ``job``: another worker of the same
        job is just as near its own deadline, so the unit waits for the resubmit."""
        if self._snap is not None and not self._snap[2].get(unit.slug):
            return False
        for path in self.claims.glob(f"{unit.slug}.stopped*.json"):
            try:
                if str(json.loads(path.read_text(encoding="utf-8")).get("job")) == job:
                    return True
            except (OSError, ValueError):
                continue
        return False

    def claimed(self, unit: Unit) -> bool:
        return (self.claims / unit.slug).is_dir() and not self.done(unit)

    def claim(self, unit: Unit, owner: Dict[str, Any]) -> bool:
        """Claim the unit for ``owner``; False if it is done, failed out, or claimed."""
        if self.done(unit) or self.failures(unit) >= self.attempts:
            return False
        self.claims.mkdir(parents=True, exist_ok=True)
        release_stale(self.claims / unit.slug, self.stale_s)
        return take(self.claims / unit.slug, owner)

    def finish(self, unit: Unit, owner: Dict[str, Any], code: int, seconds: float,
               stopped: bool) -> int:
        """Record the outcome: done.json, or a stop/failure marker and the claim released.
        Returns the number of this stop or failure (0 when done)."""
        record = dict(owner, exit=code, seconds=round(seconds, 1))
        folder = self.claims / unit.slug
        if code == 0:
            (folder / "done.json").write_text(json.dumps(record), encoding="utf-8")
            self._done.add(unit.slug)
            return 0
        what = "stopped" if stopped else "fail"
        n = (self.stops(unit) if stopped else self.failures(unit)) + 1
        (self.claims / f"{unit.slug}.{what}{n}.json").write_text(json.dumps(record),
                                                                 encoding="utf-8")
        shutil.rmtree(folder, ignore_errors=True)
        return n

    def fail_jobs(self, unit: Unit) -> set:
        """The jobs whose workers recorded a failure of the unit."""
        jobs = set()
        for path in self.claims.glob(f"{unit.slug}.fail*.json"):
            try:
                jobs.add(str(json.loads(path.read_text(encoding="utf-8")).get("job")))
            except (OSError, ValueError):
                pass
        return jobs


# ---------------------------------------------------------------- worker
def parse_est(values: List[str]) -> Dict[str, float]:
    """``--est`` values (``kind=MIN``, several per value separated by spaces or commas)."""
    est: Dict[str, float] = {}
    for value in values:
        for item in re.split(r"[\s,]+", value.strip()):
            if not item:
                continue
            kind, sep, minutes = item.partition("=")
            if not sep or not kind:
                raise ValueError(f"--est expects kind=MIN, got {item!r}")
            est[kind] = float(minutes)
    return est


class Worker:
    """Runs units of the queue that suit its device, within its time budget."""

    def __init__(self, args: argparse.Namespace) -> None:
        kinds = set(k for k in re.split(r"[\s,]+", args.kinds) if k) if args.kinds else None
        units, problems = read_units(args.units)
        if problems:
            raise SystemExit("✗ " + "\n✗ ".join(problems))
        self.units = [u for u in units
                      if u.where in WHERE[args.device] and (kinds is None or u.kind in kinds)]
        stale = default_stale_hours() if args.stale_hours is None else args.stale_hours
        self.queue = Queue(args.claims or default_claims(args.units), args.attempts, stale)
        self.device = args.device
        self.budget = hms_minutes(args.budget)
        self.est = parse_est(args.est)
        self.est_floor = args.est_floor
        self.resume = resume_exit()
        self.start_wall = time.time()
        self.start = time.monotonic()
        self.deadline = (self.start_wall + 60 * hms_minutes(args.deadline)
                         if args.deadline else None)
        self.longest: Dict[str, float] = {}
        self.failed: set = set()  # units this worker failed: left to another worker
        self.failed_out: set = set()  # units whose last allowed attempt failed in this worker
        self.job = who()["job"]
        self.lock = threading.Lock()
        self.ran = 0
        self.ok = 0
        self.stopped = 0
        self.stop_reason = "no unit left"

    def minutes(self) -> float:
        return (time.monotonic() - self.start) / 60

    def estimate(self, kind: str) -> float:
        """``--est`` until this worker has timed one; then 1.2 x its longest (see docstring)."""
        guess = self.est.get(kind, 0.0)
        if kind in self.longest:
            measured = SAFETY * self.longest[kind]
            return max(guess, measured) if self.est_floor else measured
        return guess

    def next_unit(self, owner: Dict[str, Any]) -> Optional[Unit]:
        """Claim the first unit that is free and fits in the budget."""
        with self.lock:
            if self.stopped:
                self.stop_reason = "a unit stopped at the deadline"
                return None
            self.queue.refresh()             # one listing of the claims for this pass
            try:
                for unit in self.units:
                    if unit.slug in self.failed or self.queue.stopped_in_job(unit, owner["job"]):
                        continue
                    if self.minutes() + self.estimate(unit.kind) > self.budget:
                        if not self.queue.done(unit):
                            self.stop_reason = "budget"
                        continue
                    if self.queue.done(unit) or self.queue.failures(unit) >= self.queue.attempts:
                        continue
                    self.queue.clear()       # the claim itself checks live
                    if self.queue.claim(unit, owner):
                        return unit
                    self.queue.refresh()
            finally:
                self.queue.clear()
        return None

    def run_slot(self, slot: int) -> None:
        while True:
            owner = who(self.device, slot)
            unit = self.next_unit(owner)
            if unit is None:
                return
            env = dict(os.environ, SCC_DEVICE=self.device, SCC_POOL_SLOT=str(slot),
                       SCC_POOL_UNIT=unit.slug)
            if self.deadline is not None:
                env["SCC_DEADLINE"] = str(int(self.deadline))
            print(f"=== start {unit.command}", flush=True)
            t0 = time.monotonic()
            code = subprocess.call(["bash", "-c", unit.command], stdin=subprocess.DEVNULL,
                                   env=env)
            seconds = time.monotonic() - t0
            stopped = self.resume != 0 and code == self.resume
            n = self.queue.finish(unit, owner, code, seconds, stopped)
            print(f"=== exit {code} after {seconds:.0f} s | {unit.command}", flush=True)
            if stopped:
                print("=== stopped before the deadline: it saved its work; resubmit to continue",
                      flush=True)
            with self.lock:
                self.ran += 1
                if stopped:
                    self.stopped += 1
                elif code != 0:
                    self.failed.add(unit.slug)
                    if n >= self.queue.attempts:
                        self.failed_out.add(unit.slug)
                else:
                    self.ok += 1
                    if seconds >= MIN_TIMED_S:
                        self.longest[unit.kind] = max(self.longest.get(unit.kind, 0.0),
                                                      seconds / 60)

    def exit_status(self) -> int:
        """1 if this worker's attempt failed a unit out, or a unit failed out in an earlier job
        (the pool can't finish), or this worker's units failed and it finished none; else
        RESUME_EXIT if a unit stopped at the deadline; else 0. Sets stop_reason to match.
        A unit another worker of this job failed out fails that worker's task only, so the job
        reads "1 failed" for one failed unit, not every later worker (review D2-3)."""
        out = [u for u in self.units if u.slug in self.failed_out]
        out += [u for u in self.units if u.slug not in self.failed_out and not self.queue.done(u)
                and self.queue.failures(u) >= self.queue.attempts
                and self.job not in self.queue.fail_jobs(u)]
        mine = [u for u in self.units if u.slug in self.failed and not self.queue.done(u)]
        if out:
            self.stop_reason = f"{len(out)} unit(s) failed out"
            return 1
        if mine and not self.ok:
            self.stop_reason = f"{len(mine)} unit(s) failed"
            return 1
        return self.resume if self.stopped else 0


def cmd_run(args: argparse.Namespace) -> int:
    worker = Worker(args)
    dl = f", deadline {fmt_min(hms_minutes(args.deadline))}" if args.deadline else ""
    print(f"=== worker {args.device} x{args.slots}: {len(worker.units)} units, budget "
          f"{worker.budget:.0f} min{dl}, estimates {worker.est}, claims {worker.queue.claims}",
          flush=True)
    threads = [threading.Thread(target=worker.run_slot, args=(s,))
               for s in range(1, args.slots + 1)]
    for i, t in enumerate(threads):
        if i:
            time.sleep(1.0)  # stagger the slots' starts (their compiles and first claims)
        t.start()
    for t in threads:
        t.join()
    left = [u for u in worker.units if not worker.queue.done(u)]
    status = worker.exit_status()
    print(f"=== worker done: {worker.ran} units in {worker.minutes():.0f} min; {len(left)} of "
          f"{len(worker.units)} units not done ({worker.stop_reason})"
          + (f"; {worker.stopped} stopped at the deadline: resubmit to continue"
             if worker.stopped else ""), flush=True)
    return status


# ---------------------------------------------------------------- status / check (local)
def tally(units: List[Unit], claims: Path, attempts: int, stale_hours: float) -> Dict[str, Any]:
    """Count units: done, claimed, failed out, to do (and how many of those stopped part-way)."""
    q = Queue(claims, attempts, stale_hours)
    out: Dict[str, Any] = {"done": 0, "claimed": 0, "failed": 0, "todo": 0, "part": 0,
                           "failed_units": [], "claimed_units": []}
    for u in units:
        if q.done(u):
            out["done"] += 1
        elif q.claimed(u):
            out["claimed"] += 1
            out["claimed_units"].append(u)
        elif q.failures(u) >= attempts:
            out["failed"] += 1
            out["failed_units"].append(u)
        else:
            out["todo"] += 1
            out["part"] += q.stops(u) > 0
    return out


def tally_line(t: Dict[str, Any]) -> str:
    part = f" ({t['part']} part-done)" if t["part"] else ""
    return (f"{t['done']} done, {t['claimed']} claimed, {t['failed']} failed out, "
            f"{t['todo']} to do{part}")


def where_counts(units: List[Unit]) -> str:
    n = {w: sum(u.where == w for u in units) for w in ("gpu", "cpu", "any")}
    return ", ".join(f"{k} {v}" for k, v in n.items() if v)


def cmd_status(args: argparse.Namespace) -> int:
    units, problems = read_units(args.units)
    for p in problems:
        print(f"! {p}")
    claims = args.claims or default_claims(args.units)
    stale = default_stale_hours() if args.stale_hours is None else args.stale_hours
    if not claims.is_dir():
        print(f"{args.units}: {len(units)} units; no claims in {claims} yet (none fetched)")
        return 0
    t = tally(units, claims, args.attempts, stale)
    print(f"{args.units}: {len(units)} units ({where_counts(units)}); claims {claims}, "
          "as last fetched")
    print(f"  {tally_line(t)}")
    for u in t["claimed_units"]:
        try:
            o = json.loads((claims / u.slug / "owner.json").read_text(encoding="utf-8"))
            since = time.strftime("%m-%d %H:%M", time.localtime(o.get("time", 0)))
            print(f"  claimed: {u.command}  (job {o.get('job')} task {o.get('task')}, {since})")
        except (OSError, ValueError):
            print(f"  claimed: {u.command}")
    for u in t["failed_units"]:
        print(f"  failed out: {u.command}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    if not args.units.is_file():
        print(f"✗ units file {args.units} not found")
        return 1
    units, problems = read_units(args.units)
    for p in problems:
        print(f"✗ {p}")
    if not units and not problems:
        print(f"✗ {args.units} has no units")
        return 1
    if not problems:
        print(f"✓ {args.units}: {len(units)} units ({where_counts(units)})")
    return 1 if problems else 0


# ---------------------------------------------------------------- check-job (scc-preview)
def script_vars(text: str) -> Dict[str, str]:
    """Simple ``NAME=value`` assignments of a job script (last one wins)."""
    out: Dict[str, str] = {}
    for m in re.finditer(r"^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)="
                         r"(\"[^\"\n]*\"|'[^'\n]*'|[^\s#;]*)", text, re.M):
        out[m.group(1)] = m.group(2)[1:-1] if m.group(2)[:1] in "\"'" else m.group(2)
    return out


def pool_call(text: str) -> Optional[List[str]]:
    """The arguments after ``scc_pool.py run`` in a job script, with $VARs filled in."""
    joined = re.sub(r"\\\n", " ", text)
    for line in joined.splitlines():
        if line.lstrip().startswith("#") or "scc_pool.py" not in line:
            continue
        try:
            words = shlex.split(line, comments=True)
        except ValueError:
            continue
        for i, w in enumerate(words):
            if w.endswith("scc_pool.py") and words[i + 1:i + 2] == ["run"]:
                rest = []
                for a in words[i + 2:]:
                    if a in ("<", ">", "|", "&&", ";", "||") or a.startswith(("<", ">")):
                        break
                    rest.append(a)
                return rest
    return None


def cmd_check_job(args: argparse.Namespace) -> int:
    """Check a pool job script: the units file, budget, deadline and h_rt, the array size.
    Prints '✗ ' errors, '! ' warnings and ' pool' key points; exit 1 on errors."""
    text = Path(args.script).read_text(encoding="utf-8", errors="replace")
    words = pool_call(text)
    if words is None:
        return 0
    vars_ = script_vars(text)
    filled = [re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?",
                     lambda m: vars_.get(m.group(1), m.group(0)), w) for w in words]
    errs = 0

    def err(msg: str) -> None:
        nonlocal errs
        errs = 1
        print(f"✗ {msg}")

    unread = [w for w in filled if "$" in w]
    if unread:
        print(f"! pool: can't read {' '.join(unread)} from the script; checks of the worker's "
              "settings skipped (set them as NAME=value lines)")
        return 0
    try:
        run = make_parser().parse_args(["run", *filled])
    except SystemExit:
        err(f"pool: the scc_pool.py run line doesn't parse: {' '.join(filled)}")
        return 1
    if not run.units.is_file():
        err(f"pool: units file {run.units} not found")
        return 1
    units, problems = read_units(run.units)
    for p in problems:
        err(p)
    kinds = set(k for k in re.split(r"[\s,]+", run.kinds) if k) if run.kinds else None
    mine = [u for u in units if u.where in WHERE[run.device] and (kinds is None or u.kind in kinds)]
    if not mine:
        err(f"pool: no unit of {run.units} is for {run.device} workers"
            + (f" of kinds {run.kinds}" if run.kinds else ""))
    try:
        budget = hms_minutes(run.budget)
        deadline = hms_minutes(run.deadline) if run.deadline else None
        est = parse_est(run.est)
    except ValueError as e:
        err(f"pool: {e}")
        return 1
    hrt = hms_minutes(args.hrt) if args.hrt else None
    longest = max([est.get(u.kind, 0.0) for u in mine] or [0.0])
    if hrt is not None:
        if deadline is not None and deadline > hrt - 10:
            err(f"pool: DEADLINE {fmt_min(deadline)} must be at least 10 min before h_rt "
                f"{fmt_min(hrt)}, so units can save and stop before the job is killed")
        if budget >= hrt:
            err(f"pool: BUDGET {fmt_min(budget)} is not below h_rt {fmt_min(hrt)}")
        elif deadline is None and budget + longest + 15 > hrt:
            print(f"! pool: a unit started near the end of BUDGET {fmt_min(budget)} may still "
                  f"run at h_rt {fmt_min(hrt)} (longest estimate {longest:.0f} min): lower the "
                  "budget, raise h_rt, or have units checkpoint (--deadline)")
    if deadline is not None and budget > deadline:
        print(f"! pool: BUDGET {fmt_min(budget)} is after DEADLINE {fmt_min(deadline)}: units "
              "started late would only run until the deadline")
    missing = sorted(set(u.kind for u in mine) - set(est))
    if missing:
        print(f"! pool: no --est for kind(s) {', '.join(missing)}: taken as 0 min until a worker "
              "has timed one, so the budget can't hold back the first")
    if args.ntasks > 1 or args.tc:
        if args.ntasks > len(mine) and mine:
            print(f"! pool: {args.ntasks} workers for {len(mine)} unit(s): the extra workers "
                  "find nothing to do and exit at once")
        if run.device == "cpu" and args.tc and args.tc < args.ntasks:
            print(f"! pool: -tc {args.tc} < {args.ntasks} tasks: later workers start only as "
                  "earlier ones end, with little budget work left; usually -tc = -t")
    floor = " (floor)" if run.est_floor else ""
    ests = ", ".join(f"{k}={v:g}" for k, v in est.items()) or "none"
    dl = f", deadline {fmt_min(deadline)}" if deadline is not None else ", no deadline"
    print(f" pool {run.units}: {len(mine)} of {len(units)} units for {run.device} workers "
          f"({where_counts(mine)}); budget {fmt_min(budget)}{dl}; est {ests} min{floor}")
    claims = run.claims or default_claims(run.units)
    if claims.is_dir():
        stale = default_stale_hours() if run.stale_hours is None else run.stale_hours
        t = tally(mine, claims, run.attempts, stale)
        print(f" pool status (last fetch): {tally_line(t)}")
    return errs


# ---------------------------------------------------------------- command line
def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SCC worker pool (see the module docstring)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def units_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--units", type=Path, required=True)
        p.add_argument("--claims", type=Path, default=None,
                       help="claims folder (default results/.pool/<units name>)")
        p.add_argument("--attempts", type=int, default=2, help="failures before a unit is skipped")
        p.add_argument("--stale-hours", type=float, default=None,
                       help="claim age that marks a killed task (default MAX_HRT + 0.5)")

    r = sub.add_parser("run", help="run a worker (in a job)")
    units_args(r)
    r.add_argument("--device", choices=tuple(WHERE), required=True)
    r.add_argument("--budget", required=True, help="H:MM (or minutes) of work for this worker")
    r.add_argument("--deadline", default=None,
                   help="H:MM after the worker starts, exported to units as SCC_DEADLINE")
    r.add_argument("--est", action="append", default=[],
                   help="kind=MIN, expected minutes per unit (several: 'a=10 b=60')")
    r.add_argument("--est-floor", action="store_true",
                   help="measured times only raise the --est values")
    r.add_argument("--kinds", default="", help="only units of these kinds (a,b)")
    r.add_argument("--slots", type=int, default=1, help="units run at once by this worker")

    c = sub.add_parser("claim", help="claim a piece of work: exit 0 if yours, 1 if taken")
    c.add_argument("dir", type=Path)
    c.add_argument("key")
    c.add_argument("--stale-hours", type=float, default=None)
    rel = sub.add_parser("release", help="give up a claim made with 'claim'")
    rel.add_argument("dir", type=Path)
    rel.add_argument("key")

    s = sub.add_parser("status", help="progress from the claims (local, read-only)")
    units_args(s)
    k = sub.add_parser("check", help="check a units file (local, read-only)")
    k.add_argument("--units", type=Path, required=True)
    j = sub.add_parser("check-job", help="check a pool job script (used by scc-preview)")
    j.add_argument("script")
    j.add_argument("--hrt", default="")
    j.add_argument("--ntasks", type=int, default=1)
    j.add_argument("--tc", type=int, default=0)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = make_parser().parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "claim":  # exit 0: claimed, 1: someone else holds it, 2: bad key
        try:
            return 0 if claim(args.dir, args.key, args.stale_hours) else 1
        except ValueError as e:
            print(f"✗ {e}", file=sys.stderr)
            return 2
    if args.cmd == "release":  # exit 0: released (or not held), 2: bad key
        try:
            release(args.dir, args.key)
        except ValueError as e:
            print(f"✗ {e}", file=sys.stderr)
            return 2
        return 0
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "check":
        return cmd_check(args)
    return cmd_check_job(args)


if __name__ == "__main__":
    sys.exit(main())
