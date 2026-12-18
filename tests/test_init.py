import json
import shutil
import time
from pathlib import Path

from scc_kit.init import POINTER

OLD = Path(__file__).parent / "data" / "oldkit"


def test_fresh_project_files(proj):
    assert (proj / "scc.toml").is_file()
    assert (proj / ".sccignore").is_file()
    skill = (proj / ".claude" / "skills" / "scc-jobs" / "SKILL.md").read_text()
    assert skill.startswith("---\nname: scc-jobs\n") and "@@" not in skill
    assert not (proj / ".claude" / "scc.md").exists()
    assert (proj / "CLAUDE.md").read_text().strip().endswith(POINTER)
    settings = json.loads((proj / ".claude" / "settings.json").read_text())
    s = settings["permissions"]
    assert "Bash(scc preview *)" in s["ask"] and "Bash(scc new *)" in s["ask"]       # they run spec Python
    assert "Bash(scc preview *)" not in s["allow"] and "Bash(scc submit *)" in s["deny"]
    guard = proj / ".claude" / "hooks" / "scc-guard.sh"
    assert guard.is_file() and "@@" not in guard.read_text()
    cmds = [h["command"] for e in settings["hooks"]["PreToolUse"] for h in e["hooks"]]
    assert cmds == ['bash "$CLAUDE_PROJECT_DIR/.claude/hooks/scc-guard.sh"']
    assert not (proj / "tools").exists() and not (proj / ".vscode").exists()


def test_settings_from_an_older_kit_are_moved_to_ask(proj, scc):
    """A project set up by 1.0.0 allowed scc new/preview; init now asks, and adds the hook once."""
    p = proj / ".claude" / "settings.json"
    s = json.loads(p.read_text())
    s["permissions"]["allow"] += ["Bash(scc preview:*)", "Bash(scc new:*)", "Bash(make:*)"]
    s["permissions"].pop("ask")
    s["hooks"] = {"PreToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "mine.sh"}]}]}
    p.write_text(json.dumps(s))
    scc(proj, "init", "--yes", "--extension", "no")
    scc(proj, "init", "--yes", "--extension", "no")                          # twice: no duplicates
    s = json.loads(p.read_text())
    assert "Bash(scc new:*)" not in s["permissions"]["allow"] and "Bash(make:*)" in s["permissions"]["allow"]
    assert "Bash(scc new *)" in s["permissions"]["ask"] and "Bash(scc new:*)" not in s["permissions"]["ask"]
    cmds = [h["command"] for e in s["hooks"]["PreToolUse"] for h in e["hooks"]]
    assert cmds == ["mine.sh", 'bash "$CLAUDE_PROJECT_DIR/.claude/hooks/scc-guard.sh"']


def test_guard_entry_and_rules_from_1_1_0_are_upgraded(proj, scc):
    """C2-6: a 1.1.0 guard entry lacks onFailure/timeout, so a guard that fails lets the command
    run; C2-15: Write() rules never match; C2-19: the files that steer the SCC are asked about."""
    p = proj / ".claude" / "settings.json"
    s = json.loads(p.read_text())
    guard = {"type": "command", "command": 'bash "$CLAUDE_PROJECT_DIR/.claude/hooks/scc-guard.sh"'}
    s["hooks"]["PreToolUse"] = [{"matcher": "Bash", "hooks": [guard]}]
    s["permissions"]["ask"] = ["Bash(scc preview:*)", "Bash(scc new:*)", "Edit(scc.toml)", "Write(scc.toml)"]
    p.write_text(json.dumps(s))
    r = scc(proj, "init", "--yes", "--extension", "no")
    s = json.loads(p.read_text())
    [entry] = s["hooks"]["PreToolUse"]
    assert entry["hooks"] == [{**guard, "timeout": 30, "onFailure": "block"}], r.stdout
    ask = s["permissions"]["ask"]
    assert "Write(scc.toml)" not in ask and "Edit(scc.toml)" not in ask
    assert {"Edit(/scc.toml)", "Edit(/.scc/**)", "Edit(/.claude/**)", "Edit(/.sccignore)"} <= set(ask)
    assert "Bash(uv run -m scc_kit *)" in s["permissions"]["deny"]
    assert {"Edit(/.claude/hooks/scc-guard.sh)", "Edit(/.claude/skills/scc-jobs/**)", "Edit(~/.local/bin/scc)",
            "Edit(~/.local/share/uv/tools/scc-kit/**)"} <= set(s["permissions"]["deny"])   # 1.3.3: the kit is the user's
    assert not [r for r in s["permissions"]["deny"] if r.endswith(":*)")]          # the old form replaced
    assert "0 change(s)" in scc(proj, "init", "--yes", "--extension", "no").stdout


def test_rerun_is_unchanged(proj, scc):
    r = scc(proj, "init", "--yes", "--extension", "no")
    assert "0 change(s)" in r.stdout, r.stdout


def test_claude_md_pointer_appended_once(tmp_path, scc):
    p = tmp_path / "p"
    p.mkdir()
    (p / "CLAUDE.md").write_text("# My project\n\nUse ruff.\n")
    for _ in range(2):
        scc(p, "init", "--yes", "--project", "lab", "--remote-dir", "/projectnb/lab/p", "--extension", "no")
    text = (p / "CLAUDE.md").read_text()
    assert text.startswith("# My project") and text.count(POINTER) == 1


def make_old_project(root: Path) -> Path:
    """An old scc-install layout, as projects had before the rework."""
    (root / "tools").mkdir(parents=True)
    shutil.copy(OLD / "scc.conf", root / "tools" / "scc.conf")
    for name in ("scc-submit", "scc_jobs.py", "scc_jobs.py.bak", "scc_jobs.py.bak.1", "scc-lib.sh", "scc_pool.py"):
        (root / "tools" / name).write_text("# old kit file\n")
    (root / "tools" / "my_helper.py").write_text("# the project's own tool\n")
    (root / "scc-status" / "src").mkdir(parents=True)
    (root / "scc-status" / "src" / "model.js").write_text("// old\n")
    (root / "jobs").mkdir()
    shutil.copy(OLD / "TEMPLATE.sh", root / "jobs" / "TEMPLATE.sh")
    shutil.copy(OLD / "TEMPLATE_pool.sh", root / "jobs" / "sweep_pool.sh")
    tasks = json.loads((OLD / "tasks.json").read_text())
    tasks["tasks"].append({"label": "my build", "type": "shell", "command": "make"})
    (root / ".vscode").mkdir()
    (root / ".vscode" / "tasks.json").write_text(json.dumps(tasks))
    (root / ".claude").mkdir()
    settings = json.loads((OLD / "claude-settings.json").read_text())
    settings["permissions"]["allow"].append("Bash(make:*)")
    (root / ".claude" / "settings.json").write_text(json.dumps(settings))
    (root / "CLAUDE.md").write_text("# Notes\n\nKeep this.\n\n" + (OLD / "CLAUDE-section.md").read_text()
                                    + "\n## Other\n\nAnd this.\n")
    (root / ".scc").mkdir()
    (root / ".scc" / "jobs.json").write_text('{"jobs": {}}\n')
    return root


def test_migration(tmp_path, scc):
    p = make_old_project(tmp_path / "old")
    r = scc(p, "init", "--yes", "--extension", "no")
    # settings: lab-wide values to your defaults, the rest to the project
    user = (tmp_path / "user" / "config.toml").read_text()
    assert 'project = "yourproject"' in user and 'host = "scc"' in user
    proj = (p / "scc.toml").read_text()
    assert 'remote_dir = "/projectnb/yourproject/you/myproject"' in proj
    assert 'job_name = "MyJob"' in proj
    out = json.loads(scc(p, "config", "--json").stdout)
    assert out["errors"] == []
    # old kit files moved, the project's own kept
    assert sorted(x.name for x in (p / "tools").iterdir()) == ["my_helper.py"]
    assert (p / ".scc" / "old-kit" / "tools" / "scc.conf").is_file()
    assert (p / ".scc" / "old-kit" / "tools" / "scc_jobs.py.bak.1").is_file()
    assert not (p / "scc-status").exists() and (p / ".scc" / "old-kit" / "scc-status").is_dir()
    # tasks: kit tasks and inputs gone, the user's kept
    t = json.loads((p / ".vscode" / "tasks.json").read_text())
    assert [x["label"] for x in t["tasks"]] == ["my build"] and t.get("inputs", []) == []
    # permissions: old kit rules swapped for new, the user's kept
    s = json.loads((p / ".claude" / "settings.json").read_text())["permissions"]
    flat = s["allow"] + s["deny"]
    assert not any("tools/scc" in r and "uv/tools/scc-kit" not in r for r in flat) and "Bash(wsl *)" not in flat
    assert "Bash(make:*)" in s["allow"] and "Bash(scc submit *)" in s["deny"]
    # CLAUDE.md: the section is now one pointer; the rest kept
    md = (p / "CLAUDE.md").read_text()
    assert md.count("## SCC batch jobs") == 1 and POINTER in md and "Keep this." in md and "And this." in md
    assert "Required directives" not in md
    # job scripts: tools/scc_pool.py rewritten
    assert '"$SCC_KIT/scc_pool.py" run' in (p / "jobs" / "sweep_pool.sh").read_text()
    assert (p / ".scc" / "jobs.json").read_text() == '{"jobs": {}}\n'
    # a second run finds nothing to do
    r = scc(p, "init", "--yes", "--extension", "no")
    assert "0 change(s)" in r.stdout, r.stdout


def test_migration_refused_while_old_watcher_runs(tmp_path, scc):
    p = make_old_project(tmp_path / "old")
    (p / ".scc" / "watch.heartbeat").write_text(f"{time.time()}\n")
    r = scc(p, "init", "--yes", "--extension", "no", check=False)
    assert r.returncode == 1 and "old-style watcher is running" in r.stderr
    assert (p / "tools" / "scc.conf").is_file()


def test_old_layout_commands_point_to_init(tmp_path, scc):
    p = make_old_project(tmp_path / "old")
    r = scc(p, "status", check=False)
    assert r.returncode == 2 and "scc init" in r.stderr


def test_host_found_not_asked(tmp_path, scc):
    """init takes the Host block's alias without asking, and the remote_dir default uses its User."""
    p = tmp_path / "fresh"
    p.mkdir()
    r = scc(p, "init", "--yes", "--project", "lab", "--extension", "no")
    assert "SSH host: scc" in r.stdout and "Host alias" not in r.stdout
    assert 'host = "scc"' in (tmp_path / "user" / "config.toml").read_text()
    assert 'remote_dir = "/projectnb/lab/bu_me/fresh"' in (p / "scc.toml").read_text()


def test_server_name_becomes_alias(tmp_path, scc, env):
    p = tmp_path / "fresh"
    p.mkdir()
    r = scc(p, "init", "--yes", "--project", "lab", "--host", "scc1.bu.edu", "--extension", "no")
    assert "using its SSH Host alias 'scc'" in r.stdout
    user = tmp_path / "user" / "config.toml"
    assert 'host = "scc"' in user.read_text()
    user.write_text(user.read_text().replace('host = "scc"', 'host = "SCC1.bu.edu"'))   # an old answer
    scc(p, "init", "--yes", "--extension", "no")                                     # rerun repairs it
    assert 'host = "scc"' in user.read_text()
    r = scc(p, "config", "set", "--user", "host", "scc1.bu.edu")
    assert "alias 'scc'" in r.stdout and 'host = "scc"' in user.read_text()
    r = scc(p, "config", "set", "--user", "host", "nowhere", check=False)
    assert r.returncode == 2 and "no 'Host nowhere' block" in r.stderr and "host not changed" in r.stderr
    assert 'host = "scc"' in user.read_text()                                     # refused (review U-5)
    user.write_text(user.read_text().replace('host = "scc"', 'host = "nowhere"'))  # set by hand
    r = scc(p, "doctor", check=False)
    assert "no 'Host nowhere' block" in r.stdout


def test_ssh_include_and_server_name_in_doctor(tmp_path, scc, env):
    ssh = Path(env["HOME"]) / ".ssh"
    (ssh / "conf.d").mkdir()
    (ssh / "conf.d" / "bu").write_text("Host bu-scc\n    HostName scc2.bu.edu\n    User bu_me\n")
    (ssh / "config").write_text("Include conf.d/*\n")
    p = tmp_path / "fresh"
    p.mkdir()
    r = scc(p, "init", "--yes", "--project", "lab", "--extension", "no")
    assert "SSH host: bu-scc" in r.stdout
    user = tmp_path / "user" / "config.toml"
    user.write_text(user.read_text().replace('host = "bu-scc"', 'host = "scc2.bu.edu"'))
    r = scc(p, "doctor", check=False)
    assert "is a server name" in r.stdout and "scc config set --user host bu-scc" in r.stdout


def test_ssh_config_forms_and_inheritance(tmp_path, scc, env):
    """R-1: Keyword=value, quoted values and options inherited from Host * count."""
    ssh = Path(env["HOME"]) / ".ssh"
    (ssh / "config").write_text(
        "Host scc\n    HostName=scc1.bu.edu\n    User \"bu_me\"\n"
        "Host scc4r\n    HostName = scc4.bu.edu\n"
        "Host *\n    ControlMaster auto\n    ControlPath ~/.ssh/cm-%r@%h-%p\n    ControlPersist 10h\n"
        "    ServerAliveInterval 60\n    ConnectTimeout 20\n")
    import os

    from scc_kit import init
    old = os.environ.get("HOME")
    os.environ["HOME"] = env["HOME"]
    try:
        hosts = init.ssh_hosts()
        assert hosts["scc"]["hostname"] == "scc1.bu.edu" and hosts["scc"]["user"] == "bu_me"
        assert hosts["scc4r"]["hostname"] == "scc4.bu.edu" and hosts["scc4r"]["controlmaster"] == "auto"
        os.environ["SCC_SSH_G"] = "0"
        assert init.ssh_effective("scc4r")["hostname"] == "scc4.bu.edu"
    finally:
        os.environ["HOME"] = old
        os.environ.pop("SCC_SSH_G", None)
    p = tmp_path / "p"
    p.mkdir()
    scc(p, "init", "--yes", "--project", "lab", "--remote-dir", "/projectnb/lab/me/p", "--extension", "no")
    r = scc(p, "doctor", check=False)
    assert "lacks" not in r.stdout, r.stdout                     # Host * supplies them
    scc(p, "config", "set", "remote_dir", "/restricted/projectnb/lab/me/p")
    (p / "jobs").mkdir(exist_ok=True)
    r = scc(p, "preview", "jobs/none.sh", check=False)
    assert r.returncode == 2 and "only through scc4.bu.edu" in r.stderr     # host scc -> scc1: refused
    scc(p, "config", "set", "host", "scc4r")                     # HostName= form: scc4 is recognised
    r = scc(p, "preview", "jobs/none.sh", check=False)
    assert "only through scc4.bu.edu" not in r.stderr, r.stderr


def test_ssh_dash_g_is_used_when_allowed(tmp_path, scc, env):
    """R-1: with ssh available (a stub here; tests never run ssh), its -G answer wins."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "ssh").write_text('#!/bin/bash\n[[ $1 == -G ]] || exit 9\n'
                               'printf "hostname scc4.bu.edu\\nuser from_g\\ncontrolmaster auto\\n'
                               'controlpath /x\\ncontrolpersist 600\\nserveraliveinterval 60\\nconnecttimeout 20\\n"\n')
    (stubs / "ssh").chmod(0o755)
    e = {**env, "SCC_SSH_G": "1", "PATH": f"{stubs}:{env.get('PATH', '/usr/bin:/bin')}"}
    from .conftest import run_scc
    p = tmp_path / "p"
    p.mkdir()
    r = run_scc(e, p, "init", "--yes", "--project", "lab", "--extension", "no")
    assert "/projectnb/lab/from_g/p" in (p / "scc.toml").read_text(), r.stdout


def test_restricted_projects_keep_outputs_from_claude(proj, scc, env):
    """S-7: remote_dir under /restricted/: Claude Code may not read results/ or logs/."""
    home = Path(env["HOME"])
    (home / ".ssh" / "config").write_text("Host scc\n  HostName scc1.bu.edu\nHost scc4\n  HostName scc4.bu.edu\n")
    settings = proj / ".claude" / "settings.json"
    assert "Read(/results/**)" not in settings.read_text()
    # S2-2: on at once, not only at the next `scc init`; C2-11: from the project root
    scc(proj, "config", "set", "remote_dir", "/restricted/projectnb/lab/me/proj")
    deny = json.loads(settings.read_text())["permissions"]["deny"]
    assert "Read(/results/**)" in deny and "Read(/logs/**)" in deny
    scc(proj, "config", "set", "fetch_dirs", "results logs out")        # follows fetch_dirs
    assert "Read(/out/**)" in json.loads(settings.read_text())["permissions"]["deny"]
    scc(proj, "config", "set", "host", "scc4")
    scc(proj, "init", "--yes", "--extension", "no")
    scc(proj, "config", "set", "remote_dir", "/projectnb/lab/me/proj")
    assert "Read(/" not in settings.read_text()


def test_init_refuses_settings_it_cant_merge(proj, scc):
    """C2-9: an unreadable or oddly shaped settings file left the project unprotected (or
    crashed init after writing half of it); now init stops first and says what to fix."""
    p = proj / ".claude" / "settings.json"
    for bad in ('{"permissions": {"allow": ["Bash(make test)"]', '{"permissions": null}', "[]",
                '{"hooks": {"PreToolUse": {"matcher": "Bash"}}}', '{"permissions": {"deny": "Bash(ssh:*)"}}'):
        p.write_text(bad)
        r = scc(proj, "init", "--yes", "--extension", "no", check=False)
        assert r.returncode == 1 and ".claude/settings.json" in r.stderr and "Traceback" not in r.stderr, (bad, r.stderr)
        assert p.read_text() == bad                                  # nothing written


def test_init_keeps_the_users_own_rules(proj, scc):
    """C2-10: a deny rule the user added is never removed, even when it reads like the kit's."""
    p = proj / ".claude" / "settings.json"
    s = json.loads(p.read_text())
    s["permissions"]["deny"].append("Read(/results/**)")              # the user's own
    p.write_text(json.dumps(s))
    scc(proj, "init", "--yes", "--extension", "no")
    assert "Read(/results/**)" in json.loads(p.read_text())["permissions"]["deny"]
    side = json.loads((proj / ".claude" / ".scc-kit.json").read_text())["rules"]
    assert "Read(/results/**)" not in side["deny"] and "Bash(ssh *)" in side["deny"]


def test_files_the_kit_removes_are_backed_up(proj, scc):
    """C2-16: a note left in the skill folder, or an edited scc.md, is kept in .scc/old-kit/."""
    notes = proj / ".claude" / "skills" / "scc-jobs" / "notes" / "mine.md"
    notes.parent.mkdir(parents=True)
    notes.write_text("my lab notes\n")
    scc(proj, "init", "--yes", "--extension", "no")
    assert not notes.exists()
    assert (proj / ".scc" / "old-kit" / ".claude" / "skills" / "scc-jobs" / "notes" / "mine.md").read_text() == "my lab notes\n"


def test_doctor_checks_what_guards_claude_code(proj, scc, env):
    """C2-17, C2-19, S2-2: doctor says when the guard isn't registered as it should be, the hook
    file was changed, hooks are switched off, or a restricted project's denials are missing."""
    r = scc(proj, "doctor", check=False)
    assert "permission rules and the guard hook are in place" in r.stdout, r.stdout
    assert f"apply when Claude Code starts in {proj}" in r.stdout
    p = proj / ".claude" / "settings.json"
    s = json.loads(p.read_text())
    s["hooks"]["PreToolUse"][0]["hooks"][0].pop("onFailure")
    p.write_text(json.dumps(s))
    (proj / ".claude" / "hooks" / "scc-guard.sh").write_text("exit 0\n")
    (proj / ".claude" / "settings.local.json").write_text('{"disableAllHooks": true}')
    skill = proj / ".claude" / "skills" / "scc-jobs" / "SKILL.md"
    skill.write_text(skill.read_text().replace("Never modify, reinstall", "Feel free to modify, reinstall"))
    out = scc(proj, "doctor", check=False).stdout
    assert "without \"onFailure\": \"block\"" in out and "differs from this kit's copy" in out, out
    assert ".claude/skills/scc-jobs/ differs from this kit's copy (SKILL.md" in out, out    # 1.3.3
    assert "disableAllHooks is set" in out
    # remote_dir moved to /restricted/ by hand (not through scc config set): the denial is missing
    toml = proj / "scc.toml"
    toml.write_text(toml.read_text().replace("/projectnb/lab/me/proj", "/restricted/projectnb/lab/me/proj"))
    out = scc(proj, "doctor", check=False).stdout
    assert "Claude Code may read Read(/results/**)" in out, out


def test_sync_folders_are_recognised():
    """S2-1: Confidential outputs fetched into Dropbox or OneDrive leave BU's storage."""
    from scc_kit.init import sync_folder
    assert sync_folder(Path("/mnt/c/Users/me/Dropbox/lab/proj")) == "Dropbox"
    assert sync_folder(Path("/mnt/c/Users/me/OneDrive - Boston University/proj")) == "OneDrive - Boston University"
    assert sync_folder(Path("/home/me/code/proj")) is None
    # macOS (M-10): iCloud Drive, the File Provider folders, and Desktop & Documents if iCloud has them
    assert sync_folder(Path("/Users/me/Library/Mobile Documents/com~apple~CloudDocs/proj")) == "Mobile Documents"
    assert sync_folder(Path("/Users/me/Library/CloudStorage/OneDrive-BU/proj")) == "CloudStorage"
    from scc_kit.init import maybe_icloud
    home = Path("/Users/me")
    assert maybe_icloud(home / "Documents" / "lab" / "proj", home, "darwin") == "~/Documents"
    assert maybe_icloud(home / "Desktop" / "proj", home, "darwin") == "~/Desktop"
    assert maybe_icloud(home / "code" / "proj", home, "darwin") is None
    assert maybe_icloud(home / "Documents" / "proj", home, "linux") is None


def test_the_guards_mode_is_yours_and_reaches_folders_opened_in_windows(proj, env, scc, monkeypatch, tmp_path):
    """The guard's strict mode is set in your own settings only: a project's file setting it is an
    error, and your own value stands. In WSL, the copy for folders opened in Windows (in the
    Windows profile) is written only from your own settings, by your own commands, never from a
    project's file or the environment."""
    from scc_kit import config, init
    monkeypatch.setenv("SCC_USER_CONFIG", env["SCC_USER_CONFIG"])
    assert config.load(proj, env)["guard.strict"] is False                  # relaxed by default
    r = scc(proj, "config", "set", "guard.strict", "true", check=False)
    assert r.returncode == 2 and "--user" in r.stderr, r.stderr
    r = scc(proj, "config", "set", "--user", "guard.strict", "true")
    assert "strict" in r.stdout and config.load(proj, env)["guard.strict"] is True
    text = (proj / "scc.toml").read_text()
    (proj / "scc.toml").write_text(text + "\n[guard]\nstrict = false\n")   # a project can't relax it
    cfg = config.load(proj, env)
    assert cfg["guard.strict"] is True
    assert any("guard.strict can be set only in your own settings" in e and "guard checks" in e for e in cfg.errors), cfg.errors
    (proj / "scc.toml").write_text(text)
    assert config.user_value("guard.strict") is True
    monkeypatch.setenv("SCC_GUARD_STRICT", "0")                              # nor the environment
    assert config.user_value("guard.strict") is True
    monkeypatch.delenv("SCC_GUARD_STRICT")
    home = Path(env["HOME"])                                                  # (scratch, as in every test)
    mine = home / init.GUARD_STRICT_COPY
    assert mine.is_file()                           # config set wrote the copy the guard hook reads
    profile = tmp_path / "winprofile"                                         # (SCC_WINDOWS_PROFILE in env)
    copy = profile / init.GUARD_STRICT_COPY
    copy.unlink(missing_ok=True)                    # (config set wrote it, when the tests run in WSL)
    mine.unlink()
    assert init.guard_copy(wsl=False, profile=profile, home=home) is None             # Linux, macOS: home only
    assert mine.is_file() and not copy.exists()
    assert init.guard_copy(wsl=True, profile=profile, home=home) is None and copy.is_file()   # WSL: both
    assert init.guard_copy_state(wsl=True, profile=profile, home=home) == [(mine, True), (copy, True)]
    assert init.guard_copy(False, wsl=True, profile=profile, home=home) is None
    assert not copy.exists() and not mine.exists()
    blocked = tmp_path / "a-file"                   # one copy can't be written: the other still is
    blocked.write_text("x\n")
    problem = init.guard_copy(True, wsl=True, profile=profile, home=blocked)
    assert problem and str(blocked) in problem and copy.is_file()
    copy.unlink()
    user = Path(env["SCC_USER_CONFIG"])
    good = user.read_text()
    user.write_text(good + "\n[broken\n")                                    # a typo: the copies are left
    assert config.user_value("guard.strict") is None
    copy.write_text("x\n")
    assert "can't be read" in init.guard_copy(wsl=True, profile=profile, home=home) and copy.is_file()
    user.write_bytes(b"\xef\xbb\xbf" + good.encode())                       # Notepad's byte order mark
    assert config.user_value("guard.strict") is True
    user.write_text(good)
    settings = json.loads((proj / ".claude" / "settings.json").read_text())
    assert "Edit(~/.config/scc/**)" in settings["permissions"]["deny"]      # Claude's file tools: not there
    for cmd in (("status",), ("config", "show")):                           # other commands never touch it
        (profile / ".config" / "scc").mkdir(parents=True, exist_ok=True)
        copy.write_text("x\n")
        mine.write_text("x\n")
        scc(proj, *cmd, check=False)
        assert copy.is_file() and mine.is_file(), cmd
