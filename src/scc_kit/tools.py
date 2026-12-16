"""The local rsync the engine runs, found and checked here (the engine gets its path as
SCC_KIT_RSYNC, set for that run only: a watcher it starts finds its own again).

The kit needs rsync 3 or later: its uploads use -s (--protect-args), which macOS's own rsync
rejects. That is openrsync on macOS 15.4 and later ("openrsync: protocol version 29", "rsync
version 2.6.9 compatible"), and rsync 2.6.9 before. Homebrew's rsync is 3.x, but a login shell on
macOS puts /usr/bin first (path_helper), so Homebrew's and MacPorts' folders are searched too.
WSL and Linux have rsync 3 on PATH, so nothing changes there.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

PLACES = ("/opt/homebrew/bin/rsync", "/usr/local/bin/rsync", "/opt/local/bin/rsync")
VERSION = re.compile(r"\brsync\s+version\s+v?(\d+)((?:\.\d+)*)")


class ToolError(Exception):
    """No usable rsync: the message says what was found, and the fix."""


@dataclass(frozen=True)
class Tool:
    path: str
    version: str             # e.g. "rsync 3.4.1"


def probe(path: str) -> tuple[str, bool] | None:
    """(what `PATH --version` says it is, whether the kit can use it); None if it doesn't run."""
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    out = r.stdout + r.stderr
    m = VERSION.search(out)
    if not m:
        return None
    version = m.group(1) + m.group(2)
    if "openrsync" in out:
        return f"openrsync (rsync {version} compatible)", False
    return f"rsync {version}", int(m.group(1)) >= 3


def fix(platform: str | None = None) -> str:
    if (platform or sys.platform) == "darwin":
        return "Apple's rsync can't do this: brew install rsync"
    return "install rsync (version 3 or later) with your system's package manager"


def find_rsync(setting: str = "", env: Mapping[str, str] | None = None) -> Tool:
    """The rsync to use: the setting tools.rsync if set (your config, or SCC_TOOLS_RSYNC), which
    must then be rsync 3; else the first rsync 3 on PATH or in PLACES. Raises ToolError."""
    env = os.environ if env is None else env
    if setting:
        if not setting.startswith(("/", "~/")):              # never a path relative to a project
            raise ToolError(f"tools.rsync is {setting}: expected the program's full path")
        path = str(Path(setting).expanduser())
        got = probe(path)
        if got and got[1]:
            return Tool(path, got[0])
        what = got[0] if got else "not a program that runs"
        raise ToolError(f"tools.rsync is {setting}, which is {what}: the kit needs rsync 3 or later. {fix()}")
    tried: list[str] = []
    seen: set[str] = set()
    for cand in (shutil.which("rsync", path=env.get("PATH")), *PLACES):
        if not cand or cand in seen or not os.access(cand, os.X_OK):
            continue
        seen.add(cand)
        got = probe(cand)
        if got and got[1]:
            return Tool(cand, got[0])
        tried.append(f"{cand}: {got[0] if got else 'does not run'}")
    found = f" (found {'; '.join(tried)})" if tried else " (none found)"
    raise ToolError(f"the kit needs rsync 3 or later{found}. {fix()}")
