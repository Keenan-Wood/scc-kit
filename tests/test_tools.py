"""The rsync the engine runs (scc_kit.tools): rsync 3 or later, found even where a login shell
puts macOS's own first; macOS's openrsync and rsync 2.6.9 are refused before anything reaches
the SCC (review M-5, M-17). Fake rsync programs print the real version banners.
"""
import stat

import pytest

from scc_kit import config, tools

from .conftest import needs_linux
from .test_remote_commands import scc_run, stubbed  # noqa: F401  (fixture)

BANNERS = {
    "brew": "rsync  version 3.4.1  protocol version 32\nCopyright (C) 1996-2025 by Andrew Tridgell, "
            "Wayne Davison, and others.\n",
    "apple": "rsync  version 2.6.9  protocol version 29\nCopyright (C) 1996-2006 by Andrew Tridgell, "
             "Wayne Davison and others.\n",
    "openrsync": "openrsync: protocol version 29\nrsync version 2.6.9 compatible\n",
}


@pytest.mark.parametrize("name, label, ok", [
    ("brew", "rsync 3.4.1", True),
    ("apple", "rsync 2.6.9", False),
    ("openrsync", "openrsync (rsync 2.6.9 compatible)", False),
])
def test_banners_are_read(name, label, ok, monkeypatch):
    class R:
        stdout, stderr = BANNERS[name], ""
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: R())
    assert tools.probe("/x/rsync") == (label, ok)


def fake(folder, banner, log=None):
    """An rsync that prints BANNER for --version and otherwise logs its call (to LOG)."""
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "rsync"
    body = f"#!/bin/sh\nif [ \"$1\" = --version ]; then printf '%s' '{banner}'; exit 0; fi\n"
    if log:
        body += f"echo \"$0 $*\" >> '{log}'\n"
    f.write_text(body)
    f.chmod(f.stat().st_mode | stat.S_IXUSR)
    return str(f)


@needs_linux
def test_the_first_rsync_3_is_used(tmp_path, monkeypatch):
    """A login shell on macOS finds /usr/bin/rsync (Apple's) first: Homebrew's is found anyway."""
    fake(tmp_path / "usr-bin", BANNERS["openrsync"])
    brew = fake(tmp_path / "homebrew", BANNERS["brew"])
    monkeypatch.setattr(tools, "PLACES", (brew,))
    env = {"PATH": str(tmp_path / "usr-bin")}
    assert tools.find_rsync("", env) == tools.Tool(brew, "rsync 3.4.1")
    env["PATH"] = f"{tmp_path / 'homebrew'}:{env['PATH']}"
    assert tools.find_rsync("", env).path == brew


@needs_linux
def test_only_old_rsyncs_are_refused_with_the_fix(tmp_path, monkeypatch):
    apple = fake(tmp_path / "usr-bin", BANNERS["apple"])
    monkeypatch.setattr(tools, "PLACES", (str(tmp_path / "none" / "rsync"),))
    real_fix = tools.fix
    monkeypatch.setattr(tools, "fix", lambda: real_fix("darwin"))
    with pytest.raises(tools.ToolError) as e:
        tools.find_rsync("", {"PATH": str(tmp_path / "usr-bin")})
    assert f"{apple}: rsync 2.6.9" in str(e.value) and "brew install rsync" in str(e.value)
    monkeypatch.setattr(tools, "fix", lambda: real_fix("linux"))
    with pytest.raises(tools.ToolError, match="none found.*package manager"):
        tools.find_rsync("", {"PATH": str(tmp_path / "empty")})


@needs_linux
def test_a_chosen_rsync_must_be_rsync_3(tmp_path, monkeypatch):
    """The setting tools.rsync (your config, or SCC_TOOLS_RSYNC): what you chose, or an error
    with the fix (never a silent fallback to another rsync)."""
    good = fake(tmp_path / "good", BANNERS["brew"])
    old = fake(tmp_path / "old", BANNERS["openrsync"])
    monkeypatch.setattr(tools, "PLACES", ())
    env = {"PATH": str(tmp_path / "good")}
    assert tools.find_rsync(good, {"PATH": ""}).path == good
    with pytest.raises(tools.ToolError, match="tools.rsync is .*openrsync.*rsync 3 or later. (Apple|install)"):
        tools.find_rsync(old, env)
    with pytest.raises(tools.ToolError, match="tools.rsync is .*not a program that runs"):
        tools.find_rsync(str(tmp_path / "missing"), env)


def test_tools_rsync_is_yours_only(proj, env, scc, monkeypatch):
    """A project's settings can't choose a program the kit runs: an error, not a warning."""
    monkeypatch.setenv("SCC_USER_CONFIG", env["SCC_USER_CONFIG"])
    (proj / "scc.toml").write_text((proj / "scc.toml").read_text() + '\n[tools]\nrsync = "/tmp/x/rsync"\n')
    cfg = config.load(proj, env)
    assert any("tools.rsync can be set only in your own settings" in e for e in cfg.errors), cfg.errors
    r = scc(proj, "config", "set", "tools.rsync", "/opt/homebrew/bin/rsync", check=False)
    assert r.returncode == 2 and "--user" in r.stderr, r.stderr
    assert config.check("tools.rsync", "rsync") and not config.check("tools.rsync", "/opt/homebrew/bin/rsync")


@needs_linux
def test_preview_and_submit_stop_before_the_scc_without_rsync_3(stubbed, tmp_path):  # noqa: F811
    proj, e, log = stubbed
    e = {**e, "SCC_TOOLS_RSYNC": fake(tmp_path / "apple", BANNERS["openrsync"])}
    for args in (("preview", "jobs/hand.sh"), ("submit", "jobs/hand.sh"), ("fetch",), ("session",)):
        r = scc_run(e, proj, *args)
        assert r.returncode == 2 and "rsync 3 or later" in r.stderr and "before contacting" in r.stderr, (args, r.stderr)
    assert not log.exists() or not log.read_text(), log.read_text()


@needs_linux
def test_the_engine_runs_the_rsync_found(stubbed, tmp_path):  # noqa: F811
    """The upload preview runs the rsync found (here the one chosen), not whichever rsync PATH
    finds first; a watcher the engine starts finds its own (SCC_KIT_RSYNC isn't a choice)."""
    proj, e, log = stubbed
    calls = tmp_path / "calls.txt"
    real = e["REAL_RSYNC"]
    chosen = tmp_path / "chosen" / "rsync"
    chosen.parent.mkdir()
    chosen.write_text(f"#!/bin/sh\necho \"$*\" >> '{calls}'\nexec '{real}' \"$@\"\n")
    chosen.chmod(chosen.stat().st_mode | stat.S_IXUSR)
    r = scc_run({**e, "SCC_TOOLS_RSYNC": str(chosen)}, proj, "preview", "jobs/hand.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls.is_file() and "--out-format" in calls.read_text()
    other = fake(tmp_path / "other", BANNERS["brew"])
    assert tools.find_rsync("", {"PATH": str(tmp_path / "other"), "SCC_KIT_RSYNC": str(chosen)}).path == other
