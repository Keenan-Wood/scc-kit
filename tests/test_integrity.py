"""The installed kit against its wheel's RECORD (1.3.3): `scc doctor` names a changed file, and the
engine doesn't run with a changed engine or job-side file. A scratch install layout, never the real one."""
import base64
import hashlib
import os
from importlib import metadata

import pytest

from scc_kit import cli, config, integrity


def install(site, files):
    """A dist-info for scc-kit in SITE, with FILES (relative path -> bytes) and their RECORD."""
    info = site / "scc_kit-9.9.9.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: scc-kit\nVersion: 9.9.9\n", encoding="utf-8")
    lines = []
    for rel, data in files.items():
        p = site / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        lines.append(f"{rel},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()},{len(data)}")
    (info / "RECORD").write_text("\n".join(lines + ["scc_kit-9.9.9.dist-info/RECORD,,"]) + "\n", encoding="utf-8")
    return metadata.PathDistribution(info)


def test_a_changed_or_missing_file_is_named(tmp_path):
    dist = install(tmp_path, {"scc_kit/cli.py": b"x = 1\n", "scc_kit/data/engine/scc-submit": b"#!/bin/bash\n",
                              "scc_kit/run.py": b"r = 1\n"})
    assert integrity.changed(dist=dist) == [] and integrity.changed(True, dist) == []
    (tmp_path / "scc_kit" / "cli.py").write_bytes(b"x = 2\n")
    assert integrity.changed(dist=dist) == ["scc_kit/cli.py"]
    assert integrity.changed(True, dist) == []                       # (not what runs with the SCC login)
    (tmp_path / "scc_kit" / "data" / "engine" / "scc-submit").write_bytes(b"#!/bin/bash\nexit 0\n")
    (tmp_path / "scc_kit" / "run.py").unlink()
    assert integrity.changed(True, dist) == ["scc_kit/data/engine/scc-submit", "scc_kit/run.py"]
    assert "scc_kit/run.py" in integrity.describe(integrity.changed(dist=dist))


def test_a_source_checkout_has_nothing_to_compare_with(tmp_path):
    assert integrity.changed(dist=install(tmp_path, {})) is None
    assert integrity.changed() is None or isinstance(integrity.changed(), list)   # (this test run's own)


@pytest.mark.skipif(os.name == "nt", reason="the engine runs in WSL")
def test_a_changed_engine_never_runs(env, tmp_path, monkeypatch, capsys):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "scc.toml").write_text('project = "lab"\nremote_dir = "/projectnb/lab/me/proj"\n', encoding="utf-8")
    for k in ("SCC_USER_CONFIG", "XDG_CACHE_HOME", "HOME"):
        monkeypatch.setenv(k, env[k])
    monkeypatch.setattr(integrity, "changed", lambda engine_only=False, dist=None: ["scc_kit/data/engine/scc-lib.sh"])
    monkeypatch.setattr(cli.subprocess, "call", lambda *a, **k: pytest.fail("the engine ran"))
    p = cli.Project(root, config.load(root))
    assert p.engine("scc-submit", "--yes", "jobs/x.sh") == 2
    out = capsys.readouterr().err
    assert "scc-lib.sh" in out and "Stopped before contacting the SCC" in out and "uv tool install --force" in out
