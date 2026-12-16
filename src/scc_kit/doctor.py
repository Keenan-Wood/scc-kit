"""`scc doctor`: check this machine's and this project's setup (local, read-only)."""
from __future__ import annotations

import shutil
import sys

from . import INSTALL_SOURCE, __version__, config


def run() -> int:
    bad = 0

    def ok(msg: str) -> None:
        print(f"  ✓ {msg}")

    def fail(msg: str, fix: str = "") -> None:
        nonlocal bad
        bad += 1
        print(f"  ✗ {msg}" + (f"\n      {fix}" if fix else ""))

    def warn(msg: str, fix: str = "") -> None:
        print(f"  ! {msg}" + (f"\n      {fix}" if fix else ""))

    print(f"scc-kit {__version__} (Python {sys.version.split()[0]}, {sys.executable})")
    print("this machine")
    import os

    from .vsix import in_wsl
    if os.name == "nt":
        fail("running on Windows: the kit runs inside WSL", "open a WSL terminal and run scc there")
    elif in_wsl():
        ok("inside WSL")
    for tool, pkg in (("ssh", "openssh-client"), ("rsync", "rsync"), ("bash", "bash"), ("flock", "util-linux")):
        if shutil.which(tool):
            ok(f"{tool} found")
        else:
            fail(f"{tool} not found", f"sudo apt install {pkg}")
    if not shutil.which("uv"):
        warn("uv not found on PATH (needed to install a newer release of the kit)",
             f"curl -LsSf https://astral.sh/uv/install.sh | sh   (installed from {INSTALL_SOURCE})")

    root = config.find_root()
    cfg = config.load(root)
    print("settings")
    if cfg.user_path.is_file():
        ok(f"your defaults: {cfg.user_path}")
    else:
        fail(f"no defaults file yet ({cfg.user_path})", "run scc init in a project (it asks for your lab's project)")
    if not cfg["project"]:
        fail("project (your lab's SCC project) isn't set", "scc config set --user project YOUR_LAB")
    for e in cfg.errors:
        fail(e, "scc config set KEY VALUE, or scc config edit [--user]")

    from .init import resolve_host, ssh_effective, ssh_hosts
    print("ssh")
    hosts = ssh_hosts()
    h = hosts.get(cfg["host"])
    if h is not None:
        h = ssh_effective(cfg["host"])          # what ssh will use: Host *, Match, Include, Key=value
    alias, _ = resolve_host(cfg["host"])
    if h is None and alias != cfg["host"]:
        fail(f"host {cfg['host']!r} is a server name, not an SSH Host alias (ssh would skip your "
             f"'Host {alias}' block: its User, ControlMaster and keepalives)",
             f"scc config set --user host {alias}")
    elif h is None:
        fail(f"no 'Host {cfg['host']}' block in ~/.ssh/config", "see the README, Install, step 2")
    else:
        ok(f"Host {cfg['host']} -> {h.get('user', '?')}@{h.get('hostname', '?')}")
        # ssh -G lists every option, unset ones with their defaults (no, none, 0)
        unset = lambda k: str(h.get(k, "")).lower() in ("", "no", "false", "none", "0")   # noqa: E731
        missing = [k for k in ("controlmaster", "controlpath", "controlpersist") if unset(k)]
        if missing:
            fail(f"Host {cfg['host']} lacks {', '.join(missing)}: every command would ask for Duo again",
                 "add ControlMaster auto, ControlPath ~/.ssh/cm-%r@%h-%p, ControlPersist 10h")
        keep = [k for k in ("serveraliveinterval", "connecttimeout") if unset(k)]
        if keep:
            warn(f"Host {cfg['host']} lacks {', '.join(keep)} (a dropped connection can hang ~15 min)",
                 "add ServerAliveInterval 60, ServerAliveCountMax 3, ConnectTimeout 20")

    print(f"SCC rules the kit applies (BU Research Computing, checked {config.SCC_RULES_CHECKED})")
    for rule, url in config.SCC_RULES:
        print(f"  · {rule}" + (f"\n      {url}" if url else ""))

    from . import cluster
    print("SCC limits (cluster snapshot)")
    snap = cluster.load()
    if snap is None:
        warn("no cluster snapshot yet", "scc cluster (or open a session): your quota rules and GPU totals")
    else:
        age = f"snapshot {cluster.when(snap)}" + (", over a day old: scc cluster refreshes it" if cluster.stale(snap) else "")
        lim = cluster.my_limits(snap)
        if lim["shared_gpus"] is None:
            warn(f"no shared-GPU quota rule found ({age})")
        elif lim["shared_gpus"] != cfg["limits.shared_gpus"]:
            warn(f"the SCC allows {lim['shared_gpus']} GPUs at once in the shared queues, limits.shared_gpus says "
                 f"{cfg['limits.shared_gpus']} ({age})", f"scc config set --user limits.shared_gpus {lim['shared_gpus']}")
        else:
            ok(f"{lim['shared_gpus']} GPUs at once in the shared queues, as limits.shared_gpus ({age})")
        cores = lim["gpu_queue_cores"]
        if cores is not None and lim["shared_gpus"]:
            per = cores // lim["shared_gpus"]
            if per < cfg["limits.max_cores_per_gpu"]:
                warn(f"the shared GPU queues allow {cores} cores at once ({per} per GPU at {lim['shared_gpus']} GPUs); "
                     f"limits.max_cores_per_gpu is {cfg['limits.max_cores_per_gpu']}",
                     f"scc config set --user limits.max_cores_per_gpu {per}")
            else:
                ok(f"{cores} cores at once in the shared GPU queues: {per} per GPU covers limits.max_cores_per_gpu")
        for e in snap.get("errors", []):
            warn(f"snapshot: {e}")
        shell = str(snap.get("shell") or "")
        if shell:                                        # the kit's remote commands work in any of them (E2-5)
            ok(f"your SCC login shell is {shell.rsplit('/', 1)[-1]}"
               + ("" if shell.endswith("/bash") else ": the kit sends its remote work through bash, so that's fine"))

    print("this project")
    if root is None:
        warn("no SCC project in this folder or above", "scc init")
    else:
        ok(f"root {root}")
        if config.is_legacy(root):
            fail("old kit layout (tools/scc.conf)", "scc init migrates it")
        if not cfg.project_path or not cfg.project_path.is_file():
            fail("no project settings", "scc init")
        elif not cfg["remote_dir"]:
            fail("remote_dir isn't set", "scc config set remote_dir /projectnb/LAB/YOU/PROJECT")
        else:
            ok(f"remote_dir {cfg['remote_dir']}")
            from .init import restricted_problem
            problem = restricted_problem(cfg)
            if problem:
                fail(problem, "see the README, Data on the SCC")
        over = config.project_overrides(cfg)
        if over:
            warn(f"this project's settings set {', '.join(over)}, normally yours alone "
                 f"(an SSH host, project or limits from a repository)",
                 f"check them in {cfg.project_path}; remove the ones you didn't set")
        from .cli import _ver, stamp_of
        stamp = stamp_of(root)
        if str(cfg["remote_dir"]).startswith("/restricted/"):
            from .init import sync_folder
            synced = sync_folder(root)
            if synced:                                   # review S2-1
                warn(f"this project is in {synced}, a cloud-synced folder: results and logs fetched from "
                     "/restricted/ carry the input's classification (Confidential) and would be copied to "
                     "that cloud service", "move the project out of the synced folder, or keep fetch_dirs to logs")
        if stamp is None:
            fail("the scc-jobs skill (.claude/skills/scc-jobs/) is missing", "scc init")
        elif _ver(stamp) < _ver(__version__):
            warn(f"project files from scc-kit {stamp}", "scc init updates them")
        else:
            ok("project files current")

    if root is not None:
        from .init import claude_problems
        print("Claude Code")
        probs = claude_problems(root, cfg)
        for level, what, fix in probs:
            (fail if level == "fail" else warn)(what, fix)
        if not probs:
            ok("permission rules and the guard hook are in place")
        print(f"  · they apply when Claude Code starts in {root} (not in jobs/ or a parent folder)")

    print("VS Code")
    from .vsix import status
    state, ver = status()
    if state == "ok":
        ok(f"extension SCC Jobs {ver}")
    elif state == "no-code":
        warn("VS Code's `code` command not found here; can't check the extension")
    elif state == "outdated":
        warn(f"extension {ver} is older than the kit ({__version__})", "scc extension install")
    else:
        warn("extension SCC Jobs not installed", "scc extension install")
    print("all good" if not bad else f"{bad} problem(s)")
    return 1 if bad else 0
