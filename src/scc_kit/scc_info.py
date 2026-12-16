#!/usr/bin/env python3
"""scc_info: the SCC facts the kit uses, gathered on the login node and reduced there.

Run by `scc cluster` (and when a session opens, at most daily) as `python3 - PROJECT` over
the existing SSH session; it prints one JSON object. Python 3.6+, stdlib only: it runs with
the login node's system python3.

What leaves the SCC, and what doesn't:
- **Your limits:** the resource quota rules (`qconf -srqs`) that apply to every user, to you
  or to your project: queues and limits only. Rules naming other users or projects, and the
  user and project names themselves, are dropped here.
- **GPUs:** `qgpus -v` totals per GPU model, compute capability and memory, split into
  shared (your queues), buy-in (idle only, through the *-pub queues) and not usable.
  No hostnames, no buy-in group queue names.
Nothing about other users' jobs is read.
"""
import json
import os
import re
import subprocess
import sys
import time

MARK = "@@SCC-JSON@@"
MARK_END = "@@END-SCC-JSON@@"

FILTERS = ("users", "projects", "pes", "queues", "hosts")    # SGE resource quota filters
# Used when no 'shared_gpu' quota rule names the shared GPU queues.
SHARED_GPU_QUEUES = ["a40", "a100", "h200", "k40", "l40s", "p100", "rp6k", "v100"]


def run(cmd):
    """Output of a command run through a login shell (SGE and BU tools on PATH), or ''."""
    try:
        p = subprocess.run(["bash", "-lc", cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=120)
        return p.stdout
    except Exception:            # noqa: BLE001 (any failure: report nothing rather than fail)
        return ""


def _names(value):
    """'{a,b}' or 'a,b' or '!{a}' -> (negated, [names])."""
    neg = value.startswith("!")
    value = value.lstrip("!").strip("{}")
    return neg, [v for v in value.split(",") if v]


def _matches(value, me):
    if value is None:
        return True
    neg, names = _names(value)
    hit = "*" in names or me in names
    return not hit if neg else hit


def parse_rqs(text, user, project):
    """Quota rules that apply to USER (and PROJECT), without anyone else's names.
    -> [{'set': name, 'queues': [...] or None, 'limits': {'gpus': '2'}}], in rule order (SGE
    applies the first matching rule of each set)."""
    text = re.sub(r"\\\s*\n\s*", "", text)          # join continuation lines
    out, name = [], None
    for line in text.splitlines():
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        key, rest = parts[0], parts[1].strip()
        if key == "name":
            name = rest
        elif key == "limit" and name:
            if " to " not in rest:
                continue
            filt, res = rest.rsplit(" to ", 1)
            # '{a, b}' lists may contain spaces: close them up so each filter is one word
            filt = re.sub(r"\{[^}]*\}", lambda m: re.sub(r"\s+", "", m.group(0)), filt)
            toks = filt.split()
            if len(toks) % 2 or any(k not in FILTERS for k in toks[0::2]):
                continue                               # can't read it reliably: leave it out
            filters = dict(zip(toks[0::2], toks[1::2]))
            if "hosts" in filters or "pes" in filters:
                continue                               # per-host or per-PE rules: not about you
            if not (_matches(filters.get("users"), user) and _matches(filters.get("projects"), project)):
                continue
            limits = {}
            for item in res.split(","):
                if "=" in item:
                    k, v = item.split("=", 1)
                    limits[k.strip()] = v.strip()
            queues = None
            if "queues" in filters:
                neg, qs = _names(filters["queues"])
                queues = None if (neg or "*" in qs) else qs
            out.append({"set": name, "queues": queues, "limits": limits})
    return out


def shared_gpu_queues(rules):
    for r in rules:
        if "shared_gpu" in r["set"] and "gpus" in r["limits"] and r["queues"]:
            return r["queues"]
    return SHARED_GPU_QUEUES


def parse_qgpus(text, shared):
    """`qgpus -v` -> totals per (model, gpu_c, memory, access); no hostnames or queue names."""
    totals = {}
    started = False
    for line in text.splitlines():
        if line.startswith("----"):
            started = True
            continue
        if not started or not line.strip():
            continue
        f = line.split()
        if len(f) < 10:
            continue
        try:
            gpu_total, gpu_in_use, gpu_avail = int(f[6]), int(f[7]), int(f[8])
        except ValueError:
            continue
        queues = f[9].split(",")
        if any(q in shared for q in queues):
            access = "shared"
        elif any(q.endswith("-pub") for q in queues):
            access = "buyin-idle"
        else:
            access = "none"
        k = (f[1], f[2], f[3], access)
        t = totals.setdefault(k, {"type": f[1], "gpu_c": f[2], "mem": f[3], "access": access,
                                  "gpus": 0, "in_use": 0, "avail": 0})
        t["gpus"] += gpu_total
        t["in_use"] += gpu_in_use
        t["avail"] += gpu_avail
    return sorted(totals.values(), key=lambda t: (t["access"], t["type"], t["mem"]))


def main(argv):
    project = argv[1] if len(argv) > 1 else ""
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    rqs = run("qconf -srqs")
    rules = parse_rqs(rqs, user, project) if rqs else []
    gpus = parse_qgpus(run("qgpus -v"), shared_gpu_queues(rules))
    errors = [m for m, ok in (("qconf -srqs gave nothing", bool(rqs)), ("qgpus -v gave nothing", bool(gpus))) if not ok]
    # between marker lines: a login profile that prints anything (echo, module banners) can't
    # be mistaken for the snapshot
    print(MARK)
    try:
        import pwd
        shell = pwd.getpwuid(os.getuid()).pw_shell
    except (ImportError, KeyError, OSError):
        shell = os.environ.get("SHELL", "")
    print(json.dumps({"at": time.time(), "rules": rules, "gpus": gpus,
                      "shared_gpu_queues": shared_gpu_queues(rules), "errors": errors,
                      "shell": shell}))
    print(MARK_END)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
