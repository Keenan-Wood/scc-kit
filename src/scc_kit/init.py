"""`scc init`: set up, upgrade or migrate a project (safe to run again at any time).

Writes only what the project needs: its settings (scc.toml or [tool.scc] in pyproject.toml),
.sccignore, the scc-jobs skill (.claude/skills/scc-jobs/) and a one-sentence pointer to it in
CLAUDE.md, the guard hook and Claude Code permissions, and .gitignore entries. A project set up by the old scc-install is migrated:
tools/scc.conf becomes settings, the old kit files move to .scc/old-kit/, the kit's tasks
leave .vscode/tasks.json.
"""
from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, config

DATA = Path(__file__).resolve().parent / "data" / "templates"
OLD_FILES = ["scc-submit", "scc-task", "scc-preview", "scc-lib.sh", "scc_jobs.py", "scc_pool.py", "scc-env",
             "scc-dashboard.html", "scc.conf"]
OLD_TASKS = {"SCC: submit this job script", "SCC: submit (confirmed)", "SCC: open session (password + Duo)",
             "SCC: my queue", "SCC: cancel job", "SCC: fetch results", "SCC: job status", "SCC: dashboard",
             "SCC: watch jobs", "SCC: start watcher", "SCC: check this job script"}
OLD_INPUTS = {"sccSubmitTarget", "sccCancelJob"}
OLD_RULE = re.compile(r"(?<!uv/)tools/scc[-_]|^Bash\(wsl \*\)$")     # (not uv's tools/scc-kit)
LEGACY_KEYS = {
    "SCC_HOST": "host", "PROJECT": "project", "REMOTE_DIR": "remote_dir", "REQUIRE_BUYIN": "require_buyin",
    "MAX_HRT": "limits.max_hrt", "MAX_TC": "limits.max_tc", "MAX_CORES": "limits.max_cores",
    "MAX_GPUS": "limits.max_gpus", "SHARED_GPUS": "limits.shared_gpus",
    "MAX_CORES_PER_GPU": "limits.max_cores_per_gpu", "PY_ENV": "python_env", "ENV_PRUNE_DAYS": "env_prune_days",
    "UPLOAD_WARN_MB": "upload_warn_mb", "QUEUE_POLL_SEC": "polling.queue_sec",
    "LONG_POLL_MIN": "polling.long_min", "RESUME_EXIT": "resume_exit", "FETCH_DIRS": "fetch_dirs",
}
POINTER = ("SCC batch jobs: use the scc-jobs skill (`.claude/skills/scc-jobs/`) to write, check or "
           "discuss cluster jobs; never run commands that contact the SCC or change the job record (ssh, "
           "rsync, qsub, qdel, `scc submit` and the others the skill lists): suggest them to the user instead.")
GUARD = ".claude/hooks/scc-guard.sh"
SECTION = "## SCC batch jobs"
HEARTBEAT_MAX = 120

report: list[tuple[str, str]] = []


def note(path: str, status: str) -> None:
    report.append((path, status))
    print(f"  {status:<40} {path}")


def ask(prompt: str, default: str | None, yes: bool) -> str:
    if yes or not sys.stdin.isatty():
        if default is None:
            raise SystemExit(f"✗ {prompt}: no default; pass it as an option (see scc init --help)")
        return default
    while True:
        v = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip() or (default or "")
        if v:
            return v


def confirm(prompt: str, yes: bool, default: bool = True) -> bool:
    if yes:
        return default
    if not sys.stdin.isatty():
        return False
    a = input(f"{prompt} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    return default if not a else a in ("y", "yes")


def sge_name(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]", "_", s) or "job"
    return "j" + s if not s[0].isalpha() else s


# ---------------------------------------------------------------- reading old and machine settings
def legacy_conf(root: Path) -> dict:
    """Settings of an old tools/scc.conf as {key: value}."""
    p = root / "tools" / "scc.conf"
    if not p.is_file():
        return {}
    out = {}
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*([A-Z_]+)=(\"[^\"]*\"|'[^']*'|\S*)", line)
        if not m or m.group(1) not in LEGACY_KEYS:
            continue
        key = LEGACY_KEYS[m.group(1)]
        raw = m.group(2).strip("\"'")
        try:
            out[key] = config.coerce(key, raw)
        except ValueError:
            continue
    return out


def restricted_problem(cfg) -> str | None:
    """remote_dir in a restricted space (/restricted/, /rproject...) is reachable only through
    scc4.bu.edu (BU's rule for Confidential data); a host alias that leads elsewhere can't use it."""
    from .config import RESTRICTED_LOGIN
    if not config.is_restricted(cfg["remote_dir"]):
        return None
    alias = cfg["host"]
    hostname = ssh_effective(alias).get("hostname", alias).lower()
    if hostname in (RESTRICTED_LOGIN, RESTRICTED_LOGIN.split(".")[0]):
        return None
    return (f"remote_dir {cfg['remote_dir']} is in a restricted space (/restricted/), which BU makes reachable "
            f"only through {RESTRICTED_LOGIN}, but host '{alias}' connects to {hostname}. Use a Host block with "
            f"HostName {RESTRICTED_LOGIN} (scc config set host ALIAS), or a /projectnb/ folder for "
            "Public and Internal data")


SSH_CONFIG = "~/.ssh/config"


def _ssh_option(line: str) -> tuple[str, str] | None:
    """'Keyword value', 'Keyword=value' or 'Keyword = "value"' -> (keyword lower-cased, value)."""
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    m = re.match(r"^([A-Za-z][A-Za-z0-9]*)\s*(?:=\s*|\s+)(.*)$", s)
    if not m:
        return None
    v = m.group(2).strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    return m.group(1).lower(), v


def _ssh_config_lines(path: Path, depth: int = 0) -> list[str]:
    """Lines of an ssh config file, with its Include files spliced in (relative to ~/.ssh)."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[str] = []
    for line in lines:
        opt = _ssh_option(line)
        if depth < 4 and opt and opt[0] == "include":
            for pat in opt[1].split():
                pat = os.path.expanduser(pat)
                base = Path(pat) if os.path.isabs(pat) else Path("~/.ssh").expanduser() / pat
                for inc in sorted(base.parent.glob(base.name)):
                    out += _ssh_config_lines(inc, depth + 1)
        else:
            out.append(line)
    return out


def _ssh_blocks() -> list[tuple[list[str], dict]]:
    """[(Host patterns, options)] in file order; Match blocks are skipped (ssh -G handles them)."""
    blocks: list[tuple[list[str], dict]] = [([], {})]          # options before any Host: all hosts
    blocks[0][0].append("*")
    for line in _ssh_config_lines(Path(SSH_CONFIG).expanduser()):
        opt = _ssh_option(line)
        if not opt:
            continue
        k, v = opt
        if k == "host":
            blocks.append((v.split(), {}))
        elif k == "match":
            blocks.append(([], {}))
        else:
            blocks[-1][1].setdefault(k, v)                     # first value wins, as in ssh
    return blocks


def ssh_hosts() -> dict[str, dict]:
    """Named Host blocks of ~/.ssh/config (and its Includes): {alias: {hostname, user, ...}},
    each with what it inherits from matching blocks (e.g. Host *), first value winning."""
    blocks = _ssh_blocks()
    aliases = [h for pats, _ in blocks for h in pats if h != "*" and not any(c in h for c in "*?!")]
    return {a: _effective_from_blocks(a, blocks) for a in dict.fromkeys(aliases)}


def _effective_from_blocks(alias: str, blocks) -> dict:
    import fnmatch
    out: dict = {}
    for pats, opts in blocks:
        neg = [p[1:] for p in pats if p.startswith("!")]
        pos = [p for p in pats if not p.startswith("!")]
        if any(fnmatch.fnmatchcase(alias, p) for p in neg) or not any(fnmatch.fnmatchcase(alias, p) for p in pos):
            continue
        for k, v in opts.items():
            out.setdefault(k, v)
    return out


def ssh_effective(alias: str) -> dict:
    """The options ssh would use for ALIAS: `ssh -G` (it evaluates Host, Match and Include and
    connects to nothing), else the blocks above. SCC_SSH_G=0 turns ssh -G off (the tests do:
    ssh reads the real user's config whatever $HOME says)."""
    cfg = Path(SSH_CONFIG).expanduser()
    if os.environ.get("SCC_SSH_G", "1") != "0" and shutil.which("ssh"):
        import subprocess
        cmd = ["ssh", "-G", *(["-F", str(cfg)] if cfg.is_file() else []), alias]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            r = None
        if r is not None and r.returncode == 0 and r.stdout.strip():
            out: dict = {}
            for line in r.stdout.splitlines():
                k, _, v = line.partition(" ")
                if k:
                    out.setdefault(k.lower(), v.strip())
            return out
    return _effective_from_blocks(alias, _ssh_blocks())


def resolve_host(value: str) -> tuple[str, str | None]:
    """The SSH Host alias to use for VALUE, and a note when it isn't VALUE itself.
    VALUE may be an alias (kept) or a server name such as scc1.bu.edu: then the alias of the
    Host block whose HostName it is, because ssh applies a block (User, ControlMaster, ...)
    only when connecting by its alias."""
    hosts = ssh_hosts()
    if value in hosts:
        return value, None
    named = [a for a, o in hosts.items()
             if not any(c in a for c in "*?!") and o.get("hostname", "").lower() == value.lower()]
    if named:
        return named[0], (f"'{value}' is a server name; using its SSH Host alias '{named[0]}' "
                          f"(ssh applies the Host block only by alias)")
    return value, None


def host_problem(alias: str) -> str | None:
    """Why ALIAS can't be used to reach the SCC, or None."""
    if alias in ssh_hosts():
        return None
    return (f"no 'Host {alias}' block in ~/.ssh/config: add the block from the README (Install, step 2), "
            f"or point the kit at yours with: scc config set --user host ALIAS")


def default_host() -> str:
    """The Host alias for the SCC: 'scc' (the README's block) if it exists, else the first block
    whose HostName is a general SCC login node, else 'scc'."""
    hosts = ssh_hosts()
    if "scc" in hosts:
        return "scc"
    for alias, opts in hosts.items():
        if re.fullmatch(r"scc[0-9]*\.bu\.edu", opts.get("hostname", "").lower()) and not any(c in alias for c in "*?!"):
            return alias
    return "scc"


def legacy_job_name(root: Path) -> str | None:
    t = root / "jobs" / "TEMPLATE.sh"
    try:
        m = re.search(r"^#\$\s+-N\s+(\S+)", t.read_text(encoding="utf-8"), re.M)
    except OSError:
        return None
    return m.group(1) if m else None


# ---------------------------------------------------------------- writing settings
def create_config(path: Path, prefix: str, home: str, values: dict) -> None:
    """A new settings file (or [tool.scc] block appended to pyproject.toml) with comments."""
    titles = {"user": "SCC kit: your defaults for every project (scc config edit --user). Any setting can "
                      "also go in a project's scc.toml / [tool.scc] to override it there.",
              "project": "SCC kit: this project's settings (scc config shows the effective values and "
                         "where each comes from; scc config set KEY VALUE changes one)."}
    block = config.render(home, values, prefix, titles[home])
    if prefix:
        if config.table_present(path, prefix):          # even an empty [tool.scc]: never a second one
            merge_values(path, prefix, values, overwrite=True)
            return
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        new = text.rstrip("\n") + ("\n\n" if text.strip() else "") + block
    else:
        new = block
    try:
        config.tomllib.loads(new)
    except ValueError as e:
        raise config.ConfigError(f"couldn't add the settings to {path} ({e}); nothing was changed") from None
    config.write_text(path, new)


def merge_values(path: Path, prefix: str, values: dict, overwrite: bool = False) -> list[str]:
    """Set the given keys in an existing settings file (keeping its comments); only keys not set
    there yet, unless overwrite. Returns the keys written."""
    current, _, _ = config.read_layer(path, prefix, "x")
    done = []
    for key, v in values.items():
        if key in current and not overwrite:
            continue
        config.set_in_file(path, prefix, key, v)
        done.append(key)
    return done


# ---------------------------------------------------------------- Claude files
SKILL = ".claude/skills/scc-jobs"
SKILL_SRC = Path(__file__).resolve().parent / "data" / "skill" / "scc-jobs"


def skill_files() -> dict[str, str]:
    """The skill's files as `scc init` writes them: relative path -> text."""
    return {f.relative_to(SKILL_SRC).as_posix(): f.read_text(encoding="utf-8").replace("@@VERSION@@", __version__)
            for f in sorted(SKILL_SRC.rglob("*")) if f.is_file() and "__pycache__" not in f.parts}


def write_skill(root: Path, quiet: bool = False) -> str:
    """.claude/skills/scc-jobs/: the kit's Claude Code skill (how to write, check and size jobs).
    Kit-owned: replaced on every `scc init` (stamped with the version), files it no longer
    ships are removed. It replaces the old .claude/scc.md, which is removed."""
    dest = root / SKILL
    want = skill_files()
    existed = (dest / "SKILL.md").is_file()
    changed = 0
    for rel, text in want.items():
        p = dest / rel
        if not p.is_file() or p.read_text(encoding="utf-8") != text:
            config.write_text(p, text)
            changed += 1
    if dest.is_dir():
        for p in sorted(dest.rglob("*"), reverse=True):
            rel = p.relative_to(dest).as_posix()
            if p.is_file() and rel not in want:
                backup_file(root, p)               # kept in .scc/old-kit/ (review C2-16)
                p.unlink()
                changed += 1
            elif p.is_dir() and not any(p.iterdir()):
                p.rmdir()
    status = "unchanged" if not changed else "updated" if existed else "added"
    old = root / ".claude" / "scc.md"
    if old.is_file():
        backup_file(root, old)
        old.unlink()
        if not quiet:
            note(".claude/scc.md", "removed (replaced by the scc-jobs skill)")
    if not quiet:
        note(SKILL + "/", status)
    return status


GUARD_STRICT_COPY = ".config/scc/guard-strict"    # in your home folder (in WSL, your Windows profile too)


def windows_profile() -> Path | None:
    """From WSL: your Windows profile folder (%USERPROFILE%) as a WSL path, or None.
    SCC_WINDOWS_PROFILE replaces it (tests: never the real one; empty: none)."""
    if "SCC_WINDOWS_PROFILE" in os.environ:
        return Path(os.environ["SCC_WINDOWS_PROFILE"]) if os.environ["SCC_WINDOWS_PROFILE"] else None
    from .vsix import windows_env
    win = windows_env("USERPROFILE")
    if not win:
        return None
    try:
        unix = subprocess.run(["wslpath", "-u", win], capture_output=True, text=True, check=True,
                              timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(unix) if unix and Path(unix).is_dir() else None


def guard_copy_places(wsl: bool | None = None, profile: Path | None = None,
                      home: Path | None = None) -> tuple[list[Path], bool]:
    """Where the guard hook reads guard.strict (it reads no TOML): your home folder, and in WSL your
    Windows profile too (a folder opened in Windows runs its hook in Git Bash, home there). The bool:
    a Windows profile was expected and not found."""
    from ._common import in_wsl
    places = [(home or Path(os.environ.get("HOME") or Path.home())) / GUARD_STRICT_COPY]
    if in_wsl() if wsl is None else wsl:
        profile = profile or windows_profile()
        if profile is None:
            return places, True
        places.append(profile / GUARD_STRICT_COPY)
    return places, False


def guard_copy(strict: bool | None = None, wsl: bool | None = None, profile: Path | None = None,
               home: Path | None = None) -> str | None:
    """Your guard.strict, for the guard hook: ~/.config/scc/guard-strict, present when strict (see
    guard_copy_places). Written only by your own commands, which Claude Code may not run (scc config
    set/edit --user, scc init), from your own settings file (strict=None) or the value just set:
    never from a project's file or the environment. Returns a problem, or None."""
    if strict is None:
        v = config.user_value("guard.strict")
        if v is None:                               # a typo in the file: leave the copies as they are
            return f"{config.user_config_path()} can't be read (scc config show says why); left as it was"
        strict = bool(v)
    places, missing = guard_copy_places(wsl, profile, home)
    problem = "Windows' profile folder couldn't be found through cmd.exe" if missing and strict else None
    for p in places:                                # (each copy, whatever happened to another)
        try:
            if strict and not p.is_file():
                config.write_text(p, "guard.strict = true in your scc settings: this copy is what the guard hook "
                                     "reads. scc config set --user guard.strict false removes it.\n")
            elif not strict and p.exists():
                p.unlink()
        except OSError as e:
            problem = problem or f"{p}: {e}"
    return problem


def guard_copy_state(wsl: bool | None = None, profile: Path | None = None,
                     home: Path | None = None) -> list[tuple[Path, bool]]:
    """Each copy of guard.strict the guard hook reads, and whether it says strict."""
    return [(p, p.is_file()) for p in guard_copy_places(wsl, profile, home)[0]]


def write_guard(root: Path, quiet: bool = False) -> str:
    """.claude/hooks/scc-guard.sh: the PreToolUse hook that blocks SCC-contacting commands
    (registered by write_settings); replaced on every `scc init`, like the skill."""
    text = (DATA / "scc-guard.sh").read_text(encoding="utf-8").replace("@@VERSION@@", __version__)
    p = root / GUARD
    old = p.read_text(encoding="utf-8") if p.is_file() else None
    if old == text:
        status = "unchanged"
    else:
        config.write_text(p, text)
        status = "added" if old is None else "updated"
    with contextlib.suppress(OSError):
        p.chmod(p.stat().st_mode | 0o111)
    if not quiet:
        note(GUARD, status)
    return status


def write_claude_pointer(root: Path) -> None:
    p = root / "CLAUDE.md"
    block = f"{SECTION}\n\n{POINTER}\n"
    if not p.is_file():
        config.write_text(p, block)
        note("CLAUDE.md", "added (one line: points to the scc-jobs skill)")
        return
    text = p.read_text(encoding="utf-8")
    m = re.search(rf"^{re.escape(SECTION)}[ \t]*$", text, re.M)
    if m:
        nxt = re.search(r"^## ", text[m.end():], re.M)
        end = m.end() + nxt.start() if nxt else len(text)
        if text[m.start():end].strip() == block.strip():
            note("CLAUDE.md", "unchanged")
            return
        backup = backup_file(root, p)
        after = text[end:]
        new = text[:m.start()] + block + ("\n" + after if after else "")
        config.write_text(p, new)
        note("CLAUDE.md", f"SCC section replaced by a pointer to the scc-jobs skill (old: {backup})")
        return
    if ".claude/skills/scc-jobs" in text:
        note("CLAUDE.md", "unchanged")
        return
    config.write_text(p, text.rstrip("\n") + "\n\n" + block)
    note("CLAUDE.md", "pointer to the scc-jobs skill appended")


def strip_jsonc(text: str) -> str:
    """VS Code's JSON as plain JSON: // and /* */ comments removed, then trailing commas, both
    only outside strings (URLs hold //). Two passes, so a comma before a comment (`1, // last`
    then `]`) counts as trailing too."""
    def scan(text: str, drop) -> str:             # DROP(text, i) -> where to go on, or None to keep
        out, i, in_str = [], 0, False
        while i < len(text):
            c = text[i]
            if in_str:
                out.append(text[i:i + 2] if c == "\\" else c)
                i += 2 if c == "\\" else 1
                in_str = c != '"'
                continue
            nxt = drop(text, i)
            if nxt is not None:
                i = nxt
                continue
            in_str = c == '"'
            out.append(c)
            i += 1
        return "".join(out)

    def comment(t: str, i: int) -> int | None:
        if t.startswith("//", i):
            j = t.find("\n", i)
            return len(t) if j < 0 else j
        if t.startswith("/*", i):
            j = t.find("*/", i + 2)
            return len(t) if j < 0 else j + 2
        return None

    def trailing_comma(t: str, i: int) -> int | None:
        if t[i] != ",":
            return None
        j = i + 1
        while j < len(t) and t[j] in " \t\r\n":
            j += 1
        return i + 1 if j < len(t) and t[j] in "}]" else None

    return scan(scan(text, comment), trailing_comma)


def load_json(p: Path) -> tuple[dict, bool]:
    text = p.read_text(encoding="utf-8")
    try:
        return json.loads(text), False
    except ValueError:
        return json.loads(strip_jsonc(text)), True


def dump_json(obj: dict) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


# For a remote_dir under /restricted/ (Confidential data): job outputs and logs may hold it, so
# Claude Code may not read the fetched folders (review S-7, C2-11). Written from the project
# root (/results/**), as the settings file sits there. A guard rail: a script could still read them.
def restricted_deny(fetch_dirs) -> list[str]:
    return [f"Read(/{d.strip('/')}/**)" for d in fetch_dirs]


# Rules earlier versions wrote that are replaced: Write() rules never match (Edit() covers the
# Write tool), and paths are now written from the project root (/scc.toml)
RETIRED_RULES = {"Edit(scc.toml)", "Write(scc.toml)"}
# The rules the kit added to .claude/settings.json: only these are ever removed again, never a
# rule of the user's that happens to read the same (review C2-10)
SIDECAR = ".claude/.scc-kit.json"
KEYS = ("allow", "ask", "deny")


def settings_problem(obj) -> str | None:
    """Why a parsed .claude/settings.json can't be merged safely, or None (review C2-9)."""
    if not isinstance(obj, dict):
        return "it isn't a JSON object"
    perms = obj.get("permissions", {})
    if not isinstance(perms, dict):
        return '"permissions" isn\'t an object'
    for key in KEYS:
        rules = perms.get(key, [])
        if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
            return f'"permissions.{key}" isn\'t a list of rules'
    hooks = obj.get("hooks", {})
    if not isinstance(hooks, dict):
        return '"hooks" isn\'t an object'
    pre = hooks.get("PreToolUse", [])
    if not isinstance(pre, list) or not all(isinstance(e, dict) for e in pre):
        return '"hooks.PreToolUse" isn\'t a list of hook entries'
    for e in pre:
        if not isinstance(e.get("hooks", []), list):
            return 'a "hooks.PreToolUse" entry has "hooks" that isn\'t a list'
    return None


def check_settings(root: Path) -> str | None:
    """A problem with the project's .claude/settings.json that would leave it unprotected (its
    rules and hooks have no effect when it doesn't parse), or None."""
    p = root / ".claude" / "settings.json"
    if not p.is_file():
        return None
    try:
        obj, _ = load_json(p)
    except (OSError, ValueError) as e:
        return f"it can't be read ({e})"
    return settings_problem(obj)


def upgrade_guard_entry(pre: list, entry: dict) -> int:
    """Bring the kit's guard hook in PreToolUse entries up to the template's (timeout,
    onFailure, matcher); add the entry when there is none. Returns the number of changes."""
    want = entry["hooks"][0]
    found = changed = 0
    for e in pre:
        if not isinstance(e, dict) or not isinstance(e.get("hooks"), list):
            continue
        for k, h in enumerate(e["hooks"]):
            if isinstance(h, dict) and GUARD in str(h.get("command", "")):
                found += 1
                if h != want:
                    e["hooks"][k] = dict(want)
                    changed += 1
                if len(e["hooks"]) == 1 and e.get("matcher") != entry["matcher"]:
                    e["matcher"] = entry["matcher"]
                    changed += 1
    if not found:
        pre.append(json.loads(json.dumps(entry)))
        changed += 1
    return changed


SYNC_FOLDERS = ("dropbox", "onedrive", "google drive", "googledrive", "my drive", "icloud drive",
                "iclouddrive", "box sync", "pcloud",
                # macOS: iCloud Drive's own folder, and where the others keep theirs (File Provider)
                "mobile documents", "com~apple~clouddocs", "cloudstorage")


def sync_folder(path: Path) -> str | None:
    """The cloud-synced folder `path` is in (Dropbox, OneDrive, ...), or None."""
    for part in Path(path).parts:
        low = part.lower()
        if any(low == s or low.startswith(s + " ") or low.startswith(s + "-") for s in SYNC_FOLDERS):
            return part
    return None


def maybe_icloud(path: Path, home: Path | None = None, system: str | None = None) -> str | None:
    """On macOS, ~/Desktop or ~/Documents if `path` is in one: iCloud syncs both when its
    "Desktop & Documents Folders" option is on, which can't be seen from here (review M-10)."""
    if (system or sys.platform) != "darwin":
        return None
    home = Path.home().resolve() if home is None else home
    for name in ("Desktop", "Documents"):
        if Path(path) == home / name or (home / name) in Path(path).parents:
            return f"~/{name}"
    return None


ICLOUD_CHECK = ("check System Settings > Apple Account > iCloud > iCloud Drive > Desktop & Documents "
                "Folders; if it's on, move the project elsewhere, e.g. ~/code")


def claude_problems(root: Path, cfg) -> list[tuple[str, str, str]]:
    """What leaves Claude Code unguarded in this project: (fail|warn, what, fix) for `scc doctor`
    (review C2-9, C2-17, C2-19, S2-2)."""
    out: list[tuple[str, str, str]] = []
    p = root / ".claude" / "settings.json"
    if not p.is_file():
        return [("warn", "no .claude/settings.json: no permission rules or guard hook for Claude Code", "scc init")]
    problem = check_settings(root)
    if problem:
        return [("fail", f".claude/settings.json: {problem}; Claude Code ignores it, rules and hook included",
                 "fix it, then scc init")]
    s, _ = load_json(p)
    deny = s.get("permissions", {}).get("deny", [])
    if not ({"Bash(ssh *)", "Bash(ssh:*)"} & set(deny)):
        out.append(("fail", "the kit's deny rules aren't in .claude/settings.json", "scc init"))
    hooks = [h for e in s.get("hooks", {}).get("PreToolUse", []) for h in e.get("hooks", [])
             if isinstance(h, dict) and GUARD in str(h.get("command", ""))]
    if not hooks:
        out.append(("fail", "the guard hook isn't registered in .claude/settings.json", "scc init"))
    elif any(h.get("onFailure") != "block" for h in hooks):
        out.append(("warn", "the guard hook is registered without \"onFailure\": \"block\" (a hook that fails "
                    "lets the command through)", "scc init"))
    g = root / GUARD
    want = (DATA / "scc-guard.sh").read_text(encoding="utf-8").replace("@@VERSION@@", __version__)
    if not g.is_file():
        out.append(("fail", f"{GUARD} is missing", "scc init"))
    elif g.read_text(encoding="utf-8") != want:
        out.append(("warn", f"{GUARD} differs from this kit's copy (edited, or from another version)", "scc init"))
    d = root / SKILL
    if (d / "SKILL.md").is_file():
        differs = [rel for rel, text in skill_files().items()
                   if not (d / rel).is_file() or (d / rel).read_text(encoding="utf-8") != text]
        if differs:
            out.append(("warn", f"{SKILL}/ differs from this kit's copy ({', '.join(differs[:3])}{', ...' if len(differs) > 3 else ''}: "
                        "edited, or from another version)", "scc init"))
    if config.is_restricted(cfg["remote_dir"]):
        missing = [r for r in restricted_deny(cfg["fetch_dirs"]) if r not in deny]
        if missing:
            out.append(("fail", "remote_dir is in a restricted space (Confidential data), but Claude Code "
                        f"may read {', '.join(missing)}", "scc init"))
    for f in (Path.home() / ".claude" / "settings.json", root / ".claude" / "settings.local.json", p):
        try:
            on = json.loads(f.read_text(encoding="utf-8")).get("disableAllHooks") is True
        except (OSError, ValueError, AttributeError):
            on = False
        if on:
            out.append(("warn", f"disableAllHooks is set in {f}: the guard hook doesn't run", f"remove it from {f}"))
    return out


def apply_settings(root: Path, cfg) -> bool:
    """write_settings for the project's current remote_dir and fetch_dirs (init, and `scc config
    set` of either, so a move to /restricted/ takes effect at once; review S2-2)."""
    return write_settings(root, restricted=config.is_restricted(cfg["remote_dir"]),
                          fetch_dirs=list(cfg["fetch_dirs"]))


def write_settings(root: Path, restricted: bool = False, fetch_dirs=("results", "logs")) -> bool:
    """Merge the kit's permission rules and guard hook into .claude/settings.json. Rules the kit
    added before and no longer wants (e.g. the restricted read denials after remote_dir left
    /restricted/) are removed; the user's own rules never are. False if the file can't be merged."""
    rel = ".claude/settings.json"
    p = root / rel
    side = root / SIDECAR
    src = json.loads((DATA / "claude-settings.json").read_text(encoding="utf-8"))
    if restricted:
        src["permissions"]["deny"] = src["permissions"]["deny"] + restricted_deny(fetch_dirs)
    want = {k: list(src["permissions"].get(k, [])) for k in KEYS}
    if not p.is_file():
        config.write_text(p, dump_json(src))
        config.write_text(side, dump_json({"rules": want}))
        note(rel, "added")
        return True
    try:
        tgt, had_comments = load_json(p)
    except (OSError, ValueError) as e:
        note(rel, f"SKIPPED (can't parse: {e})")
        return False
    problem = settings_problem(tgt)
    if problem:
        note(rel, f"SKIPPED ({problem})")
        return False
    perms = tgt.setdefault("permissions", {})
    try:
        prev = json.loads(side.read_text(encoding="utf-8"))["rules"]
        prev = {k: [r for r in prev.get(k, []) if isinstance(r, str)] for k in KEYS}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # a project set up before 1.2.0: the template's rules that are there came from the kit;
        # read denials can't be told from the user's own, so they stay
        prev = {k: [r for r in perms.get(k, []) if r in want[k] and not r.startswith("Read(")] for k in KEYS}
    old_forms = {r[:-3] + ":*)" for k in KEYS for r in want[k] if r.endswith(" *)")}    # Bash(x:*)
    moved = set(want["ask"]) | set(want["deny"])
    removed = added = 0
    recorded: dict[str, list[str]] = {k: [] for k in KEYS}
    for key in KEYS:
        cur = perms.get(key, [])
        keep = []
        for r in cur:
            if (OLD_RULE.search(r) or r in RETIRED_RULES or r in old_forms
                    or (key == "allow" and r in moved)                 # now asked or denied
                    or (r in prev[key] and r not in want[key])):       # the kit's, no longer wanted
                removed += 1
                continue
            keep.append(r)
            if r in want[key] and r in prev[key]:
                recorded[key].append(r)
        for r in want[key]:
            if r not in keep:
                keep.append(r)
                recorded[key].append(r)
                added += 1
        perms[key] = keep
    # the guard hook: one PreToolUse entry running .claude/hooks/scc-guard.sh, kept in step
    # with the template (an older entry lacks "onFailure": "block"; review C2-6)
    hooks = tgt.setdefault("hooks", {})
    pre = hooks.setdefault("PreToolUse", [])
    added += upgrade_guard_entry(pre, src["hooks"]["PreToolUse"][0])
    side_text = dump_json({"rules": recorded})
    if not side.is_file() or side.read_text(encoding="utf-8") != side_text:
        config.write_text(side, side_text)
    if not (added or removed):
        note(rel, "unchanged")
        return True
    b = f", old: {backup_file(root, p)}" if had_comments or removed else ""
    config.write_text(p, dump_json(tgt))
    note(rel, f"merged (+{added} rule(s), {removed} old kit rule(s) removed{b})")
    return True


# ---------------------------------------------------------------- migration
def backup_file(root: Path, p: Path) -> str:
    """Copy p to .scc/old-kit/<relative path> (a numbered copy if one exists); returns that path."""
    dest = root / ".scc" / "old-kit" / p.relative_to(root)
    i = 1
    base = dest
    while dest.exists():
        if dest.is_file() and p.is_file() and dest.read_bytes() == p.read_bytes():
            return dest.relative_to(root).as_posix()
        dest = base.with_name(f"{base.name}.{i}")
        i += 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, dest)
    return dest.relative_to(root).as_posix()


def move_old_kit(root: Path) -> None:
    tools = root / "tools"
    moved = []
    if tools.is_dir():
        for p in sorted(tools.iterdir()):
            base = p.name.split(".scc-install.")[0]
            base = re.sub(r"\.bak(\.\d+)?$", "", base)
            if p.is_file() and base in OLD_FILES:
                moved.append(p)
        pyc = tools / "__pycache__"
        if pyc.is_dir():
            for p in pyc.glob("scc_*.pyc"):
                moved.append(p)
    for p in moved:
        dest = root / ".scc" / "old-kit" / p.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest = dest.with_name(dest.name + f".{int(time.time())}")
        shutil.move(str(p), str(dest))
    if moved:
        note("tools/", f"{len(moved)} old kit file(s) moved to .scc/old-kit/tools/")
        for d in (tools / "__pycache__", tools):
            try:
                d.rmdir()                       # only if now empty
            except OSError:
                pass
    status = root / "scc-status"
    if status.is_dir() and (status / "src" / "model.js").is_file():
        dest = root / ".scc" / "old-kit" / "scc-status"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(status), str(dest))
        note("scc-status/", "moved to .scc/old-kit/ (the extension now comes with the scc command)")


def clean_tasks(root: Path) -> None:
    rel = ".vscode/tasks.json"
    p = root / rel
    if not p.is_file():
        return
    try:
        data, _ = load_json(p)
    except ValueError as e:
        note(rel, f"SKIPPED (can't parse: {e}); remove the 'SCC: ...' tasks by hand")
        return
    tasks = data.get("tasks", [])
    inputs = data.get("inputs", [])
    keep_t = [t for t in tasks if t.get("label") not in OLD_TASKS]
    keep_i = [i for i in inputs if i.get("id") not in OLD_INPUTS]
    n = len(tasks) - len(keep_t) + len(inputs) - len(keep_i)
    if not n:
        return
    backup = backup_file(root, p)
    if not keep_t and not keep_i and set(data) <= {"version", "tasks", "inputs"}:
        p.unlink()
        note(rel, f"removed: it held only the old kit's tasks (old: {backup})")
        return
    data["tasks"] = keep_t
    if "inputs" in data:
        data["inputs"] = keep_i
    config.write_text(p, dump_json(data))
    note(rel, f"{n} old kit task(s)/input(s) removed, yours kept (old: {backup})")


def rewrite_pool_paths(root: Path, yes: bool) -> None:
    files = [p for pat in ("jobs/*.sh", "jobs/*.units") for p in root.glob(pat)
             if "tools/scc_pool.py" in p.read_text(encoding="utf-8", errors="replace")]
    if not files:
        return
    names = ", ".join(p.relative_to(root).as_posix() for p in files)
    print(f"\n  These use tools/scc_pool.py, which jobs now find as \"$SCC_KIT/scc_pool.py\": {names}")
    if not confirm("  Rewrite them?", yes):
        note("jobs/", "NOT rewritten: change tools/scc_pool.py to \"$SCC_KIT/scc_pool.py\" by hand")
        return
    for p in files:
        backup_file(root, p)
        text = p.read_text(encoding="utf-8")
        text = re.sub(r'"?tools/scc_pool\.py"?', '"$SCC_KIT/scc_pool.py"', text)
        config.write_text(p, text)
    note("jobs/", f"{len(files)} script(s) now use \"$SCC_KIT/scc_pool.py\" (old copies in .scc/old-kit/jobs/)")


def old_watcher_running(root: Path) -> bool:
    try:
        return time.time() - float((root / ".scc" / "watch.heartbeat").read_text()) < HEARTBEAT_MAX
    except (OSError, ValueError):
        return False


# ---------------------------------------------------------------- main
def run(root: Path, a: argparse.Namespace) -> int:
    report.clear()
    if not root.is_dir():
        return _fail(f"{root} is not a folder")
    legacy = config.is_legacy(root)
    if legacy and old_watcher_running(root) and not a.force:
        return _fail("an old-style watcher is running in this project (it calls tools/scc-submit, which "
                     "migrating moves away). Let its jobs finish, or stop it, then run scc init again "
                     "(--force to migrate anyway).")
    problem = check_settings(root)
    if problem:      # its rules and the guard would have no effect: stop before writing anything (C2-9)
        return _fail(f".claude/settings.json: {problem}. Claude Code ignores a settings file it can't "
                     "read, so the kit's rules and guard hook wouldn't apply: fix it, then run scc init "
                     "again (nothing was changed)")
    print(f"SCC kit {__version__}: {'migrating' if legacy else 'setting up'} {root}")
    old = legacy_conf(root)

    # ---- your defaults (once per machine)
    upath = config.user_config_path()
    user_now, _, _ = config.read_layer(upath, "", "user")
    user_vals = {k: v for k, v in old.items() if config.KEYS[k].home == "user"
                 and v != config.KEYS[k].default}
    if a.host:
        user_vals["host"] = a.host
    if a.project:
        user_vals["project"] = a.project
    # The SSH host isn't asked: it is the README's 'Host scc' block (or whichever block points at
    # an SCC login node). A server name given instead (--host scc1.bu.edu, an old scc.conf, an
    # earlier answer) becomes its block's alias.
    host_now = user_vals.get("host") or user_now.get("host")
    host, why = resolve_host(host_now) if host_now else (default_host(), None)
    if why:
        print(f"  {why}")
    if host_now and host != host_now:
        user_vals["host"] = host
        if not a.host:
            a.host = host                                         # overwrite the old value below
    problem = host_problem(host)
    if not upath.is_file():
        print(f"\nYour defaults ({upath}), used by all your projects:")
        user_vals["host"] = host
        print(f"  SSH host: {host}" + (f"  (! {problem})" if problem else ""))
        user_vals["project"] = user_vals.get("project") or ask("  Your lab's SCC project (-P)",
                                                              old.get("project") or None, a.yes)
        create_config(upath, "", "user", user_vals)
        note(str(upath), "created")
    else:
        explicit = {k: user_vals.pop(k) for k in ("host", "project") if getattr(a, k)}
        added = merge_values(upath, "", user_vals)               # from an old scc.conf: only if unset
        added += merge_values(upath, "", explicit, overwrite=True)
        if not user_now.get("project") and "project" not in added:
            added += merge_values(upath, "", {"project": ask("  Your lab's SCC project (-P)", None, a.yes)})
        if problem:
            print(f"  ! SSH host {host}: {problem}")
        note(str(upath), f"{len(added)} setting(s) set" if added else "kept")

    # ---- this project's settings
    ppath, prefix = config.project_file(root, creating=True)
    cfg_now = config.load(root)
    existing, _, _ = config.read_layer(ppath, prefix, "p")
    proj_vals = {k: v for k, v in old.items() if config.KEYS[k].home == "project"
                 and (v != config.KEYS[k].default or k == "remote_dir")}
    if a.remote_dir:
        proj_vals["remote_dir"] = a.remote_dir
    if a.job_name:
        proj_vals["job_name"] = sge_name(a.job_name)
    rel = ppath.relative_to(root).as_posix() + (f" [{prefix}]" if prefix else "")
    if not existing:
        if "remote_dir" not in proj_vals:
            user = ssh_effective(host).get("user") or getpass.getuser()
            lab = cfg_now["project"] or "LAB"
            print(f"\nThis project's settings ({rel}):")
            proj_vals["remote_dir"] = ask("  Folder on the SCC for this project (remote_dir)",
                                          f"/projectnb/{lab}/{user}/{root.name}", a.yes)
        if "job_name" not in proj_vals:
            proj_vals["job_name"] = sge_name(legacy_job_name(root) or (ask("  Default job name", sge_name(root.name), a.yes)))
        problem = config.check("remote_dir", proj_vals["remote_dir"])
        if problem:
            return _fail(f"remote_dir {proj_vals['remote_dir']!r}: {problem}")
        create_config(ppath, prefix, "project", proj_vals)
        note(rel, "created")
    else:
        explicit = {k: proj_vals.pop(k) for k, flag in (("remote_dir", a.remote_dir), ("job_name", a.job_name))
                    if flag}
        added = merge_values(ppath, prefix, proj_vals)           # from an old scc.conf: only if unset
        added += merge_values(ppath, prefix, explicit, overwrite=True)
        note(rel, f"{len(added)} setting(s) set" if added else "kept")

    cfg = config.load(root)
    for e in cfg.errors:
        print(f"  ✗ {e}")

    # ---- project files
    if not (root / ".sccignore").is_file():
        config.write_text(root / ".sccignore", (DATA / "sccignore").read_text(encoding="utf-8"))
        note(".sccignore", "added (list the project's large unneeded paths)")
    write_skill(root)
    write_guard(root)
    problem = guard_copy()                          # guard.strict, where the guard hook reads it
    if problem:
        print(f"! the guard's strict setting couldn't be copied for the guard hook: {problem}")
    write_claude_pointer(root)
    settings_ok = apply_settings(root, cfg)
    if (root / ".git").exists():
        gi = root / ".gitignore"
        text = gi.read_text(encoding="utf-8") if gi.is_file() else ""
        if not re.search(r"^/?\.scc/?\s*$", text, re.M):
            config.write_text(gi, text.rstrip("\n") + ("\n" if text.strip() else "") + ".scc/\n")
            note(".gitignore", ".scc/ added")

    # ---- migration of an old-style install
    if legacy:
        move_old_kit(root)
        clean_tasks(root)
        rewrite_pool_paths(root, a.yes)

    changed = [r for r in report if not r[1].startswith(("unchanged", "kept"))]
    print(f"\n{len(changed)} change(s).", "Settings: scc config" if changed else "Everything was up to date.")
    if cfg.errors:
        print("Fix the settings problems above with: scc config set KEY VALUE")
    from . import vsix
    ext_problem = vsix.offer(a.extension)
    if legacy:                                       # the user's own bindings to the old kit's tasks
        stale = vsix.old_task_keybindings()
        if stale:
            print(f"! {vsix.describe_old_keybindings(stale)}\n    {vsix.OLD_KEYBINDINGS_FIX}")
    if changed and not cfg.errors:
        print("Next: scc doctor (checks SSH and the rest), then make a job with scc new.")
    if not settings_ok:
        print("✗ .claude/settings.json wasn't updated (above): fix it, then run scc init again")
    if ext_problem:
        # last, where it isn't missed; the project itself is set up, so the exit status stays 0
        print(f"✗ {ext_problem}")
    return 1 if cfg.errors or not settings_ok else 0


def _fail(msg: str) -> int:
    print(f"✗ {msg}", file=sys.stderr)
    return 1
