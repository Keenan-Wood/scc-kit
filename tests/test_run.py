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


def runner(tmp_path, *args):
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
    return subprocess.run([sys.executable, "-I", str(script), *args], cwd=tmp_path, capture_output=True, text=True)


def test_file_target_saves_return_value(tmp_path):
    r = runner(tmp_path, "--job", "sweep", "--call", "7", "src/model.py:run_case", '{"phi": 0.1, "seed": 3}')
    assert r.returncode == 0, r.stderr
    saved = json.loads((tmp_path / "results" / ".runs" / "sweep" / "7.json").read_text())
    assert saved == {"phi": 0.1, "seed": 3, "out": None}


def test_module_target_positional(tmp_path):
    r = runner(tmp_path, "--job", "j", "--call", "1", "pkg.mod:f", "[5, 3]")
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "results" / ".runs" / "j" / "1.json").read_text()) == 15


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
