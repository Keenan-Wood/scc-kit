"""Fetch-path test: write a deterministic set of files in many formats.

Usage: python test/test_job.py --task N --out results/fetch_test

Writes <out>/task_N/ with text, CSV, gzip, JSON, .npy/.npz, PNG/PDF,
a ~5 MB binary, an empty file, deep subdirectories and awkward filenames,
then manifest.json (size + sha256 of every file) last, atomically.
Check the fetched copy locally with test/verify_fetch.py.
"""
import argparse
import csv
import datetime
import gzip
import hashlib
import json
import os
import socket
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

UNICODE_TEXT = "ASCII line\nUTF-8: φ ψ ñ ü 日本語 Ελληνικά 🚀\n"
BLOB_BYTES = 5 * 1024 * 1024


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", type=int, required=True)
    ap.add_argument("--out", default="results/fetch_test")
    args = ap.parse_args()

    n = args.task
    d = Path(args.out) / f"task_{n}"
    d.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(n)

    print(f"FETCH_TEST task {n} stdout: writing to {d}", flush=True)
    print(f"FETCH_TEST task {n} stderr marker", file=sys.stderr, flush=True)

    # Text with multi-byte UTF-8
    (d / "plain.txt").write_text(UNICODE_TEXT + f"task {n}\n", encoding="utf-8")

    # CSV and gzipped CSV
    rows = [["i", "x", "y"]] + [[i, f"{v:.6f}", f"{v * v:.6f}"]
                                for i, v in enumerate(rng.random(100))]
    with open(d / "data.csv", "w", newline="") as f:
        csv.writer(f).writerows(rows)
    with gzip.open(d / "data.csv.gz", "wt", newline="") as f:
        csv.writer(f).writerows(rows)

    # JSON metadata
    meta = {
        "task": n,
        "job_id": os.environ.get("JOB_ID", "local"),
        "sge_task_id": os.environ.get("SGE_TASK_ID", "undefined"),
        "hostname": socket.gethostname(),
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "numpy": np.__version__,
        "matplotlib": matplotlib.__version__,
    }
    (d / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
                                 encoding="utf-8")

    # NumPy binaries
    a = rng.standard_normal((50, 40))
    np.save(d / "array.npy", a)
    np.savez_compressed(d / "arrays.npz", a=a, b=np.arange(1000, dtype=np.int64) * n,
                        c=np.eye(5, dtype=np.float32))

    # Plots
    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot(a[:, 0], label="col 0")
    ax.set_title(f"fetch test task {n} φ")
    ax.legend()
    fig.savefig(d / "plot.png", dpi=100)
    fig.savefig(d / "plot.pdf")
    plt.close(fig)

    # Larger binary, empty file, deep nesting, awkward names
    (d / "blob.bin").write_bytes(rng.bytes(BLOB_BYTES))
    (d / "empty.txt").write_bytes(b"")
    leaf = d / "nested" / "a" / "b" / "c" / "leaf.txt"
    leaf.parent.mkdir(parents=True, exist_ok=True)
    leaf.write_text(f"deep leaf for task {n}\n")
    (d / "name with spaces.txt").write_text("spaces in filename\n")
    (d / "unicodé_ñame.txt").write_text("unicode filename\n", encoding="utf-8")

    # Manifest last, atomically, so its presence means the task finished
    files = sorted(p for p in d.rglob("*") if p.is_file() and p.name != "manifest.json"
                   and not p.name.startswith(".manifest"))
    manifest = {
        "task": n,
        "job_id": meta["job_id"],
        "files": [{"path": p.relative_to(d).as_posix(), "size": p.stat().st_size,
                   "sha256": sha256(p)} for p in files],
    }
    tmp = d / ".manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, d / "manifest.json")

    print(f"FETCH_TEST task {n} wrote {len(files)} files + manifest.json", flush=True)
    print(f"FETCH_TEST task {n} done", flush=True)


if __name__ == "__main__":
    main()
