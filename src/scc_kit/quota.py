"""Storage quota of remote_dir on the SCC, checked before a submit is confirmed (scc-submit).

- ``results SCRIPT``: the job's estimate of what it leaves on the SCC (``# SCC-RESULTS: 2G``), in
  bytes; nothing when the script has none; exit 2 with the reason when it can't be read.
- ``name REMOTE_DIR``: the project whose quota covers remote_dir, for ``pquota -u NAME``; nothing
  for a home directory (/usrN, /ad), whose quota ``quota -s`` shows.
- ``remote-script``: the bash script the engine runs on the login node (one ssh): it prints a
  ``## pquota``, ``## home`` or ``## other`` line, then that command's output.
- ``report --remote-dir RD --upload BYTES [--results BYTES]``: reads that output on stdin and
  prints the quota line for the check, with a ``! `` warning when the upload and the expected
  results may not fit; exit 3 then, 4 when the SCC didn't answer, else 0. Anything it can't read is
  "not checked", never an error.

BU's pquota lists each project space you have access to (quota and usage in GB and files);
a /restricted/ space appears as /rproject/NAME or /rprojectnb/NAME. Its data is about 5 minutes old.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

from .config import RESTRICTED_ROOTS

GB = 1024 ** 3                     # pquota's and quota's GB (the kit's sizes use the same base)
UNITS = {"": 1, "K": 1024, "M": 1024 ** 2, "G": GB, "T": 1024 ** 4}
SIZE = re.compile(r"~?[ \t]*(\d{1,12}(?:\.\d{1,6})?)[ \t]*([KMGT]?)(?:I?B)?", re.IGNORECASE)   # (one line)
RESULTS_LINE = re.compile(r"#\s*SCC-RESULTS:(.*)")
HOME_ROOTS = ("ad", "usr", "usr1", "usr2", "usr3", "usr4")

REMOTE_SCRIPT = r"""
rd=$1 name=$2
if [ -n "$name" ]; then
  echo "## pquota"
  timeout 30 pquota -u "$name" 2>&1
else
  home=$(timeout 10 bash -c 'cd ~ && pwd -P' 2>/dev/null)
  case "$rd/" in
    "$HOME"/*|"$home"/*) echo "## home"; timeout 30 quota -s 2>&1;;
    *) echo "## other";;
  esac
fi
exit 0
"""


def parse_size(text: str) -> int | None:
    """'2G', '~500 MB', '1.5TiB', '300K' -> bytes; None if it isn't a size with a unit (or B)."""
    t = text.strip()
    m = SIZE.fullmatch(t)
    if not m or not (m.group(2) or t.upper().endswith("B")):
        return None
    return int(float(m.group(1)) * UNITS[m.group(2).upper()])


def human(n: float) -> str:
    """bytes -> '12.3 MB' (as scc-lib.sh's human)."""
    units, i = ["B", "KB", "MB", "GB", "TB"], 0
    while n >= 1024 and i < 4:
        n, i = n / 1024, i + 1
    return f"{n:.0f} {units[i]}" if i == 0 else f"{n:.1f} {units[i]}"


def script_results(script: Path) -> int | None:
    """The job's '# SCC-RESULTS: SIZE  # note' line in bytes; None without one. ValueError on a
    value that isn't a size, or on more than one such line."""
    found = []
    for line in script.read_text(encoding="utf-8", errors="replace").splitlines():
        m = RESULTS_LINE.match(line) if not line.startswith("##") else None   # '## ...': switched off
        if m:
            found.append(re.sub(r"\s#.*", "", m.group(1)).strip())
    if not found:
        return None
    if len(found) > 1:
        raise ValueError("more than one '# SCC-RESULTS:' line: keep one, the total for the whole job")
    size = parse_size(found[0])
    if size is None:
        raise ValueError(f"SCC-RESULTS '{found[0]}': expected a size such as 500M, 2G or 1.5T "
                         "(the total the job leaves in results/ and logs/ on the SCC)")
    return size


def _parts(remote_dir: str) -> list[str]:
    return [p for p in remote_dir.split("/") if p]


def project_name(remote_dir: str) -> str:
    """The project whose space holds remote_dir ('' for a home directory or an unknown place)."""
    parts = _parts(remote_dir)
    if not parts or parts[0] in HOME_ROOTS:
        return ""
    if parts[0] == "restricted":
        return parts[2] if len(parts) > 2 else ""
    return parts[1] if len(parts) > 1 else ""


def canon(path: str) -> str:
    """pquota's /rproject/NAME and /rprojectnb/NAME are /restricted/project/NAME and
    /restricted/projectnb/NAME on disk."""
    parts = _parts(path)
    if parts and parts[0] in RESTRICTED_ROOTS and parts[0] != "restricted":
        parts = ["restricted", parts[0][1:], *parts[1:]]
    return "/" + "/".join(parts)


def _num(s: str) -> float | None:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def pquota_space(text: str, remote_dir: str) -> dict | None:
    """The row of pquota's output for the space holding remote_dir: the longest path that
    contains it. Rows: PATH  QUOTA_GB  QUOTA_FILES  USAGE_GB  USAGE_FILES (users' rows below
    them don't start with '/')."""
    want = canon(remote_dir) + "/"
    best: dict[str, Any] | None = None
    for line in text.splitlines():
        f = line.split()
        if len(f) < 5 or not f[0].startswith("/"):
            continue
        nums = [n for n in (_num(x) for x in f[1:5]) if n is not None]
        if len(nums) < 4:
            continue
        path = canon(f[0]).rstrip("/")
        if want.startswith(path + "/") and (best is None or len(path) > len(best["_canon"])):
            best = {"path": f[0].rstrip("/"), "_canon": path, "quota": nums[0] * GB, "files_quota": nums[1],
                    "usage": nums[2] * GB, "files": nums[3]}
    return best


def home_space(text: str) -> dict | None:
    """quota -s's row: NAME  GB  QUOTA  LIMIT  IN_DOUBT  GRACE  [|]  FILES  QUOTA  LIMIT ..."""
    for line in text.splitlines():
        f = line.replace("|", " ").split()
        if len(f) < 4 or _num(f[0]) is not None:
            continue
        usage, quota = _num(f[1]), _num(f[2])
        if usage is None or quota is None:
            continue
        files = [x for x in (_num(v) for v in f[6:9]) if x is not None]
        return {"path": "your home directory", "quota": quota * GB, "usage": usage * GB,
                "files": files[0] if len(files) >= 2 else None,
                "files_quota": files[1] if len(files) >= 2 else None}
    return None


def report(remote_dir: str, text: str, upload: int, results: int | None) -> tuple[list[str], int]:
    """The check's quota lines, and 3 if the job may not fit, 4 if the SCC didn't answer (else 0)."""
    section = re.search(r"^## (pquota|home|other)\s*$", text, re.MULTILINE)
    if not section:
        return [" quota: not checked (the SCC didn't answer)"], 4
    if section.group(1) == "other":
        return [" quota: not checked (remote_dir is neither in a project space nor in your home directory)"], 0
    body = text[section.end():]
    space = pquota_space(body, remote_dir) if section.group(1) == "pquota" else home_space(body)
    if space is None or space["quota"] <= 0:
        what = "pquota" if section.group(1) == "pquota" else "quota -s"
        return [f" quota: not checked (no quota for {remote_dir} in {what}'s output)"], 0
    free = max(space["quota"] - space["usage"], 0)
    need = upload + (results or 0)
    job = f"this job: up to {human(upload)} upload" + (
        f" + ~{human(results)} results" if results is not None else ", results not estimated (# SCC-RESULTS)")
    lines = [f" quota: {space['path']}: {human(free)} free of {human(space['quota'])}; {job}"]
    rc = 0
    if need > free:
        lines.append(f"! quota: this job's upload (up to {human(upload)}, less what is there already)"
                     + (f" and expected results (~{human(results)})" if results is not None else "")
                     + f" may not fit in the {human(free)} left in {space['path']}: free space there "
                     "first (old results, unused .envs/), or have the job keep less")
        rc = 3
    if space.get("files_quota") and space.get("files") is not None and space["files"] >= 0.95 * space["files_quota"]:
        lines.append(f"! quota: {space['path']} holds {space['files']:.0f} of its {space['files_quota']:.0f} "
                     "files: a job that writes many small files may fail; bundle them (one archive or array file per task)")
    return lines, rc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scc_kit.quota")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("results").add_argument("script")
    sub.add_parser("name").add_argument("remote_dir")
    sub.add_parser("remote-script")
    p = sub.add_parser("report")
    p.add_argument("--remote-dir", required=True)
    p.add_argument("--upload", type=int, default=0)
    p.add_argument("--results", default="")
    a = ap.parse_args(argv)
    if a.cmd == "results":
        try:
            n = script_results(Path(a.script))
        except (OSError, ValueError) as e:
            print(e, file=sys.stderr)
            return 2
        if n is not None:
            print(n)
        return 0
    if a.cmd == "name":
        print(project_name(a.remote_dir))
        return 0
    if a.cmd == "remote-script":
        print(REMOTE_SCRIPT.strip())
        return 0
    results = int(a.results) if a.results.isdigit() else None
    lines, rc = report(a.remote_dir, sys.stdin.read(), max(a.upload, 0), results)
    print("\n".join(lines))
    return rc


if __name__ == "__main__":
    sys.exit(main())
