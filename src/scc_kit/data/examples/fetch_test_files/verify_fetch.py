"""Verify fetched output of jobs/fetch_test.sh (run locally after "SCC: fetch results").

Usage: python jobs/fetch_test_files/verify_fetch.py [--root results/fetch_test] [--logs logs]
                                   [--tasks 1 2 3] [--no-logs]
Exits non-zero if any check fails.
"""
import argparse
import csv
import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

failures = 0


def check(ok, msg):
    global failures
    print(f"  {'PASS' if ok else 'FAIL'}  {msg}")
    if not ok:
        failures += 1
    return ok


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def try_check(fn, msg):
    try:
        check(bool(fn()), msg)
    except Exception as e:  # noqa: BLE001
        check(False, f"{msg} ({type(e).__name__}: {e})")


def verify_task(d, n, logs_dir):
    print(f"task {n}: {d}")
    man_path = d / "manifest.json"
    if not check(man_path.is_file(), "manifest.json present"):
        return
    man = json.loads(man_path.read_text(encoding="utf-8"))
    print(f"  job_id = {man.get('job_id')}")

    for e in man["files"]:
        p = d / e["path"]
        if not p.is_file():
            check(False, f"missing: {e['path']}")
            continue
        check(p.stat().st_size == e["size"] and sha256(p) == e["sha256"],
              f"size+sha256: {e['path']} ({e['size']} B)")

    try_check(lambda: "日本語" in (d / "plain.txt").read_text(encoding="utf-8"),
              "plain.txt decodes as UTF-8")
    try_check(lambda: json.loads((d / "meta.json").read_text(encoding="utf-8"))["task"] == n,
              "meta.json parses")
    with_csv = lambda f: list(csv.reader(f))  # noqa: E731
    try_check(lambda: len(with_csv(open(d / "data.csv", newline=""))) == 101, "data.csv parses")
    try_check(lambda: with_csv(gzip.open(d / "data.csv.gz", "rt", newline=""))
              == with_csv(open(d / "data.csv", newline="")), "data.csv.gz == data.csv")
    try_check(lambda: np.load(d / "array.npy").shape == (50, 40), "array.npy loads")
    try_check(lambda: np.array_equal(np.load(d / "arrays.npz")["b"],
                                     np.arange(1000, dtype=np.int64) * n), "arrays.npz loads")
    try_check(lambda: (d / "plot.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", "plot.png header")
    try_check(lambda: (d / "plot.pdf").read_bytes()[:5] == b"%PDF-", "plot.pdf header")
    try_check(lambda: (d / "empty.txt").stat().st_size == 0, "empty.txt is empty")

    if logs_dir is not None:
        log = logs_dir / f"fetch_test.{n}.log"
        if check(log.is_file(), f"log present: {log}"):
            text = log.read_text(encoding="utf-8", errors="replace")
            for marker in ("stdout", "stderr marker", "done"):
                check(f"FETCH_TEST task {n} {marker}" in text, f"log has '{marker}' line")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="results/fetch_test")
    ap.add_argument("--logs", default="logs")
    ap.add_argument("--tasks", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--no-logs", action="store_true", help="skip log checks (local dry run)")
    args = ap.parse_args()

    root = Path(args.root)
    logs = None if args.no_logs else Path(args.logs)
    for n in args.tasks:
        d = root / f"task_{n}"
        if not check(d.is_dir(), f"task_{n}/ present under {root}"):
            continue
        verify_task(d, n, logs)

    print(f"\n{'ALL PASS' if failures == 0 else f'{failures} FAILURE(S)'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
