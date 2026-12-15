"""The cluster snapshot: your SCC limits and GPU totals, kept locally for the checks.

`scc cluster` (and opening a session, at most once a day) runs scc_info.py on the login node,
which reduces `qconf -srqs` and `qgpus -v` there to the rules that apply to you and per-model
GPU totals: no other users' names, no hostnames, no buy-in group queues. The result is
saved in your user cache (not in any project), and used by:
- the GPU check of `scc preview` / submit: which GPUs match a job's gpu_c, gpu_type and
  gpu_memory, and how many are free;
- `scc doctor`: your real limits against the kit's settings (limits.shared_gpus, ...);
- `.scc/status.txt`: one short line.

    python -m scc_kit.cluster remote-script         # print scc_info.py (piped to the SCC)
    python -m scc_kit.cluster save < json           # validate and store a snapshot
    python -m scc_kit.cluster stale                 # exit 0 if missing or older than a day
    python -m scc_kit.cluster summary               # print it
    python -m scc_kit.cluster gpu-check N GPU_C GPU_TYPE GPU_MEM   # lines for the job check
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

from ._io import atomic_write

MAX_AGE = 24 * 3600
ACCESS = ("shared", "buyin-idle", "none")


def cache_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "scc-kit" / "cluster.json"


def load() -> dict | None:
    try:
        snap = json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return snap if isinstance(snap, dict) and "at" in snap else None


def clean(raw: dict) -> dict:
    """Keep only the expected fields and shapes (what scc_info.py promises, nothing more)."""
    rules = []
    for r in raw.get("rules") or []:
        if not isinstance(r, dict):
            continue
        queues = r.get("queues")
        rules.append({"set": str(r.get("set", ""))[:80],
                      "queues": [str(q)[:40] for q in queues] if isinstance(queues, list) else None,
                      "limits": {str(k)[:20]: str(v)[:40] for k, v in (r.get("limits") or {}).items()}})
    gpus = []
    for g in raw.get("gpus") or []:
        if not isinstance(g, dict) or g.get("access") not in ACCESS:
            continue
        try:
            gpus.append({"type": str(g["type"])[:20], "gpu_c": str(g["gpu_c"])[:6], "mem": str(g["mem"])[:8],
                         "access": g["access"], "gpus": int(g["gpus"]), "in_use": int(g["in_use"]),
                         "avail": int(g["avail"])})
        except (KeyError, TypeError, ValueError):
            continue
    return {"at": float(raw.get("at") or time.time()), "rules": rules, "gpus": gpus,
            "shared_gpu_queues": [str(q)[:40] for q in raw.get("shared_gpu_queues") or []],
            "errors": [str(e)[:120] for e in raw.get("errors") or []]}


def machine_json(text: str):
    """The JSON scc_info.py printed between its marker lines; whatever a login profile printed
    around it is ignored. Without markers (older scc_info): the last line starting with '{'."""
    if "@@SCC-JSON@@" in text:
        body = text.split("@@SCC-JSON@@", 1)[1].split("@@END-SCC-JSON@@", 1)[0]
        return json.loads(body)
    lines = [ln for ln in text.splitlines() if ln.lstrip().startswith("{")]
    return json.loads(lines[-1] if lines else text)


def save(text: str) -> dict:
    snap = clean(machine_json(text))
    atomic_write(cache_path(), json.dumps(snap, indent=1))
    return snap


def stale(snap: dict | None = None, now: float | None = None) -> bool:
    snap = load() if snap is None else snap
    return not snap or (now or time.time()) - snap["at"] > MAX_AGE


def when(snap: dict) -> str:
    return dt.datetime.fromtimestamp(snap["at"]).strftime("%m-%d %H:%M")


# ---------------------------------------------------------------- your limits
def _int(v) -> int | None:
    try:
        return int(str(v))
    except ValueError:
        return None


def limit(snap: dict, resource: str, queues: list[str]) -> int | None:
    """The tightest numeric limit on RESOURCE for jobs in any of QUEUES: in each rule set the
    first rule that covers them applies (as in SGE)."""
    found = []
    seen_sets = set()
    for r in snap.get("rules", []):
        if r["set"] in seen_sets:
            continue
        if r["queues"] is not None and not set(r["queues"]) & set(queues):
            continue
        if resource in r["limits"]:
            seen_sets.add(r["set"])
            v = _int(r["limits"][resource])
            if v is not None:
                found.append(v)
    return min(found) if found else None


def my_limits(snap: dict) -> dict:
    shared = snap.get("shared_gpu_queues") or []
    return {"shared_gpus": limit(snap, "gpus", shared), "gpu_queue_cores": limit(snap, "slots", shared)}


# ---------------------------------------------------------------- GPUs
def _num(s: str) -> float:
    try:
        return float(str(s).rstrip("Gg"))
    except ValueError:
        return 0.0


def matching(snap: dict, gpu_c: str = "", gpu_type: str = "", gpu_mem: str = "") -> list[dict]:
    out = []
    for g in snap.get("gpus", []):
        if gpu_c and _num(g["gpu_c"]) < _num(gpu_c):
            continue
        if gpu_type and g["type"].lower() != gpu_type.lower():
            continue
        if gpu_mem and _num(g["mem"]) < _num(gpu_mem):
            continue
        out.append(g)
    return out


def gpu_lines(snap: dict | None, n: int, gpu_c: str, gpu_type: str, gpu_mem: str) -> list[str]:
    """Lines for the job check: ' GPUs on the SCC ...' (kept on the confirmation screen) and
    '! ...' warnings."""
    if not snap or not snap.get("gpus"):
        return []
    m = matching(snap, gpu_c, gpu_type, gpu_mem)
    shared = [g for g in m if g["access"] == "shared"]
    idle = [g for g in m if g["access"] == "buyin-idle"]
    want = ", ".join(x for x in (f"gpu_c >= {gpu_c}" if gpu_c else "", gpu_type, f">= {gpu_mem}" if gpu_mem else "") if x) or "any GPU"
    age = f"snapshot {when(snap)}"
    if not shared and not idle:
        return [f"! no GPU on the SCC matches {want} ({age}): the job would never start; "
                "lower gpu_c or drop gpu_type/gpu_memory (scc cluster shows the models)"]
    lines = []
    s_total, s_free = sum(g["gpus"] for g in shared), sum(g["avail"] for g in shared)
    i_total, i_free = sum(g["gpus"] for g in idle), sum(g["avail"] for g in idle)
    models = ", ".join(sorted({f"{g['type']} {g['mem']}" for g in shared})) or "none"
    lines.append(f" GPUs on the SCC matching {want}: {s_total} shared ({models}; {s_free} free), "
                 f"{i_total} on buy-in nodes when idle ({i_free} free); {age}")
    if not shared:
        lines.append("! only buy-in GPUs match (they run other groups' jobs only when idle): expect long waits")
    return lines


def summary(snap: dict | None) -> list[str]:
    if not snap:
        return ["no cluster snapshot yet: `scc cluster` makes one (also at most daily when a session opens)"]
    lim = my_limits(snap)
    out = [f"cluster snapshot {when(snap)}" + (" (over a day old)" if stale(snap) else "")]
    parts = []
    if lim["shared_gpus"] is not None:
        parts.append(f"{lim['shared_gpus']} GPUs at once in the shared GPU queues")
    if lim["gpu_queue_cores"] is not None:
        parts.append(f"{lim['gpu_queue_cores']} cores in them")
    if parts:
        out.append("  your limits: " + ", ".join(parts))
    by_type: dict[str, list[int]] = {}
    for g in snap.get("gpus", []):
        if g["access"] == "shared":
            t = by_type.setdefault(f"{g['type']} {g['mem']}", [0, 0])
            t[0] += g["avail"]
            t[1] += g["gpus"]
    if by_type:
        out.append("  shared GPUs free: " + ", ".join(f"{k} {v[0]} of {v[1]}" for k, v in sorted(by_type.items())))
    idle = sum(g["avail"] for g in snap.get("gpus", []) if g["access"] == "buyin-idle")
    if snap.get("gpus"):
        out.append(f"  idle buy-in GPUs (usable when free): {idle}")
    for e in snap.get("errors", []):
        out.append(f"  ! {e}")
    return out


def status_line(snap: dict | None) -> str:
    """One line for .scc/status.txt (your limits and free shared GPUs; nothing else)."""
    if not snap:
        return ""
    lines = summary(snap)
    return "; ".join(s.strip() for s in lines[1:3]) + f" ({lines[0]})" if len(lines) > 1 else lines[0]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    cmd = args[0] if args else "summary"
    if cmd == "remote-script":
        sys.stdout.write((Path(__file__).with_name("scc_info.py")).read_text(encoding="utf-8"))
    elif cmd == "save":
        try:
            snap = save(sys.stdin.read())
        except (ValueError, TypeError) as e:
            print(f"✗ couldn't read the cluster snapshot from the SCC: {e}", file=sys.stderr)
            return 1
        print("\n".join(summary(snap)))
    elif cmd == "stale":
        return 0 if stale() else 1
    elif cmd == "gpu-check":
        n, gpu_c, gpu_type, gpu_mem = (args[1:] + ["", "", "", ""])[:4]
        for line in gpu_lines(load(), int(n or 1), gpu_c, gpu_type, gpu_mem):
            print(line)
    else:
        print("\n".join(summary(load())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
