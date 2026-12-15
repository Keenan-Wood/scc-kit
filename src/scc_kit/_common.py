"""Small definitions shared by the local modules (config, jobgen, jobs, newjob, vsix). The
job-side files (pool.py, run.py, scc_info.py) keep their own copies: they are uploaded and run
alone on the SCC, under older Pythons."""
from __future__ import annotations

import re
from pathlib import Path

OMP_CORES = frozenset([*range(1, 29), 32, 36])   # what '-pe omp N' accepts
JOB_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")   # SGE -N: a letter first


def hrt_seconds(text: str | int) -> int:
    """An SGE time in seconds: '7200', 'H:M:S' with empty fields read as 0 ('100::0' is 100 h,
    as SGE reads it), or 'M:S'. ValueError for anything else."""
    s = str(text).strip()
    if re.fullmatch(r"\d+", s):
        return int(s)
    m = re.fullmatch(r"(\d*):(\d*):(\d*)", s)
    if m:
        h, mi, se = (int(x or 0) for x in m.groups())
        return h * 3600 + mi * 60 + se
    m = re.fullmatch(r"(\d+):(\d+)", s)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    raise ValueError(f"not a time: {text!r} (expected H:MM:SS or seconds)")


def hms(seconds: float) -> str:
    """Seconds -> 'H:MM:SS'."""
    n = int(round(seconds))
    return f"{n // 3600}:{n % 3600 // 60:02d}:{n % 60:02d}"


def in_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/sys/kernel/osrelease").read_text().lower()
    except OSError:
        return False
