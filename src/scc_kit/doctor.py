"""`scc doctor`: check this machine's and this project's setup (local, read-only)."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import INSTALL_SOURCE, __version__, config, integrity, tools

# How to install the tools each check needs, by package manager (review L-2)
PACKAGES: dict[str, tuple[str, dict[str, str]]] = {
    "apt": ("sudo apt install", {"ssh": "openssh-client", "rsync": "rsync", "bash": "bash", "flock": "util-linux"}),
    "dnf": ("sudo dnf install", {"ssh": "openssh-clients", "rsync": "rsync", "bash": "bash", "flock": "util-linux"}),
    "pacman": ("sudo pacman -S", {"ssh": "openssh", "rsync": "rsync", "bash": "bash", "flock": "util-linux"}),
    "zypper": ("sudo zypper install", {"ssh": "openssh", "rsync": "rsync", "bash": "bash", "flock": "util-linux"}),
    "brew": ("brew install", {"ssh": "openssh", "rsync": "rsync", "bash": "bash", "flock": "flock"}),
}
# /etc/os-release ID or ID_LIKE -> package manager
MANAGERS = {"debian": "apt", "ubuntu": "apt", "linuxmint": "apt", "pop": "apt", "fedora": "dnf", "rhel": "dnf",
            "centos": "dnf", "rocky": "dnf", "almalinux": "dnf", "arch": "pacman", "manjaro": "pacman",
            "endeavouros": "pacman", "opensuse": "zypper", "suse": "zypper", "sles": "zypper",
            "opensuse-leap": "zypper", "opensuse-tumbleweed": "zypper"}


@dataclass
class Platform:
    kind: str                  # "wsl", "linux", "macos" or "windows"
    label: str                 # e.g. "WSL: Ubuntu 24.04", "Linux: Fedora Linux 43"
    manager: str | None        # a key of PACKAGES, or None when unknown


def os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    """The KEY=value lines of an os-release file (quotes removed); {} if it can't be read."""
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            out[key] = value.strip().strip("\"'")
    return out


def platform_info(release: Path = Path("/etc/os-release"), wsl: bool | None = None,
                  system: str | None = None) -> Platform:
    """Where the kit runs: WSL, a Linux distribution (from os-release), macOS or Windows.
    SYSTEM is a sys.platform value (this machine's by default)."""
    system = system or ("win32" if os.name == "nt" else sys.platform)
    if system.startswith("win"):
        return Platform("windows", "Windows", None)
    if system == "darwin":
        return Platform("macos", f"macOS {platform.mac_ver()[0] or '?'} {platform.machine()}", "brew")
    rel = os_release(release)
    name = rel.get("PRETTY_NAME") or rel.get("NAME") or "unknown distribution"
    ids = [rel.get("ID", ""), *rel.get("ID_LIKE", "").split()]
    manager = next((MANAGERS[i] for i in ids if i in MANAGERS), None)
    if wsl is None:
        from ._common import in_wsl
        wsl = in_wsl()
    return Platform("wsl" if wsl else "linux", f"{'WSL' if wsl else 'Linux'}: {name}", manager)


def install_hint(plat: Platform, tool: str) -> str:
    """The command that installs `tool` here, or a plain sentence when the system is unknown."""
    if plat.manager in PACKAGES:
        prefix, names = PACKAGES[plat.manager]
        return f"{prefix} {names.get(tool, tool)}"
    return f"install {tool} with your system's package manager"


def needed_tools(plat: Platform) -> list[str]:
    """The local tools found on PATH (rsync is checked on its own: version 3, maybe off PATH).
    flock only in WSL: the keepalive that holds WSL open for Windows-opened folders needs it;
    scc-task uses it where it exists and a mkdir lock elsewhere (macOS)."""
    return ["ssh", "bash", *(["flock"] if plat.kind == "wsl" else [])]


def bash_version() -> str:
    """The first line of `bash --version` for the bash the engine runs (from PATH)."""
    try:
        out = subprocess.run(["bash", "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.splitlines()[0] if out else ""


def run() -> int:
    bad = warned = 0

    def ok(msg: str) -> None:
        print(f"  ✓ {msg}")

    def fail(msg: str, fix: str = "") -> None:
        nonlocal bad
        bad += 1
        print(f"  ✗ {msg}" + (f"\n      {fix}" if fix else ""))

    def warn(msg: str, fix: str = "") -> None:
        nonlocal warned
        warned += 1
        print(f"  ! {msg}" + (f"\n      {fix}" if fix else ""))

    print(f"scc-kit {__version__} (Python {sys.version.split()[0]}, {sys.executable})")
    root = config.find_root()
    cfg = config.load(root)
    print("this machine")
    plat = platform_info()
    if plat.kind == "windows":
        fail("running on Windows: the kit runs inside WSL", "open a WSL terminal and run scc there")
    elif plat.kind == "macos":
        ok(f"platform: {plat.label} (macOS support is a preview: report problems on GitHub)")
    else:
        ok(f"platform: {plat.label}")
    changed = integrity.changed()
    if changed:
        fail(integrity.describe(changed), integrity.REINSTALL)
    elif changed is not None:
        ok("the installed kit's files match its release")
    for tool in needed_tools(plat):
        if shutil.which(tool):
            ok(f"{tool} found" + (f": {bash_version()}" if tool == "bash" and plat.kind != "windows" else ""))
        else:
            fail(f"{tool} not found", install_hint(plat, tool))
    if plat.kind != "windows":
        try:                                             # the rsync the engine will run (M-5)
            found = tools.find_rsync(cfg["tools.rsync"])
            ok(f"rsync: {found.version} ({found.path})")
        except tools.ToolError as no_rsync:
            fail(str(no_rsync), "" if plat.kind == "macos" else install_hint(plat, "rsync"))
    if not shutil.which("uv"):
        warn("uv not found on PATH (needed to install a newer release of the kit)",
             f"curl -LsSf https://astral.sh/uv/install.sh | sh   (installed from {INSTALL_SOURCE})")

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
        if config.is_restricted(cfg["remote_dir"]):
            from .init import ICLOUD_CHECK, maybe_icloud, sync_folder
            synced = sync_folder(root)
            if synced:                                   # review S2-1
                warn(f"this project is in {synced}, a cloud-synced folder: results and logs fetched from "
                     "/restricted/ carry the input's classification (Confidential) and would be copied to "
                     "that cloud service", "move the project out of the synced folder, or keep fetch_dirs to logs")
            elif icloud := maybe_icloud(root):           # macOS (review M-10)
                warn(f"this project is in {icloud}, which iCloud copies to its servers if its "
                     "Desktop & Documents option is on: results fetched from /restricted/ would go with it",
                     ICLOUD_CHECK)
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
        from .config import user_value
        from .init import guard_copy_state
        mine = user_value("guard.strict")               # (yours alone: no project file or variable)
        strict = bool(mine)
        if strict:
            print("  · the guard is strict: it asks you whenever it can't tell whether a command reaches the "
                  "SCC (relaxed: scc config set --user guard.strict false)")
        else:
            print("  · the guard is relaxed: it asks you only when a command names one that reaches the SCC "
                  "(strict, every ask: scc config set --user guard.strict true)")
        for where, copy in guard_copy_state():           # what the guard hook reads (and, in WSL,
            if mine is not None and copy != strict:      # folders opened in Windows)
                warn(f"the guard reads {where} as {'strict' if copy else 'relaxed'}, not as your settings say "
                     "(edited by hand?)", f"scc config set --user guard.strict {'true' if strict else 'false'}")

    print("VS Code")
    from .vsix import OLD_KEYBINDINGS_FIX, by_hand, describe_old_keybindings, old_task_keybindings, status
    state, ver = status()
    if state == "ok":
        ok(f"extension SCC Jobs {ver}")
    elif state == "no-code":
        warn("VS Code's `code` command not found here; can't check the extension (scc extension install needs it)",
             "in VS Code: Command Palette > Shell Command: Install 'code' command in PATH" if plat.kind == "macos" else "")
    elif state == "outdated":                        # 0.4.0, the old kit's, has none of its commands
        fail(f"extension SCC Jobs {ver} is older than the kit ({__version__}): it may lack the kit's commands",
             f"scc extension install. {by_hand()}")
    elif state == "newer":                           # e.g. another WSL distribution's kit: no downgrade
        warn(f"extension SCC Jobs {ver} is newer than the kit ({__version__})",
             "update the kit to match it (README, Upgrading)")
    else:                                            # the command line alone is a fine way to work
        warn("extension SCC Jobs not installed (needed only to use the kit from VS Code)", "scc extension install")
    stale = old_task_keybindings()
    if stale:
        warn(describe_old_keybindings(stale), OLD_KEYBINDINGS_FIX)
    if bad:
        print(f"{bad} problem(s)" + (f", {warned} warning(s) (marked !)" if warned else ""))
    else:
        print(f"no problems, {warned} warning(s) (marked !)" if warned else "all good")
    return 1 if bad else 0
