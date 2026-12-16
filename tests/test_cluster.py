"""The cluster snapshot: scc_info.py's reduction on the SCC (privacy), and its local uses.

Fixtures copy the real formats of `qconf -srqs` and `qgpus -v` with made-up names, including
another user, other projects, hostnames and buy-in group queues that must never come back.
"""
import ast
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scc_kit import cluster, scc_info

from .conftest import needs_linux

DATA = Path(__file__).parent / "data"
SRQS = (DATA / "qconf_srqs.txt").read_text()
QGPUS = (DATA / "qgpus_v.txt").read_text()


def snapshot():
    rules = scc_info.parse_rqs(SRQS, "me", "lab")
    shared = scc_info.shared_gpu_queues(rules)
    return {"at": time.time(), "rules": rules, "gpus": scc_info.parse_qgpus(QGPUS, shared),
            "shared_gpu_queues": shared, "errors": []}


def test_scc_info_is_python36_and_stdlib():
    src = Path(scc_info.__file__).read_text()
    ast.parse(src, feature_version=(3, 6))
    imports = {n.names[0].name.split(".")[0] for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import)}
    assert imports <= {"json", "os", "pwd", "re", "subprocess", "sys", "time"}


def test_only_rules_for_me_and_my_project():
    rules = scc_info.parse_rqs(SRQS, "me", "lab")
    sets = [r["set"] for r in rules]
    assert "otherlab_queue_limits" not in sets and "gpus_per_host" not in sets
    assert ("shared_gpu_queue_limits", ["a40", "a100", "h200", "k40", "l40s", "p100", "rp6k", "v100"], {"gpus": "2"}) in \
        [(r["set"], r["queues"], r["limits"]) for r in rules]
    assert {"set": "lab_limits", "queues": ["lab-q"], "limits": {"slots": "64"}} in rules      # my project's rule
    slots = [r for r in rules if r["set"] == "max_slots_per_user"]
    assert slots == [{"set": "max_slots_per_user", "queues": ["a40", "a100", "b", "c", "groupa-gpu-pub"],
                      "limits": {"slots": "1040"}}]                                         # not otheruser's line
    c = [r for r in rules if r["set"] == "c_queue_limits"]
    assert c == [{"set": "c_queue_limits", "queues": ["c"], "limits": {"slots": "32"}}]      # the pes rule dropped


def test_spaced_lists_keep_their_queues_and_odd_rules_are_dropped():
    """A '{a, b}' list with spaces must not lose the rule's queues (read as 'every queue')."""
    rules = [r for r in scc_info.parse_rqs(SRQS, "me", "lab") if r["set"] == "groupe_queue_limits"]
    assert rules == [{"set": "groupe_queue_limits", "queues": ["groupe", "groupe-gpu"], "limits": {"slots": "0"}}]
    snap = snapshot()
    assert cluster.limit(snap, "slots", snap["shared_gpu_queues"]) == 16


def test_names_never_leave_the_scc():
    out = json.dumps(snapshot())
    for name in ("otheruser", "seconduser", "otherproj", "otherlab", "scc-x0", "groupa-gpu\"", "groupd", "@one-gpu"):
        assert name not in out, name


def test_gpu_totals_by_access():
    gpus = {(g["type"], g["mem"], g["access"]): (g["gpus"], g["avail"]) for g in snapshot()["gpus"]}
    assert gpus[("A100", "80G", "shared")] == (4, 0) and gpus[("A40", "48G", "shared")] == (4, 0)
    assert gpus[("A100", "40G", "buyin-idle")] == (4, 0) and gpus[("A100", "80G", "buyin-idle")] == (2, 1)
    assert gpus[("A40", "48G", "buyin-idle")] == (6, 6) and gpus[("A6000", "48G", "none")] == (3, 1)


def test_my_limits_and_summary():
    snap = snapshot()
    assert cluster.my_limits(snap) == {"shared_gpus": 2, "gpu_queue_cores": 16}
    text = "\n".join(cluster.summary(snap))
    assert "2 GPUs at once in the shared GPU queues, 16 cores in them" in text
    assert "A100 80G 0 of 4" in text and "H200 144G 1 of 2" in text and "idle buy-in GPUs (usable when free): 7" in text


def test_gpu_check_lines():
    snap = snapshot()
    lines = cluster.gpu_lines(snap, 1, "8.0", "", "")
    assert len(lines) == 1 and lines[0].startswith(" GPUs on the SCC matching gpu_c >= 8.0: 10 shared")
    assert "(A100 80G, A40 48G, H200 144G; 1 free)" in lines[0]
    no_shared_a100 = {**snap, "gpus": [g for g in snap["gpus"] if not (g["type"] == "A100" and g["access"] == "shared")]}
    only_idle = cluster.gpu_lines(no_shared_a100, 1, "8.0", "A100", "")
    assert only_idle[0].startswith(" GPUs on the SCC matching gpu_c >= 8.0, A100: 0 shared (none; 0 free), 6 on buy-in")
    assert only_idle[1].startswith("! only buy-in GPUs match")
    none = cluster.gpu_lines(snap, 1, "9.5", "", "")
    assert len(none) == 1 and none[0].startswith("! no GPU on the SCC matches gpu_c >= 9.5")
    assert cluster.gpu_lines(None, 1, "8.0", "", "") == []


def test_save_keeps_only_expected_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    raw = snapshot()
    raw["gpus"][0]["host"] = "scc-x02"                      # anything unexpected is dropped
    raw["extra"] = {"users": ["otheruser"]}
    cluster.save(json.dumps(raw))
    stored = (tmp_path / "scc-kit" / "cluster.json").read_text()
    assert "scc-x02" not in stored and "otheruser" not in stored and cluster.load()["gpus"]
    assert not cluster.stale() and cluster.stale({"at": time.time() - 2 * 86400})


def test_remote_script_runs_with_stand_in_tools(tmp_path):
    """The script as piped to the SCC, with qconf and qgpus replaced by the fixtures."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "qconf").write_text(f"#!/bin/sh\ncat '{DATA / 'qconf_srqs.txt'}'\n")
    (bin_ / "qgpus").write_text(f"#!/bin/sh\ncat '{DATA / 'qgpus_v.txt'}'\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    if os.name == "nt":
        pytest.skip("needs bash -lc")
    script = subprocess.run([sys.executable, "-m", "scc_kit.cluster", "remote-script"], capture_output=True,
                            text=True, check=True).stdout
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "USER": "me", "BASH_ENV": ""}
    # a login profile that prints to stdout (R-2): its lines come before and after the snapshot
    r = subprocess.run(["bash", "-c", f'echo "Welcome {{user}}! {{\\"motd\\": 1}}"; export PATH="{bin_}:$PATH"; '
                        f'python3 - lab; echo "module python3 loaded"'], input=script, env=env,
                       capture_output=True, text=True)
    assert "Welcome" in r.stdout
    snap = cluster.machine_json(r.stdout)
    assert snap["errors"] == [] and cluster.my_limits(cluster.clean(snap))["shared_gpus"] == 2, r.stderr


@needs_linux
def test_preview_shows_matching_gpus(proj, scc, env):
    cache = Path(env["XDG_CACHE_HOME"]) / "scc-kit"
    cache.mkdir(parents=True)
    (cache / "cluster.json").write_text(json.dumps(snapshot()))
    (proj / "jobs").mkdir(exist_ok=True)
    script = ("#!/bin/bash -l\n#$ -P lab\n#$ -N g\n#$ -cwd\n#$ -l h_rt=01:00:00\n#$ -l gpus=1\n#$ -l gpu_c={c}\n"
              "echo hi\n")
    (proj / "jobs" / "g.sh").write_text(script.format(c="8.0"))
    r = scc(proj, "preview", "jobs/g.sh", check=False)
    assert r.returncode == 0 and " GPUs on the SCC matching gpu_c >= 8.0: 10 shared" in r.stdout, r.stdout + r.stderr
    (proj / "jobs" / "g.sh").write_text(script.format(c="9.5"))
    r = scc(proj, "preview", "jobs/g.sh", check=False)
    assert "! no GPU on the SCC matches gpu_c >= 9.5" in r.stdout
    d = scc(proj, "doctor", check=False).stdout
    assert "2 GPUs at once in the shared queues, as limits.shared_gpus" in d
    assert "16 cores at once in the shared GPU queues: 8 per GPU" in d
    status = scc(proj, "status").stdout
    assert "SCC: your limits: 2 GPUs at once in the shared GPU queues" in status
