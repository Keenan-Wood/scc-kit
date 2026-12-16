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
OLD_RULE = re.compile(r"tools/scc[-_]|^Bash\(wsl \*\)$")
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
    """remote_dir under /restricted/ is reachable only through scc4.bu.edu (BU's rule for
    Confidential data); a host alias that leads elsewhere can't use it."""
    from .config import RESTRICTED_LOGIN
    if not str(cfg["remote_dir"]).startswith("/restricted/"):
        return None
    alias = cfg["host"]
    hostname = ssh_effective(alias).get("hostname", alias).lower()
    if hostname in (RESTRICTED_LOGIN, RESTRICTED_LOGIN.split(".")[0]):
        return None
    return (f"remote_dir {cfg['remote_dir']} is under /restricted/, which BU makes reachable only through "
            f"{RESTRICTED_LOGIN}, but host '{alias}' connects to {hostname}. Use a Host block with "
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


def write_skill(root: Path, quiet: bool = False) -> str:
    """.claude/skills/scc-jobs/: the kit's Claude Code skill (how to write, check and size jobs).
    Kit-owned: replaced on every `scc init` (stamped with the version), files it no longer
    ships are removed. It replaces the old .claude/scc.md, which is removed."""
    dest = root / SKILL
    want = {}
    for f in sorted(SKILL_SRC.rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts:
            want[f.relative_to(SKILL_SRC).as_posix()] = f.read_text(encoding="utf-8").replace("@@VERSION@@", __version__)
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
                p.unlink()
                changed += 1
            elif p.is_dir() and not any(p.iterdir()):
                p.rmdir()
    status = "unchanged" if not changed else "updated" if existed else "added"
    old = root / ".claude" / "scc.md"
    if old.is_file():
        old.unlink()
        if not quiet:
            note(".claude/scc.md", "removed (replaced by the scc-jobs skill)")
    if not quiet:
        note(SKILL + "/", status)
    return status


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
    """Remove // and /* */ comments and trailing commas outside strings (VS Code JSON)."""
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        elif c == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue
            out.append(c)
        else:
            out.append(c)
        i += 1
    return "".join(out)


def load_json(p: Path) -> tuple[dict, bool]:
    text = p.read_text(encoding="utf-8")
    try:
        return json.loads(text), False
    except ValueError:
        return json.loads(strip_jsonc(text)), True


def dump_json(obj: dict) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


# For a remote_dir under /restricted/ (Confidential data): job outputs and logs may hold it, so
# Claude Code may not read them (review S-7). A guard rail: Bash could still print them.
RESTRICTED_DENY = ["Read(./results/**)", "Read(./logs/**)"]
# Rules earlier versions wrote that are replaced: Write() rules never match (Edit() covers the
# Write tool), and paths are now written from the project root (/scc.toml)
RETIRED_RULES = {"Edit(scc.toml)", "Write(scc.toml)"}


def upgrade_guard_entry(pre: list, entry: dict) -> int:
    """Bring the kit's guard hook in PreToolUse entries up to the template's (timeout,
    onFailure); add the entry when there is none. Returns the number of changes."""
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


def write_settings(root: Path, restricted: bool = False) -> None:
    rel = ".claude/settings.json"
    p = root / rel
    src = json.loads((DATA / "claude-settings.json").read_text(encoding="utf-8"))
    if restricted:
        src["permissions"]["deny"] = src["permissions"]["deny"] + RESTRICTED_DENY
    if not p.is_file():
        config.write_text(p, dump_json(src))
        note(rel, "added")
        return
    try:
        tgt, had_comments = load_json(p)
    except ValueError as e:
        note(rel, f"SKIPPED (can't parse: {e})")
        return
    perms = tgt.setdefault("permissions", {})
    removed = added = 0
    moved = set(src["permissions"].get("ask", [])) | set(src["permissions"].get("deny", []))
    lifted = set() if restricted else set(RESTRICTED_DENY)     # remote_dir no longer restricted
    for key in ("allow", "deny", "ask"):
        cur = perms.get(key)
        if isinstance(cur, list):
            # old kit rules, and rules that are now asked or denied (scc new/preview were allowed)
            keep = [r for r in cur if not (isinstance(r, str) and (OLD_RULE.search(r) or r in RETIRED_RULES
                                                                    or (key == "allow" and r in moved)
                                                                    or (key == "deny" and r in lifted)))]
            removed += len(cur) - len(keep)
            perms[key] = keep
    for key, rules in src["permissions"].items():
        cur = perms.setdefault(key, [])
        for r in rules:
            if r not in cur:
                cur.append(r)
                added += 1
    # the guard hook: one PreToolUse entry running .claude/hooks/scc-guard.sh, kept in step
    # with the template (an older entry lacks "onFailure": "block"; review C2-6)
    hooks = tgt.setdefault("hooks", {})
    pre = hooks.setdefault("PreToolUse", [])
    added += upgrade_guard_entry(pre, src["hooks"]["PreToolUse"][0])
    if not (added or removed):
        note(rel, "unchanged")
        return
    b = f", old: {backup_file(root, p)}" if had_comments or removed else ""
    config.write_text(p, dump_json(tgt))
    note(rel, f"merged (+{added} rule(s), {removed} old kit rule(s) removed{b})")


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
    write_claude_pointer(root)
    write_settings(root, restricted=str(cfg["remote_dir"]).startswith("/restricted/"))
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
    vsix.offer(a.extension)
    if changed and not cfg.errors:
        print("Next: scc doctor (checks SSH and the rest), then make a job with scc new.")
    return 1 if cfg.errors else 0


def _fail(msg: str) -> int:
    print(f"✗ {msg}", file=sys.stderr)
    return 1
