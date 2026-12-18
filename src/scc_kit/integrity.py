"""Is the installed kit as its wheel installed it? Each file against the sha256 the wheel's RECORD
gives it. `scc doctor` checks every file; the engine's and the job-side ones are checked before each
engine run (submit, session, fetch, ...), so a changed file never runs with the user's SCC login.
RECORD could be changed too: this catches accidents and second tries, as the guard does."""
from __future__ import annotations

import base64
import csv
import hashlib
from importlib import metadata
from pathlib import Path

from . import INSTALL_SOURCE

DIST = "scc-kit"
# what runs with the user's SCC login: the bash engine, and what it uploads or pipes to the SCC
RUNS_REMOTE = ("pool.py", "run.py", "scc_info.py")
REINSTALL = f"reinstall it yourself: uv tool install --force {INSTALL_SOURCE}"


def changed(engine_only: bool = False, dist: metadata.Distribution | None = None) -> list[str] | None:
    """The installed package files whose content no longer matches RECORD (a missing one too), or
    None when there's nothing to compare with (a source checkout, an editable install)."""
    try:
        d = dist or metadata.distribution(DIST)
        record = d.read_text("RECORD") or ""        # (read here: Distribution.files skips missing files)
    except (metadata.PackageNotFoundError, OSError):
        return None
    rows = [(r[0], r[1][7:]) for r in csv.reader(record.splitlines())
            if len(r) >= 2 and r[0].startswith("scc_kit/") and r[1].startswith("sha256=")]
    if engine_only:
        rows = [(p, h) for p, h in rows if p.startswith("scc_kit/data/engine/") or p[8:] in RUNS_REMOTE]
    if not rows:
        return None
    out = []
    for path, want in rows:
        try:
            data = Path(str(d.locate_file(path))).read_bytes()
        except OSError:
            out.append(path)
            continue
        if base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode() != want:
            out.append(path)
    return out


def describe(files: list[str]) -> str:
    shown = ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
    return f"the installed kit was changed since it was installed ({shown})"
