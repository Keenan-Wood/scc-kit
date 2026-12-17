"""The `scc` command: prepare, submit and track BU SCC batch jobs (run it in WSL on Windows, or on Linux)."""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__, config, tools
from ._common import in_wsl

PKG = Path(__file__).resolve().parent
ENGINE = PKG / "data" / "engine"
REMOTE_NEEDED = {"submit", "session", "queue", "fetch", "cancel", "cluster"}

USAGE = """\
scc COMMAND [...]          (scc COMMAND --help for details)

set up      init             set up or upgrade this project (asks a few questions)
            config           show settings and where each comes from; config set/edit/path
            doctor           check this machine's and this project's setup
            extension        install or update the VS Code extension
make jobs   new              create a job: a guided wizard, a Python spec (jobs/NAME.py),
                             flags, a template or an example
            preview JOB      check a job script and show what submitting would do (local)
run jobs    submit JOB       check, confirm, copy the project to the SCC and qsub
            session          log in once (password + Duo); later commands reuse it
            queue            check the queue now; record and fetch finished jobs
            fetch            copy results/ and logs/ back
            cancel ID        qdel a job of this project
follow      status           the local job record (no SCC contact)
            dashboard        write .scc/dashboard.html (--open to show it)
            watch            the polling loop (--start: in the background)
            pool             worker-pool progress and checks (status, check)
            cluster          refresh your SCC limits and GPU totals (used by the checks;
                             also at most daily when a session opens)
"""


# ---------------------------------------------------------------- helpers
def err(msg: str, code: int = 1) -> int:
    print(f"✗ {msg}", file=sys.stderr)
    return code


def stage_dir() -> Path:
    """The kit's job-side files, as uploaded to REMOTE_DIR/.scc-kit/<version>/ at submit."""
    base = Path(os.environ.get("XDG_CACHE_HOME") or "~/.cache").expanduser()
    d = base / "scc-kit" / __version__ / "kit"
    d.mkdir(parents=True, exist_ok=True)
    for src, name in ((PKG / "pool.py", "scc_pool.py"), (PKG / "run.py", "scc_run.py"),
                      (ENGINE / "scc-env", "scc-env")):
        dst = d / name
        data = src.read_bytes()
        if not dst.is_file() or dst.read_bytes() != data:
            config.write_text(dst, data.decode("utf-8"))
        dst.chmod(0o755)
    return d


def stamp_of(root: Path) -> str | None:
    try:
        p = root / ".claude" / "skills" / "scc-jobs" / "SKILL.md"
        if not p.is_file():
            p = root / ".claude" / "scc.md"                   # set up by 1.0.x
        head = "\n".join(p.read_text(encoding="utf-8").splitlines()[:15])
    except OSError:
        return None
    m = re.search(r"scc-kit:? \"?(\d[\w.]*)", head)
    return m.group(1) if m else None


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


class Project:
    """The project, its configuration, and the environment the engine runs with."""

    def __init__(self, root: Path, cfg: config.Config) -> None:
        self.root, self.cfg = root, cfg
        self.env = {**os.environ, **cfg.engine_env(), "SCC_ROOT": str(root), "SCC_ENGINE": str(ENGINE),
                    "SCC_PY": sys.executable, "SCC_KIT_VERSION": __version__, "PYTHONUNBUFFERED": "1"}

    def engine(self, script: str, *args: str) -> int:
        if os.name == "nt":
            return err("this runs the bash engine: use scc inside WSL")
        if script == "scc-submit":          # the files submit uploads to REMOTE_DIR/.scc-kit/
            self.env["SCC_KIT_STAGE"] = str(stage_dir())
        if args[:1] not in (("--keepalive",), ("--cluster",)):     # every other mode runs rsync
            try:                            # for this run only: a watcher it starts finds its own
                self.env["SCC_KIT_RSYNC"] = tools.find_rsync(self.cfg["tools.rsync"]).path
            except tools.ToolError as e:
                return err(f"{e}. Stopped before contacting the SCC", 2)
        return subprocess.call(["bash", str(ENGINE / script), *args], env=self.env, cwd=self.root)

    def export(self) -> None:
        """Make this process run as the engine would (for in-process scc_kit.jobs)."""
        os.environ.update({k: v for k, v in self.env.items() if k != "SCC_KIT_STAGE"})


def open_project(need_remote: bool = False, need_project: bool = False, quiet: bool = False) -> Project:
    root = config.find_root()
    if root is None:
        raise SystemExit(err("no SCC project here (no scc.toml or [tool.scc] in pyproject.toml, in this "
                             "folder or above). Set one up with: scc init", 2))
    cfg = config.load(root)
    if config.is_legacy(root) and not (cfg.project_path and cfg.project_path.is_file()):
        raise SystemExit(err(f"{root} uses the old kit layout (tools/scc.conf). Migrate it with: scc init", 2))
    if cfg.errors:
        print("✗ settings problems (fix them with `scc config set`, or `scc config edit`):", file=sys.stderr)
        for e in cfg.errors:
            print(f"  {e}", file=sys.stderr)
        raise SystemExit(2)
    over = config.project_overrides(cfg)
    if over and (need_remote or need_project):
        print(f"! this project's settings ({cfg.project_path.name if cfg.project_path else 'project'}) set "
              + ", ".join(f"{k} = {config.toml_value(cfg[k])}" for k in over)
              + ": these are normally yours (scc config --user). Check them if you didn't set them "
              "yourself, e.g. in a cloned repository", file=sys.stderr)
    if need_project and not cfg["project"]:
        raise SystemExit(err("the SCC project isn't set: scc config set --user project YOUR_LAB", 2))
    if need_remote and not cfg["remote_dir"]:
        raise SystemExit(err("remote_dir isn't set: scc config set remote_dir /projectnb/LAB/YOU/PROJECT", 2))
    if need_remote:
        from .init import host_problem, resolve_host
        host, why = resolve_host(cfg["host"])
        if why:                                    # e.g. host = "scc1.bu.edu": use its Host block
            print(f"note: {why}; to set it for good: scc config set --user host {host}", file=sys.stderr)
            cfg.values["host"] = host
        problem = host_problem(host)
        if problem:
            raise SystemExit(err(problem, 2))
    if (need_remote or need_project) and config.is_restricted(cfg["remote_dir"]):
        from .init import ICLOUD_CHECK, maybe_icloud, sync_folder
        synced = sync_folder(root)
        if synced:                                       # review S2-1
            print(f"! this /restricted/ project is in {synced}, a cloud-synced folder: fetched results and "
                  "logs carry the input's classification and would be copied to that service (README, Data "
                  "on the SCC)", file=sys.stderr)
        elif icloud := maybe_icloud(root):               # macOS (review M-10)
            print(f"! this /restricted/ project is in {icloud}, which iCloud copies to its servers "
                  f"if its Desktop & Documents option is on: {ICLOUD_CHECK}", file=sys.stderr)
    if need_remote or need_project:
        from .init import restricted_problem
        problem = restricted_problem(cfg)
        if problem:
            raise SystemExit(err(problem, 2))
    stamp = stamp_of(root)
    if not quiet and stamp and _ver(stamp) < _ver(__version__):
        print(f"note: this project's kit files are from scc-kit {stamp}; run `scc init` to update them",
              file=sys.stderr)
    return Project(root, cfg)


# ---------------------------------------------------------------- commands
def cmd_engine(a: argparse.Namespace) -> int:
    proj = open_project(need_remote=a.cmd in REMOTE_NEEDED, need_project=a.cmd in ("submit", "preview", "cluster"))
    if a.cmd == "preview":
        return proj.engine("scc-preview", _job_script(proj, a.job))
    if a.cmd == "submit":
        script = _job_script(proj, a.job)
        if a.precheck:
            return proj.engine("scc-submit", "--precheck", script)
        return proj.engine("scc-submit", *(["--yes"] if a.yes else []), script)
    if a.cmd == "cancel":
        return proj.engine("scc-submit", "--cancel", a.id, *(["--yes"] if a.yes else []))
    return proj.engine("scc-submit", f"--{a.cmd}")


def _job_script(proj: Project, job: str) -> str:
    """The job script path relative to the root; a spec (.py) is turned into its script first."""
    p = Path(job.replace("\\", "/"))
    full = (proj.root / p) if not p.is_absolute() else p
    if p.suffix == ".py":
        from . import jobgen
        try:
            jobs = jobgen.load_spec(full, proj.root)
            if len(jobs) != 1:
                raise jobgen.SpecError(f"{job} makes {len(jobs)} jobs; submit each jobs/NAME.sh")
            w = jobgen.write_job(jobs[0], proj.cfg, proj.root)
        except jobgen.SpecError as e:
            raise SystemExit(err(str(e))) from None
        print(jobgen.describe(w, proj.root, jobs[0]))
        full = w.script
    try:
        return full.resolve().relative_to(proj.root).as_posix()
    except ValueError:
        raise SystemExit(err(f"{job}: the job script must be inside the project ({proj.root})")) from None


def cmd_jobs(a: argparse.Namespace, extra: list[str]) -> int:
    proj = open_project(quiet=a.cmd in ("status", "_jobs"))
    proj.export()
    from . import jobs
    argv = {"status": ["status"], "dashboard": ["dashboard"] + (["--open"] if getattr(a, "open", False) else []),
            "watch": ["start" if getattr(a, "start", False) else "watch"], "_jobs": extra}[a.cmd]
    return jobs.main(argv)


def cmd_pool(a: argparse.Namespace, extra: list[str]) -> int:
    proj = open_project(quiet=True)
    proj.export()
    from . import pool
    os.chdir(proj.root)
    return pool.main(extra)


def cmd_task(a: argparse.Namespace, extra: list[str]) -> int:
    proj = open_project(quiet=True)
    flags = [f for f in ("--pause", "--nolog") if getattr(a, f[2:])]
    rest = extra[1:] if extra[:1] == ["--"] else extra
    if not rest:
        return err("usage: scc task [--pause] [--nolog] NAME -- SUBCOMMAND [ARGS]", 2)
    if rest[0] in ("submit", "session", "queue", "fetch", "cancel", "keepalive", "cluster"):
        proj.env["SCC_KIT_STAGE"] = str(stage_dir())
    return subprocess.call(["bash", str(ENGINE / "scc-task"), *flags, a.name, "--",
                            sys.executable, "-m", "scc_kit", *rest], env=proj.env, cwd=proj.root)


def cmd_keepalive(a: argparse.Namespace) -> int:
    return open_project(quiet=True).engine("scc-submit", "--keepalive")


def windows_path(p) -> str | None:
    """In WSL: the Windows form of a Linux path (wslpath -w), else None."""
    if p is None or not in_wsl() or not shutil.which("wslpath"):
        return None
    try:
        r = subprocess.run(["wslpath", "-w", str(p)], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return (r.stdout.strip() or None) if r.returncode == 0 else None


def cmd_config(a: argparse.Namespace) -> int:
    root = config.find_root()
    cfg = config.load(root)
    action = a.action or "show"
    if action == "path":
        proj = str(cfg.project_path) if cfg.project_path else None
        if a.json:
            # the Windows paths too, so VS Code on Windows needn't guess the WSL distro (X2-13)
            print(json.dumps({"user": str(cfg.user_path), "project": proj, "root": str(root) if root else None,
                              "project_table": cfg.project_prefix or None,
                              "user_win": windows_path(cfg.user_path), "project_win": windows_path(proj)}))
        else:
            print(f"your defaults:  {cfg.user_path}{'' if cfg.user_path.is_file() else '  (not created yet)'}")
            print(f"this project:   {proj or '(no project here)'}"
                  + (f"  [{cfg.project_prefix}]" if cfg.project_prefix else ""))
        return 0
    if action == "show":
        if a.json:
            print(json.dumps({"values": cfg.values, "origins": cfg.origins, "errors": cfg.errors,
                              "version": __version__}))
            return 0
        width = max(len(k) for k in config.KEYS)
        print(f"SCC kit {__version__} settings (scc config set KEY VALUE [--user]; scc config edit [--user])")
        for key in config.KEYS:
            v = cfg.values[key]
            shown = config.toml_value(v)
            origin = cfg.origins[key]
            print(f"  {key:<{width}}  {shown:<28} {origin}")
        if cfg.errors:
            print("\nproblems:")
            for e in cfg.errors:
                print(f"  ✗ {e}")
            return 2
        return 0
    if action == "set":
        if not a.user and root is None:
            return err("no project here: use --user for your defaults, or run scc init first", 2)
        if a.key in config.USER_ONLY and not a.user and root is not None:
            return err(f"{a.key} is one of your own settings, never a project's: scc config set --user {a.key} VALUE", 2)
        if a.user or root is None:
            path, prefix = cfg.user_path, ""
        else:
            path, prefix = config.project_file(root, creating=True)
        if a.key == "host":
            from .init import host_problem, resolve_host
            a.value, why = resolve_host(a.value)
            if why:
                print(f" {why}")
            problem = host_problem(a.value)
            if problem:                    # every command that reaches the SCC would refuse it
                return err(f"{problem.split(':')[0]}: add that Host block to ~/.ssh/config first "
                           f"(README, Install step 2); host not changed", 2)
        try:
            value = config.set_value(path, prefix, a.key, a.value)
        except config.ConfigError as e:
            return err(str(e), 2)
        print(f" {a.key} = {config.toml_value(value)}  ({path})")
        if a.key == "guard.strict":
            from .init import windows_guard_copy
            problem = windows_guard_copy(bool(value))   # (in WSL: for folders opened in Windows)
            print(" Claude Code's guard: " + ("strict: it asks you whenever it can't tell whether a command "
                                              "reaches the SCC" if value else "relaxed: it asks only when a "
                                              "command names one that reaches the SCC") + ", from its next command")
            if problem:                                 # (set; only folders opened in Windows miss it)
                print(f"! for folders opened in Windows the guard couldn't be told ({problem}); folders opened "
                      "through WSL follow it", file=sys.stderr)
        if a.key in ("remote_dir", "fetch_dirs") and root is not None and (root / ".claude" / "settings.json").is_file():
            # in a restricted space, Claude Code may not read the fetched folders: on or off now,
            # not only at the next `scc init` (review S2-2)
            from . import init
            if not init.apply_settings(root, config.load(root)):
                return err("Claude Code's settings (.claude/settings.json) couldn't be updated: run scc init", 1)
            init.report.clear()
        return 0
    if action == "edit":
        if not a.user and root is None:
            return err("no project here: use --user for your defaults, or run scc init first", 2)
        if a.user or cfg.project_path is None:
            path, prefix = cfg.user_path, ""
        else:
            path, prefix = cfg.project_path, cfg.project_prefix
        if not path.is_file():
            from . import init
            init.create_config(path, prefix, "user" if a.user else "project", {})
        # (code --wait: back only when the file is closed, so what follows sees the edit)
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or ("code --wait" if shutil.which("code") else "nano")
        rc = subprocess.call([*shlex.split(editor), str(path)])
        if a.user or cfg.project_path is None:      # your own settings: guard.strict as you left it
            from .init import windows_guard_copy
            problem = windows_guard_copy()
            if problem:
                print(f"! the guard's strict setting couldn't be copied for folders opened in Windows: {problem}",
                      file=sys.stderr)
        return rc
    return err(f"unknown config action {action}", 2)


def cmd_init(a: argparse.Namespace) -> int:
    from . import init
    try:
        return init.run(Path(a.dir).resolve(), a)
    except config.ConfigError as e:
        return err(str(e), 2)


def cmd_new(a: argparse.Namespace) -> int:
    from . import newjob
    return newjob.run(a)


def cmd_doctor(a: argparse.Namespace) -> int:
    from . import doctor
    return doctor.run()


def cmd_extension(a: argparse.Namespace) -> int:
    from . import vsix
    return vsix.run(a)


# ---------------------------------------------------------------- parser
def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="scc", usage=USAGE, add_help=False)
    ap.add_argument("-h", "--help", action="store_true")
    ap.add_argument("--version", action="version", version=f"scc-kit {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("init", help="set up or upgrade this project")
    p.add_argument("dir", nargs="?", default=".")
    p.add_argument("--yes", "-y", action="store_true", help="take the defaults; don't ask")
    p.add_argument("--remote-dir")
    p.add_argument("--job-name")
    p.add_argument("--project", help="your lab's SCC project (written to your defaults)")
    p.add_argument("--host", help="SSH Host alias for the SCC if not scc (a server name is turned into its alias)")
    p.add_argument("--force", action="store_true", help="migrate even while an old-style watcher runs")
    p.add_argument("--extension", choices=("ask", "yes", "no"), default="ask")

    p = sub.add_parser("config", help="show or change settings")
    p.add_argument("action", nargs="?", choices=("show", "path", "set", "edit"))
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p.add_argument("--user", action="store_true", help="your defaults instead of this project's settings")
    p.add_argument("--json", action="store_true")

    from .newjob import add_arguments
    add_arguments(sub.add_parser("new", help="create a job"))

    p = sub.add_parser("preview", help="check a job script locally (a spec jobs/NAME.py is run and regenerates its script first)")
    p.add_argument("job")
    p = sub.add_parser("submit", help="check, confirm, upload and qsub")
    p.add_argument("job")
    p.add_argument("--yes", action="store_true", help="don't ask (confirmed already)")
    p.add_argument("--precheck", action="store_true", help="only the check; save its key points for VS Code")
    for name in ("session", "queue", "fetch"):
        sub.add_parser(name)
    sub.add_parser("cluster", help="refresh your SCC limits and GPU totals (contacts the SCC)")
    p = sub.add_parser("cancel")
    p.add_argument("id")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("keepalive")
    sub.add_parser("status")
    p = sub.add_parser("dashboard")
    p.add_argument("--open", action="store_true")
    p = sub.add_parser("watch")
    p.add_argument("--start", action="store_true", help="start the loop in the background, if not running")
    sub.add_parser("pool", add_help=False)
    p = sub.add_parser("task", add_help=False)
    p.add_argument("--pause", action="store_true")
    p.add_argument("--nolog", action="store_true")
    p.add_argument("name")
    sub.add_parser("_jobs", add_help=False)
    sub.add_parser("doctor")
    p = sub.add_parser("extension", help="the VS Code extension")
    p.add_argument("action", nargs="?", default="install", choices=("install", "check", "build"))
    p.add_argument("--out", help="folder for the .vsix (build)")
    return ap


def config_flags_first(argv: list[str]) -> list[str]:
    """Before 3.12, argparse can't fit flags between the optional positionals
    (`config set --user KEY VALUE`): put them first."""
    if not argv or argv[0] != "config":
        return list(argv)
    flags = ("--user", "--json")
    return ["config", *[x for x in argv[1:] if x in flags], *[x for x in argv[1:] if x not in flags]]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    ap = make_parser()
    argv = config_flags_first(argv)
    passthrough = {"pool", "_jobs", "task"}
    if argv and argv[0] in passthrough:
        if argv[0] == "task":
            split = argv.index("--") if "--" in argv else len(argv)
            a = ap.parse_args(argv[:split])
            extra = argv[split:]
        else:
            a, extra = argparse.Namespace(cmd=argv[0]), argv[1:]
    else:
        a = ap.parse_args(argv)
        extra = []
    if a.cmd is None:
        print(USAGE)
        return 0
    try:
        if a.cmd in ("preview", "submit", "session", "queue", "fetch", "cancel", "cluster"):
            return cmd_engine(a)
        if a.cmd in ("status", "dashboard", "watch", "_jobs"):
            return cmd_jobs(a, extra)
        handler = {"pool": lambda: cmd_pool(a, extra), "task": lambda: cmd_task(a, extra),
                   "keepalive": lambda: cmd_keepalive(a), "config": lambda: cmd_config(a),
                   "init": lambda: cmd_init(a), "new": lambda: cmd_new(a), "doctor": lambda: cmd_doctor(a),
                   "extension": lambda: cmd_extension(a)}[a.cmd]
        return handler() or 0
    except KeyboardInterrupt:
        print()
        return 130
