"""`scc init`: set up, upgrade or migrate a project (safe to run again at any time).

Writes only what the project needs: its settings (scc.toml or [tool.scc] in pyproject.toml),
.sccignore, .claude/scc.md and a one-sentence pointer to it in CLAUDE.md, Claude Code
permissions, and .gitignore entries. A project set up by the old scc-install is migrated:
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
POINTER = ("SCC batch jobs: before writing, checking or discussing cluster jobs, read `.claude/scc.md` for "
           "this project's SCC kit (capabilities, guidelines and rules); never run commands that contact "
           "the SCC or change the job record (ssh, rsync, qsub, qdel, `scc submit` and the others "
           "scc.md lists): suggest them to the user instead.")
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
    hostname = ssh_hosts().get(alias, {}).get("hostname", alias).lower()
    if hostname in (RESTRICTED_LOGIN, RESTRICTED_LOGIN.split(".")[0]):
        return None
    return (f"remote_dir {cfg['remote_dir']} is under /restricted/, which BU makes reachable only through "
            f"{RESTRICTED_LOGIN}, but host '{alias}' connects to {hostname}. Use a Host block with "
            f"HostName {RESTRICTED_LOGIN} (scc config set host ALIAS), or a /projectnb/ folder for "
            "Public and Internal data")


def _ssh_config_lines(path: Path, depth: int = 0) -> list[str]:
    """Lines of an ssh config file, with its Include files spliced in (relative to ~/.ssh)."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[str] = []
    for line in lines:
        parts = line.strip().split(None, 1)
        if depth < 4 and len(parts) == 2 and parts[0].lower() == "include":
            for pat in parts[1].split():
                pat = os.path.expanduser(pat)
                base = Path(pat) if os.path.isabs(pat) else Path("~/.ssh").expanduser() / pat
                for inc in sorted(base.parent.glob(base.name)):
                    out += _ssh_config_lines(inc, depth + 1)
        else:
            out.append(line)
    return out


def ssh_hosts() -> dict[str, dict]:
    """Host blocks of ~/.ssh/config (and its Includes): {alias: {hostname, user, ...}}."""
    hosts: dict[str, dict] = {}
    cur: list[str] = []
    for line in _ssh_config_lines(Path("~/.ssh/config").expanduser()):
        parts = line.strip().split(None, 1)
        if len(parts) < 2 or parts[0].startswith("#"):
            continue
        k, v = parts[0].lower(), parts[1].strip()
        if k == "host":
            cur = v.split()
            for h in cur:
                hosts.setdefault(h, {})
        elif k == "match":
            cur = []
        else:
            for h in cur:
                hosts[h].setdefault(k, v)
    return hosts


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
def write_claude_md(root: Path, cfg: config.Config, quiet: bool = False) -> str:
    v = cfg.values
    text = (DATA / "scc.md").read_text(encoding="utf-8")
    subs = {"VERSION": __version__, "PROJECT": v["project"] or "(not set: scc config set --user project LAB)",
            "MAX_HRT": v["limits.max_hrt"], "MAX_TC": str(v["limits.max_tc"]), "MAX_CORES": str(v["limits.max_cores"]),
            "MAX_GPUS": str(v["limits.max_gpus"]), "SHARED": str(v["limits.shared_gpus"]),
            "CPG": str(v["limits.max_cores_per_gpu"]),
            "BUYIN": "jobs must request `-l buyin`" if v["require_buyin"] else "`-l buyin` optional",
            "BUYIN_RULE": ", and `-l buyin`" if v["require_buyin"] else ""}
    for k, s in subs.items():
        text = text.replace(f"@@{k}@@", s)
    p = root / ".claude" / "scc.md"
    old = p.read_text(encoding="utf-8") if p.is_file() else None
    if old == text:
        status = "unchanged"
    else:
        config.write_text(p, text)
        status = "added" if old is None else "updated"
    if not quiet:
        note(".claude/scc.md", status)
    return status


def write_guard(root: Path, quiet: bool = False) -> str:
    """.claude/hooks/scc-guard.sh: the PreToolUse hook that blocks SCC-contacting commands
    (registered by write_settings); replaced on every `scc init`, like scc.md."""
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
        note("CLAUDE.md", "added (one line: points to .claude/scc.md)")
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
        note("CLAUDE.md", f"SCC section replaced by a pointer to .claude/scc.md (old: {backup})")
        return
    if ".claude/scc.md" in text:
        note("CLAUDE.md", "unchanged")
        return
    config.write_text(p, text.rstrip("\n") + "\n\n" + block)
    note("CLAUDE.md", "pointer to .claude/scc.md appended")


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


def write_settings(root: Path) -> None:
    rel = ".claude/settings.json"
    p = root / rel
    src = json.loads((DATA / "claude-settings.json").read_text(encoding="utf-8"))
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
    for key in ("allow", "deny", "ask"):
        cur = perms.get(key)
        if isinstance(cur, list):
            # old kit rules, and rules that are now asked or denied (scc new/preview were allowed)
            keep = [r for r in cur if not (isinstance(r, str) and (OLD_RULE.search(r)
                                                                    or (key == "allow" and r in moved)))]
            removed += len(cur) - len(keep)
            perms[key] = keep
    for key, rules in src["permissions"].items():
        cur = perms.setdefault(key, [])
        for r in rules:
            if r not in cur:
                cur.append(r)
                added += 1
    # the guard hook: one PreToolUse entry running .claude/hooks/scc-guard.sh
    hooks = tgt.setdefault("hooks", {})
    pre = hooks.setdefault("PreToolUse", [])
    if not any(GUARD in json.dumps(e) for e in pre if isinstance(e, dict)):
        pre.extend(src["hooks"]["PreToolUse"])
        added += 1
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
            hosts = ssh_hosts().get(host, {})
            user = hosts.get("user") or getpass.getuser()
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
    write_claude_md(root, cfg)
    write_guard(root)
    write_claude_pointer(root)
    write_settings(root)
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
