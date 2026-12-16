"""scc_run.py (the SCC-side runner) and scc_pool.py: stdlib only, Python 3.8 syntax."""
import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from .conftest import MODEL

PKG = Path(__file__).resolve().parent.parent / "src" / "scc_kit"


@pytest.mark.parametrize("name", ["run.py", "pool.py"])
def test_python38_syntax_and_stdlib_only(name):
    tree = ast.parse((PKG / name).read_text(), feature_version=(3, 8))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{name}: relative import (it runs on its own on the SCC)"
            assert node.module in ("__future__", "typing", "pathlib", "dataclasses", "xml.sax.saxutils"), node.module


def runner(tmp_path, *args, env=None):
    """Run run.py as a script, the way jobs do (as $SCC_KIT/scc_run.py), without scc_kit importable."""
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "model.py").write_text(MODEL)
    (tmp_path / "pkg").mkdir(exist_ok=True)
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "mod.py").write_text(
        "def f(a, b=2):\n    return a * b\n\n"
        "def stop():\n    import scc_kit\n    raise scc_kit.Stop('checkpoint saved')\n")
    script = tmp_path / "kit" / "scc_run.py"
    script.parent.mkdir(exist_ok=True)
    script.write_text((PKG / "run.py").read_text())
    return subprocess.run([sys.executable, "-I", str(script), *args], cwd=tmp_path, capture_output=True, text=True,
                          env=env)


def test_file_target_saves_return_value(tmp_path):
    r = runner(tmp_path, "--job", "sweep", "--call", "7", "src/model.py:run_case", '{"phi": 0.1, "seed": 3}')
    assert r.returncode == 0, r.stderr
    files = list((tmp_path / "results" / ".runs" / "sweep").glob("*.json"))
    assert len(files) == 1
    saved = json.loads(files[0].read_text())
    assert saved["value"] == {"phi": 0.1, "seed": 3, "out": None} and saved["call"] == "7"
    assert saved["target"] == "src/model.py:run_case" and saved["args"] == {"phi": 0.1, "seed": 3}
    # the same call (whatever its number after an edit) writes the same file; another call another
    runner(tmp_path, "--job", "sweep", "--call", "3", "src/model.py:run_case", '{"seed": 3, "phi": 0.1}')
    assert len(list((tmp_path / "results" / ".runs" / "sweep").glob("*.json"))) == 1
    runner(tmp_path, "--job", "sweep", "--call", "7", "src/model.py:run_case", '{"phi": 0.2, "seed": 3}')
    assert len(list((tmp_path / "results" / ".runs" / "sweep").glob("*.json"))) == 2


def test_module_target_positional(tmp_path):
    r = runner(tmp_path, "--job", "j", "--call", "1", "pkg.mod:f", "[5, 3]")
    assert r.returncode == 0, r.stderr
    [f] = (tmp_path / "results" / ".runs" / "j").glob("*.json")
    assert json.loads(f.read_text())["value"] == 15


def test_exception_exit_1_and_traceback(tmp_path):
    r = runner(tmp_path, "src/model.py:boom", '{"x": 4}')
    assert r.returncode == 1 and "ValueError: bad x 4" in r.stderr


def test_stop_and_systemexit3_mean_resubmit(tmp_path):
    r = runner(tmp_path, "pkg.mod:stop")
    assert r.returncode == 3 and "resubmit" in r.stdout
    r = runner(tmp_path, "src/model.py:stopper")
    assert r.returncode == 3


def test_bad_target_and_json(tmp_path):
    assert runner(tmp_path, "src/model.py:nothere").returncode == 1
    assert runner(tmp_path, "src/model.py:run_case", "{bad").returncode == 2


def test_resume_status_follows_the_setting(tmp_path):
    """Review D-9: Stop exits with resume_exit (SCC_RESUME_EXIT in jobs), not a fixed 3."""
    import os
    base = {k: v for k, v in os.environ.items() if "RESUME_EXIT" not in k}
    r = runner(tmp_path, "pkg.mod:stop", "{}", env=base)
    assert r.returncode == 3, r.stdout + r.stderr
    r = runner(tmp_path, "pkg.mod:stop", "{}", env={**base, "SCC_RESUME_EXIT": "4"})
    assert r.returncode == 4 and "stopped early" in r.stdout
    # D2-2: 0 means resuming is off: stopping early is then a failure, not "resubmit"
    r = runner(tmp_path, "pkg.mod:stop", "{}", env={**base, "SCC_RESUME_EXIT": "0"})
    assert r.returncode == 1 and "resuming is off" in r.stdout and "resubmit to continue" not in r.stdout


def test_systemexit_message_is_printed(tmp_path):
    (tmp_path / "pkg").mkdir(exist_ok=True)
    r = runner(tmp_path, "pkg.mod:f", "{}")             # sets up the package; f needs 'a'
    (tmp_path / "pkg" / "mod.py").write_text("def bail():\n    raise SystemExit('input file missing')\n")
    script = tmp_path / "kit" / "scc_run.py"
    r = subprocess.run([sys.executable, "-I", str(script), "pkg.mod:bail", "{}"], cwd=tmp_path,
                       capture_output=True, text=True)
    assert r.returncode == 1 and "input file missing" in r.stderr


def test_src_layout_module_target(tmp_path):
    """R-8: module:function under src/ (accepted by the local check) also works in jobs."""
    (tmp_path / "src" / "mypkg").mkdir(parents=True)
    (tmp_path / "src" / "mypkg" / "__init__.py").write_text("")
    (tmp_path / "src" / "mypkg" / "core.py").write_text("def g(x):\n    return x + 1\n")
    r = runner(tmp_path, "--job", "s", "mypkg.core:g", "[1]")
    assert r.returncode == 0, r.stderr
