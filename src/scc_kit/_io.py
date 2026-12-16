"""Atomic file writes for the local side: settings, the job record, the dashboard and status
files, the cluster snapshot. (The job-side files, pool.py and run.py, keep their own copy:
they are uploaded alone and stay stdlib-only, Python 3.8.)"""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path


def _umask() -> int:
    um = os.umask(0o022)
    os.umask(um)
    return um


def atomic_write(path: Path | str, text: str, durable: bool = True) -> None:
    """Replace ``path`` with ``text`` (UTF-8, LF line endings) all at once.

    The text goes to a uniquely named temp file next to ``path``, so two writers never share
    one; with ``durable`` it is fsynced before ``os.replace`` and the folder after, so a
    crash leaves the old file or the new one, never a truncated one. A symlink is followed:
    the file it points to is replaced and the link stays. The file keeps its permissions;
    a new one gets what the umask allows (0644 with the usual 022, 0600 with 077)."""
    path = Path(path)
    if path.is_symlink():
        path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = path.stat().st_mode & 0o7777
    except OSError:
        mode = 0o666 & ~_umask()                         # as open() would (review R2-4)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            if durable:
                f.flush()
                os.fsync(f.fileno())
                if sys.platform == "darwin":       # macOS's fsync leaves it in the drive's cache (M-19)
                    import fcntl
                    with contextlib.suppress(OSError):
                        fcntl.fcntl(f.fileno(), fcntl.F_FULLFSYNC)
        with contextlib.suppress(OSError):
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    if durable and hasattr(os, "O_DIRECTORY"):           # POSIX: make the rename itself durable
        with contextlib.suppress(OSError):
            dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
