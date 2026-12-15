import json
from pathlib import Path

import pytest

from scc_kit import config


def test_layers_and_origins(proj, scc, tmp_path):
    out = json.loads(scc(proj, "config", "--json").stdout)
    assert out["values"]["project"] == "lab"
    assert "user" in out["origins"]["project"] and out["origins"]["project"].endswith(":5")
    assert out["values"]["remote_dir"] == "/projectnb/lab/me/proj"
    assert out["origins"]["remote_dir"].startswith("project ")
    assert out["origins"]["limits.max_tc"] == "default"
    assert out["errors"] == []


def test_env_override(proj, scc, env):
    env["SCC_LIMITS_MAX_TC"] = "4"
    out = json.loads(scc(proj, "config", "--json").stdout)
    assert out["values"]["limits.max_tc"] == 4
    assert out["origins"]["limits.max_tc"] == "environment SCC_LIMITS_MAX_TC"


def test_set_keeps_comments_and_validates(proj, scc):
    before = (proj / "scc.toml").read_text()
    scc(proj, "config", "set", "remote_dir", "/projectnb/lab/me/other")
    scc(proj, "config", "set", "limits.max_tc", "8")          # not in the project file yet
    after = (proj / "scc.toml").read_text()
    assert "# where this project is mirrored" in after
    assert 'remote_dir = "/projectnb/lab/me/other"' in after
    assert len(after.splitlines()) == len(before.splitlines()) + 1
    out = json.loads(scc(proj, "config", "--json").stdout)
    assert out["values"]["limits.max_tc"] == 8 and out["values"]["remote_dir"].endswith("/other")
    bad = scc(proj, "config", "set", "limits.max_hrt", "13h", check=False)
    assert bad.returncode == 2 and "H:MM:SS" in bad.stderr
    bad = scc(proj, "config", "set", "limits.max_hrt", "800:00:00", check=False)
    assert bad.returncode == 2 and "720:00:00" in bad.stderr
    bad = scc(proj, "config", "set", "remote_dir", "/home/me", check=False)
    assert bad.returncode == 2 and "/projectnb" in bad.stderr
    bad = scc(proj, "config", "set", "nonsense", "1", check=False)
    assert bad.returncode == 2 and "unknown setting" in bad.stderr


def test_user_set_and_unknown_key_in_file(proj, scc, env):
    scc(proj, "config", "set", "--user", "job.cores", "4")
    out = json.loads(scc(proj, "config", "--json").stdout)
    assert out["values"]["job.cores"] == 4
    (proj / "scc.toml").write_text((proj / "scc.toml").read_text() + "max_tc = 3\n")
    r = scc(proj, "config", check=False)
    assert r.returncode == 2 and "unknown setting 'max_tc' (did you mean limits.max_tc?)" in r.stdout
    r = scc(proj, "status", check=False)                    # every command refuses bad settings
    assert r.returncode == 2 and "unknown setting" in r.stderr


def test_pyproject_table(tmp_path, scc):
    p = tmp_path / "pyproj"
    p.mkdir()
    (p / "pyproject.toml").write_text('[project]\nname = "x"\n\n[tool.ruff]\nline-length = 100\n')
    scc(p, "init", "--yes", "--project", "lab", "--remote-dir", "/projectnb/lab/x", "--extension", "no")
    text = (p / "pyproject.toml").read_text()
    assert "[tool.scc]" in text and 'remote_dir = "/projectnb/lab/x"' in text and "[tool.ruff]" in text
    assert not (p / "scc.toml").exists()
    scc(p, "config", "set", "upload_warn_mb", "50")
    out = json.loads(scc(p, "config", "--json").stdout)
    assert out["values"]["upload_warn_mb"] == 50 and "pyproject.toml" in out["origins"]["upload_warn_mb"]


@pytest.mark.parametrize("text,key,value,expect", [
    ('a = 1  # note\n', "a", 2, 'a = 2  # note'),
    ('[tool.scc]\nx = "a # b"   # c\n', "x", "z", 'x = "z"   # c'),
])
def test_set_in_text_keeps_trailing_comment(text, key, value, expect):
    prefix = "tool.scc" if "[tool.scc]" in text else ""
    assert expect in config.set_in_text(text, prefix, key, value)


PYPROJECT_WITH_INDEX = """[project]
name = "x"

[tool.scc]
remote_dir = "/projectnb/lab/me/p"   # where it goes

[[tool.uv.index]]
name = "pytorch"
url = "https://download.pytorch.org/whl/cu121"
"""


@pytest.mark.parametrize("key,value", [("job_name", "myjob"), ("limits.max_tc", 4), ("fetch_dirs", ["results"])])
def test_set_in_text_never_writes_into_an_array_of_tables(key, value):
    """Review D-3: a key added to [tool.scc] must not land in a following [[tool.uv.index]]."""
    import tomllib
    new = config.set_in_text(PYPROJECT_WITH_INDEX, "tool.scc", key, value)
    data = tomllib.loads(new)
    node = data["tool"]["scc"]
    for part in key.split("."):
        node = node[part]
    assert node == value
    assert data["tool"]["uv"]["index"] == [{"name": "pytorch", "url": "https://download.pytorch.org/whl/cu121"}]
    assert "# where it goes" in new


def test_set_in_text_user_file_and_new_tables():
    import tomllib
    text = "# my defaults\nhost = \"scc\"\n\n[polling]\nqueue_sec = 60  # fast\n"
    new = config.set_in_text(text, "", "project", "lab")
    new = config.set_in_text(new, "", "limits.max_tc", 4)
    new = config.set_in_text(new, "", "polling.queue_sec", 90)
    assert tomllib.loads(new) == {"host": "scc", "project": "lab", "limits": {"max_tc": 4},
                                  "polling": {"queue_sec": 90}}
    assert "# my defaults" in new and "queue_sec = 90  # fast" in new
    # no [tool] at all: the table is created
    assert tomllib.loads(config.set_in_text('[project]\nname = "x"\n', "tool.scc", "job_name", "j"))[
        "tool"]["scc"] == {"job_name": "j"}
    with pytest.raises(ValueError):                         # [tool.scc] isn't a table: refuse
        config.set_in_text('tool = { scc = 3 }\n', "tool.scc", "job_name", "j")


def test_init_fills_an_empty_tool_table(tmp_path, scc):
    """Review D-4: an empty [tool.scc] is filled in, never declared twice."""
    import tomllib
    p = tmp_path / "pyproj"
    p.mkdir()
    (p / "pyproject.toml").write_text('[project]\nname = "x"\n\n[tool.scc]\n\n[tool.ruff]\nline-length = 100\n')
    scc(p, "init", "--yes", "--project", "lab", "--remote-dir", "/projectnb/lab/me/p", "--extension", "no")
    text = (p / "pyproject.toml").read_text()
    data = tomllib.loads(text)                              # still valid TOML
    assert text.count("[tool.scc]") == 1 and data["tool"]["scc"]["remote_dir"] == "/projectnb/lab/me/p"
    assert data["tool"]["ruff"] == {"line-length": 100}
    out = json.loads(scc(p, "config", "--json").stdout)
    assert out["values"]["remote_dir"] == "/projectnb/lab/me/p"


def test_config_set_keeps_a_symlink(tmp_path, scc, env):
    import os
    real = tmp_path / "dotfiles" / "scc.toml"
    real.parent.mkdir()
    user = Path(env["SCC_USER_CONFIG"])
    user.parent.mkdir(parents=True, exist_ok=True)
    real.write_text('host = "scc"\nproject = "lab"\n')
    os.symlink(real, user)
    scc(tmp_path, "config", "set", "--user", "limits.max_tc", "4")
    assert user.is_symlink() and "max_tc = 4" in real.read_text()


def test_engine_env():
    cfg = config.load(None, env={})
    e = cfg.engine_env()
    assert e["MAX_HRT"] == "12:00:00" and e["FETCH_DIRS"] == "results logs" and e["REQUIRE_BUYIN"] == "0"


def test_restricted_dir_needs_scc4(proj, scc, env):
    home = Path(env["HOME"])
    (home / ".ssh" / "config").write_text("Host scc\n  HostName scc1.bu.edu\nHost scc4\n  HostName scc4.bu.edu\n")
    scc(proj, "config", "set", "remote_dir", "/restricted/projectnb/lab/me/proj")
    (proj / "jobs").mkdir(exist_ok=True)
    bad = scc(proj, "preview", "jobs/none.sh", check=False)
    assert bad.returncode == 2 and "scc4.bu.edu" in bad.stderr
    scc(proj, "config", "set", "host", "scc4")
    r = scc(proj, "preview", "jobs/none.sh", check=False)
    assert "scc4.bu.edu" not in r.stderr
