"""Layered configuration: built-in defaults < your defaults < the project's settings < SCC_* env.

- your defaults (once per machine): ``~/.config/scc/config.toml`` (``$XDG_CONFIG_HOME`` or
  ``$SCC_USER_CONFIG`` move it);
- the project's settings: ``scc.toml`` at the project root, or the ``[tool.scc]`` table of
  ``pyproject.toml``;
- environment: ``SCC_<KEY>`` with dots as underscores, e.g. ``SCC_REMOTE_DIR``,
  ``SCC_LIMITS_MAX_HRT`` (for one-off runs and tests).

Any key may be set in either file; ``home`` only says where it usually belongs.
"""
from __future__ import annotations

import copy
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.exceptions import TOMLKitError

from ._common import OMP_CORES, hrt_seconds  # noqa: F401  (re-exported: config.OMP_CORES)
from ._io import atomic_write


@dataclass(frozen=True)
class Key:
    type: type
    default: Any
    help: str
    home: str                     # "user" or "project": where `scc init` writes it
    env: str | None = None        # the engine's environment variable (bash scripts)
    choices: tuple = ()


KEYS: dict[str, Key] = {
    # --- usually in your defaults (the same for all your projects)
    "host": Key(str, "scc", "SSH Host alias for the SCC in ~/.ssh/config", "user", "SCC_HOST"),
    "project": Key(str, "", "your lab's SCC project, used as '#$ -P' in every job", "user", "PROJECT"),
    "require_buyin": Key(bool, False, "job scripts must request '-l buyin'", "user", "REQUIRE_BUYIN"),
    "limits.max_hrt": Key(str, "12:00:00", "longest h_rt allowed (H:MM:SS)", "user", "MAX_HRT"),
    "limits.max_tc": Key(int, 16, "most array tasks running at once (-tc)", "user", "MAX_TC"),
    "limits.max_cores": Key(int, 32, "-tc x cores per task must not exceed this", "user", "MAX_CORES"),
    "limits.max_gpus": Key(int, 4, "most GPUs at once: per job, and -tc x GPUs per task", "user", "MAX_GPUS"),
    "limits.shared_gpus": Key(int, 2, "GPUs per user at once in the shared GPU queues (SCC quota)", "user",
                              "SHARED_GPUS"),
    "limits.max_cores_per_gpu": Key(int, 8, "most cores per GPU", "user", "MAX_CORES_PER_GPU"),
    "scc_tz": Key(str, "America/New_York", "the SCC's time zone: qstat and qacct times are read in it",
                  "user", "SCC_TZ"),
    "polling.queue_sec": Key(int, 60, "poll this often (s) in a job's first 10 min of waiting to start; then every 5 min, "
                             "or this often if longer",
                             "user",
                             "QUEUE_POLL_SEC"),
    "polling.long_min": Key(int, 15, "routine poll interval in minutes (0 = only near expected ends)",
                            "user", "LONG_POLL_MIN"),
    "job.cores": Key(int, 1, "cores per task for generated jobs (scc new) unless a job says otherwise",
                     "user"),
    "job.modules": Key(list, ["python3"], "modules generated jobs load", "user"),
    "job.gpu_c": Key(str, "6.0", "lowest GPU compute capability for generated GPU jobs", "user"),
    "job.mem_per_core": Key(str, "", "memory per core for generated jobs, e.g. '4G' (empty: SCC default)",
                            "user"),
    "job.target_minutes": Key(int, 30, "how long each array task of a generated job should run (10-60)",
                              "user"),
    "tools.rsync": Key(str, "", "the rsync to run, version 3 or later (empty: found on PATH or in Homebrew's "
                       "folders); your own settings only", "user"),
    "guard.strict": Key(bool, False, "Claude Code's guard asks you whenever it can't tell whether a command "
                        "reaches the SCC (false: only when the command names one); your own settings only",
                        "user"),
    # --- usually in the project's settings
    "remote_dir": Key(str, "", "where this project is mirrored on the SCC (e.g. /projectnb/LAB/YOU/PROJECT)",
                      "project", "REMOTE_DIR"),
    "job_name": Key(str, "", "default job name (-N) for this project", "project", "JOB_NAME"),
    "fetch_dirs": Key(list, ["results", "logs"], "folders copied back from the SCC", "project",
                      "FETCH_DIRS"),
    "python_env": Key(str, "auto", "auto: build the SCC Python env from uv.lock at submit; none: never",
                      "project", "PY_ENV", ("auto", "none")),
    "env_prune_days": Key(int, 14, "remove SCC Python envs no submit or job has used for this many days (0 = never)", "project",
                          "ENV_PRUNE_DAYS"),
    "upload_warn_mb": Key(int, 500, "warn when the upload set is larger than this", "project",
                          "UPLOAD_WARN_MB"),
    "resume_exit": Key(int, 3, "exit status meaning 'saved its work, resubmit to continue' (0 = off)",
                       "project", "RESUME_EXIT"),
}
SECTIONS = ("limits", "polling", "job", "tools", "guard")

# SCC rules from BU Research Computing's documentation; the checks and the job generator apply
# them whatever the settings say. SCC_RULES lists them with their sources for `scc doctor`;
# re-check the pages when they change and update SCC_RULES_CHECKED.
SCC_MAX_HRT = "720:00:00"     # longest h_rt on shared nodes (single-core and -pe omp jobs)
GPU_MAX_HRT = "48:00:00"      # longest h_rt for GPU jobs on shared nodes
BUYIN_HRT = "12:00:00"        # most buy-in nodes run other groups' jobs only up to this
RESTRICTED_LOGIN = "scc4.bu.edu"  # the only login node for /restricted (Confidential data)
# Where remote_dir may be (its first path component): the project spaces, the restricted ones for
# Confidential data, home directories (/usrN) and /ad. pquota lists a /restricted/ project space as
# /rproject/NAME (or /rprojectnb/NAME): those names count as restricted too, with every rule of
# /restricted/ (scc4 only, Claude Code kept from the fetched results). scc-submit's
# plain_remote_dir has the same list.
REMOTE_ROOTS = ("project", "projectnb", "projectnb2", "projectnb3", "restricted", "rproject", "rprojectnb",
                "rprojectnb2", "ad", "usr", "usr1", "usr2", "usr3", "usr4")
RESTRICTED_ROOTS = ("restricted", "rproject", "rprojectnb", "rprojectnb2")


def is_restricted(remote_dir: object) -> bool:
    """remote_dir is in a space for Confidential data (/restricted/..., /rproject...)."""
    parts = str(remote_dir or "").split("/")
    return len(parts) > 2 and parts[0] == "" and parts[1] in RESTRICTED_ROOTS
_RCS = "https://www.bu.edu/tech/support/research"
SCC_RULES_CHECKED = "2026-12-15"
SCC_RULES = [
    (f"h_rt at most {SCC_MAX_HRT} for single-core and -pe omp jobs on shared nodes (any core count); "
     f"default 12:00:00", f"{_RCS}/system-usage/running-jobs/submitting-jobs/"),
    (f"h_rt at most {GPU_MAX_HRT} for GPU jobs on shared nodes", f"{_RCS}/system-usage/running-jobs/submitting-jobs/"),
    (f"almost all buy-in nodes run other groups' jobs only up to {BUYIN_HRT}",
     f"{_RCS}/system-usage/running-jobs/resources-jobs/"),
    ("-pe omp N: RCS recommends 1-4, 8, 16, 28 or 36 cores (the kit accepts 1-28, 32, 36)",
     f"{_RCS}/system-usage/running-jobs/submitting-jobs/"),
    ("GPUs: -l gpus=N required; gpu_c preferred over gpu_type (no memory suffix); never set "
     "CUDA_VISIBLE_DEVICES", f"{_RCS}/software-and-programming/gpu-computing/"),
    ("a job whose GPUs all stay idle for 2 hours is stopped; one using more processors than "
     "requested is stopped; login-node processes stop after 15 min of CPU time",
     f"{_RCS}/system-usage/running-jobs/process-reaper/"),
    ("GPUs per user at once in the shared GPU queues: from the SCC's own quota (scc cluster)", ""),
]


PROJECT_FILE = "scc.toml"
PYPROJECT = "pyproject.toml"
TOOL_TABLE = "tool.scc"


class ConfigError(Exception):
    """Configuration problems, one per line."""


# ---------------------------------------------------------------- paths
def user_config_path() -> Path:
    if os.environ.get("SCC_USER_CONFIG"):
        return Path(os.environ["SCC_USER_CONFIG"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "scc" / "config.toml"


def has_tool_table(pyproject: Path) -> bool:
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data.get("tool", {}).get("scc"), dict)


def is_legacy(root: Path) -> bool:
    """A project set up by the old scc-install (tools/scc.conf, tools/scc_jobs.py)."""
    return (root / "tools" / "scc.conf").is_file() or (root / "tools" / "scc_jobs.py").is_file()


def find_root(start: Path | None = None) -> Path | None:
    """The project root: the nearest folder (from start upwards) with scc.toml, a pyproject.toml
    with [tool.scc], or an old-style kit install. $SCC_ROOT wins."""
    if os.environ.get("SCC_ROOT"):
        return Path(os.environ["SCC_ROOT"]).resolve()
    here = (start or Path.cwd()).resolve()
    for d in (here, *here.parents):
        if (d / PROJECT_FILE).is_file() or has_tool_table(d / PYPROJECT) or is_legacy(d):
            return d
    return None


def project_file(root: Path, creating: bool = False) -> tuple[Path, str]:
    """(path, table prefix) of the project's settings. Existing settings win; when creating,
    a project with a pyproject.toml gets [tool.scc] there, others get scc.toml."""
    if (root / PROJECT_FILE).is_file():
        return root / PROJECT_FILE, ""
    if has_tool_table(root / PYPROJECT) or (creating and (root / PYPROJECT).is_file()):
        return root / PYPROJECT, TOOL_TABLE
    return root / PROJECT_FILE, ""


# ---------------------------------------------------------------- reading
HEADER = re.compile(r"^\s*\[\[?([^\[\]]+)\]\]?\s*(#.*)?$")   # [table] and [[array.of.tables]]
KEYLINE = re.compile(r"^\s*([A-Za-z0-9_\-.\"']+?)\s*=")


def _clean(k: str) -> str:
    return ".".join(p.strip().strip("\"'") for p in k.split("."))


def key_lines(text: str) -> dict[str, int]:
    """Full dotted key -> line number (1-based) for each 'key = value' line."""
    out, table = {}, ""
    for n, line in enumerate(text.splitlines(), 1):
        m = HEADER.match(line)
        if m:
            table = _clean(m.group(1))
            continue
        m = KEYLINE.match(line)
        if m:
            k = _clean(m.group(1))
            out[f"{table}.{k}" if table else k] = n
    return out


def _flatten(d: dict, prefix: str = "") -> dict[str, Any]:
    out = {}
    for k, v in d.items():
        full = f"{prefix}{k}"
        if isinstance(v, dict) and k in SECTIONS and not prefix:
            out.update(_flatten(v, full + "."))
        else:
            out[full] = v
    return out


def read_layer(path: Path, prefix: str, label: str) -> tuple[dict, dict, list[str]]:
    """(values, origins, errors) of one settings file (missing file: empty)."""
    if not path.is_file():
        return {}, {}, []
    text = path.read_text(encoding="utf-8-sig")   # (Notepad writes a byte order mark)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return {}, {}, [f"{path}: {e}"]
    for part in prefix.split(".") if prefix else ():
        data = data.get(part, {})
    if not isinstance(data, dict):
        return {}, {}, [f"{path}: [{prefix}] is not a table"]
    values = _flatten(data)
    lines = key_lines(text)
    origins = {}
    for k in values:
        n = lines.get(f"{prefix}.{k}" if prefix else k)
        origins[k] = f"{label} {path}" + (f":{n}" if n else "")
    return values, origins, []


def coerce(key: str, raw: Any) -> Any:
    """A value of the key's type from TOML or from text (env, `scc config set`)."""
    kind = KEYS[key].type
    if isinstance(raw, str) and kind is not str:
        s = raw.strip()
        if kind is bool:
            if s.lower() in ("1", "true", "yes", "on"):
                return True
            if s.lower() in ("0", "false", "no", "off"):
                return False
            raise ValueError(f"expected true or false, got {raw!r}")
        if kind is int:
            return int(s)
        if kind is list:
            return [p for p in re.split(r"[\s,]+", s) if p]
    if kind is int and isinstance(raw, bool):
        raise ValueError(f"expected a whole number, got {raw!r}")
    if not isinstance(raw, kind):
        names = {str: "a string", int: "a whole number", bool: "true or false", list: "a list"}
        raise ValueError(f"expected {names[kind]}, got {raw!r}")
    return raw


def check(key: str, v: Any) -> str | None:
    """Problem with a value, or None."""
    k = KEYS[key]
    if k.choices and v not in k.choices:
        return f"must be one of {', '.join(k.choices)}"
    if key == "limits.max_hrt" and not re.fullmatch(r"\d{1,3}:[0-5]\d:[0-5]\d", v):
        return "expected H:MM:SS, e.g. 12:00:00"
    if key == "limits.max_hrt" and hrt_seconds(v) > hrt_seconds(SCC_MAX_HRT):
        return f"the SCC's longest h_rt is {SCC_MAX_HRT} (GPU jobs: {GPU_MAX_HRT})"
    if key == "remote_dir" and v:
        # it reaches commands on the SCC: plain path characters only, no '.'/'..' segments
        if not re.fullmatch(rf"/({'|'.join(REMOTE_ROOTS)})/[A-Za-z0-9._+/-]+", v):
            return ("expected a path under " + ", ".join(f"/{r}" for r in REMOTE_ROOTS)
                    + " (/restricted/ for Confidential data), of letters, digits and . _ + - /, "
                    "e.g. /projectnb/lab/you/project")
        if any(seg in ("", ".", "..") for seg in v.rstrip("/").split("/")[1:]):
            return "must not contain '.', '..' or '//' (write the plain path)"
    if key == "job.gpu_c" and v and not re.fullmatch(r"\d+(\.\d+)?", v):
        return "expected a compute capability such as 7.0"
    if key == "job.mem_per_core" and v and not re.fullmatch(r"\d+[MG]", v):
        return "expected e.g. 4G or 500M"
    if key == "job.target_minutes" and not 10 <= v <= 60:
        return "expected 10 to 60"
    if key == "tools.rsync" and v and not v.startswith(("/", "~/")):          # a path on WSL, Linux or macOS
        return "expected the program's full path, e.g. /opt/homebrew/bin/rsync"
    if k.type is int and v < 0:
        return "must not be negative"
    if key == "host" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", v or ""):
        # it is passed to ssh: an alias, never an option such as -oProxyCommand=... (review S2-5)
        return "expected the name of a Host block in ~/.ssh/config (letters, digits and . _ -), e.g. scc"
    if key == "resume_exit" and v != 0 and not 3 <= v <= 125:
        # 1 and 2 are every error, 126 and up the shell's and signals' (137 = killed): those
        # would make failures read as "stopped, resubmit" (review D2-2)
        return "expected 0 (off) or 3 to 125"
    if k.type is list and not all(isinstance(x, str) and x for x in v):
        return "expected a list of non-empty strings"
    if key == "fetch_dirs":
        for x in v:
            if not re.fullmatch(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*", x) \
                    or any(seg in (".", "..") for seg in x.split("/")):
                return (f"{x!r}: folders are paths inside the project of letters, digits and . _ -, "
                        "without spaces, '.' or '..' (a fetch overwrites them with the SCC's copy)")
    if key == "job.modules":
        for x in v:
            if not re.fullmatch(r"[A-Za-z0-9_./+-]+", x):
                return f"{x!r}: a module name such as python3/3.12.4 (letters, digits and . _ / + -)"
    if key == "scc_tz":
        import zoneinfo
        if zoneinfo.available_timezones() and v not in zoneinfo.available_timezones():
            return "expected a time zone name such as America/New_York"   # (unchecked without a tz database)
    if key == "polling.queue_sec" and v < 30:
        return "at least 30 (seconds); the watcher never polls faster"
    return None


# Settings that belong to you, not to a repository: a project file that sets them (e.g. in a
# cloned repo) can send uploads to another SSH host, charge another project, or lift your
# limits. They still apply, with a warning every time (review S-3b).
PERSONAL = ("host", "project", "require_buyin")
# Settings a project's file must not set (an error, not a warning, and the value isn't used):
# with why. A repository can't choose what runs on your computer, or how Claude Code is guarded.
USER_ONLY = {"tools.rsync": "a project's settings can't choose a program the kit runs",
             "guard.strict": "a project's settings can't change how Claude Code's guard checks commands"}


def project_overrides(cfg: Config) -> list[str]:
    """Keys of PERSONAL or limits.* that this project's settings file sets."""
    return [k for k in KEYS if (k in PERSONAL or k.startswith("limits."))
            and cfg.origins.get(k, "").startswith("project ")]


def env_name(key: str) -> str:
    return "SCC_" + key.upper().replace(".", "_")


@dataclass
class Config:
    root: Path | None
    values: dict[str, Any] = field(default_factory=dict)
    origins: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    user_path: Path = field(default_factory=user_config_path)
    project_path: Path | None = None
    project_prefix: str = ""

    def __getitem__(self, key: str) -> Any:
        return self.values[key]

    def engine_env(self) -> dict[str, str]:
        """The values as the bash engine reads them (SCC_HOST, PROJECT, MAX_HRT, ...)."""
        out = {}
        for key, k in KEYS.items():
            if not k.env:
                continue
            v = self.values[key]
            out[k.env] = ("1" if v else "0") if k.type is bool else " ".join(v) if k.type is list else str(v)
        return out


def load(root: Path | None, env: Mapping[str, str] | None = None) -> Config:
    """All layers merged and checked; problems go to .errors (never raises for bad values)."""
    env = os.environ if env is None else env
    cfg = Config(root=root)
    cfg.values = {k: v.default for k, v in KEYS.items()}
    cfg.origins = {k: "default" for k in KEYS}
    layers = [(cfg.user_path, "", "user")]
    if root is not None:
        cfg.project_path, cfg.project_prefix = project_file(root)
        layers.append((cfg.project_path, cfg.project_prefix, "project"))
    for path, prefix, label in layers:
        values, origins, errors = read_layer(path, prefix, label)
        cfg.errors += errors
        for key, raw in values.items():
            where = origins[key]
            if key not in KEYS:
                near = [k for k in KEYS if k.split(".")[-1] == key.split(".")[-1]]
                hint = f" (did you mean {near[0]}?)" if near else ""
                cfg.errors.append(f"{where}: unknown setting '{key}'{hint}")
                continue
            if label == "project" and key in USER_ONLY:     # an error, and your own value stands
                cfg.errors.append(f"{where}: {key} can be set only in your own settings: {USER_ONLY[key]}. "
                                  f"Remove it from that file (your own: scc config set --user {key} VALUE)")
                continue
            try:
                v = coerce(key, raw)
            except ValueError as e:
                cfg.errors.append(f"{where}: {key}: {e}")
                continue
            cfg.values[key], cfg.origins[key] = v, where
    for key in KEYS:
        name = env_name(key)            # host -> SCC_HOST, which is also the engine's name for it
        if env.get(name):
            try:
                cfg.values[key] = coerce(key, env[name])
                cfg.origins[key] = f"environment {name}"
            except ValueError as e:
                cfg.errors.append(f"environment {name}: {e}")
    for key, v in cfg.values.items():
        problem = check(key, v)
        if problem:
            cfg.errors.append(f"{cfg.origins[key]}: {key}: {problem}")
    for key in USER_ONLY:                   # never used when invalid (its check() error is listed)
        if check(key, cfg.values[key]):
            cfg.values[key], cfg.origins[key] = KEYS[key].default, "default"
    return cfg


def user_value(key: str) -> Any:
    """KEY as your own settings file has it (the default if unset or invalid; None if the file
    can't be read): no project file or environment variable counts."""
    values, _, errors = read_layer(user_config_path(), "", "user")
    if errors:
        return None
    try:
        v = coerce(key, values[key]) if key in values else KEYS[key].default
    except ValueError:
        return KEYS[key].default
    return KEYS[key].default if check(key, v) else v


# ---------------------------------------------------------------- writing
def toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    s = str(v).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'


def table_present(path: Path, prefix: str) -> bool:
    """Whether the file has the table ``prefix`` (even an empty one), or for no prefix, exists."""
    if not path.is_file():
        return False
    if not prefix:
        return True
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    for part in prefix.split("."):
        if not isinstance(data, dict) or part not in data:
            return False
        data = data[part]
    return isinstance(data, dict)


def _without(data: dict, dotted: str) -> dict:
    """A copy of parsed TOML without the key ``dotted``, and without tables left empty on its
    path: what must be equal before and after setting that key."""
    d = copy.deepcopy(data)
    parts = dotted.split(".")
    chain = [d]
    for part in parts[:-1]:
        nxt = chain[-1].get(part)
        if not isinstance(nxt, dict):
            return d
        chain.append(nxt)
    chain[-1].pop(parts[-1], None)
    for i in range(len(parts) - 1, 0, -1):
        if chain[i]:
            break
        chain[i - 1].pop(parts[i - 1], None)
    return d


def _lookup(data: dict, dotted: str) -> Any:
    for part in dotted.split(".") if dotted else ():
        if not isinstance(data, dict) or part not in data:
            raise KeyError(dotted)
        data = data[part]
    return data


def set_in_text(text: str, prefix: str, key: str, value: Any) -> str:
    """Set key (dotted, relative to the table ``prefix``) in TOML text, keeping comments and
    layout (tomlkit). A new key goes into its section's table if there is one, else into
    [prefix] as a dotted key (limits.max_tc = 4). The result is parsed again and must hold
    the value at prefix.key and nowhere else changed in shape: otherwise ValueError, and the
    caller writes nothing."""
    try:
        doc = tomlkit.parse(text)
        table = doc
        parts = prefix.split(".") if prefix else []
        for i, part in enumerate(parts):
            if part not in table:
                table.add(part, tomlkit.table(is_super_table=i < len(parts) - 1))
            table = table[part]
            if not isinstance(table, dict):
                raise ValueError(f"[{'.'.join(parts[:i + 1])}] is not a table")
        section, _, leaf = key.rpartition(".")
        if section and section in table:
            if not isinstance(table[section], dict):
                raise ValueError(f"{prefix + '.' if prefix else ''}{section} is not a table")
            table[section][leaf] = value
        elif section:
            table.add(tomlkit.key([section, leaf]), value)
        else:
            table[key] = value
        new = tomlkit.dumps(doc)
    except TOMLKitError as e:
        raise ValueError(str(e)) from None
    before, after = tomllib.loads(text), tomllib.loads(new)
    full = f"{prefix}.{key}" if prefix else key
    try:
        landed = _lookup(after, full)
    except KeyError:
        landed = None
    if landed != value:
        raise ValueError(f"the edit didn't put {full} where it belongs")
    # nothing else may change (e.g. a key landing in [[tool.uv.index]] instead)
    if _without(after, full) != _without(before, full):
        raise ValueError(f"the edit would change other settings in the file, not just {full}")
    return new


def set_in_file(path: Path, prefix: str, key: str, value: Any) -> None:
    """set_in_text on a file, written atomically; ConfigError (and nothing written) on failure."""
    text = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    try:
        new = set_in_text(text, prefix, key, value)
    except (ValueError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"couldn't edit {path} ({e}); change it by hand with `scc config edit`") from None
    write_text(path, new)


def write_text(path: Path, text: str) -> None:
    """Atomic, durable write with LF line endings; a symlinked file keeps its link."""
    atomic_write(path, text)


def set_value(path: Path, prefix: str, key: str, raw: str) -> Any:
    """Validate and store one setting; returns the stored value. Raises ConfigError."""
    if key not in KEYS:
        raise ConfigError(f"unknown setting '{key}'; see `scc config` for the list")
    try:
        value = coerce(key, raw)
    except ValueError as e:
        raise ConfigError(f"{key}: {e}") from None
    problem = check(key, value)
    if problem:
        raise ConfigError(f"{key}: {problem}")
    set_in_file(path, prefix, key, value)
    return value


def render(home: str, values: dict[str, Any], prefix: str = "", title: str = "") -> str:
    """A commented settings file (or [tool.scc] block) for one layer: the keys given in
    `values` are set, the layer's other keys are listed commented out with their defaults."""
    out = [f"# {title}"] if title else []
    if prefix:
        out.append(f"[{prefix}]")
    current = ""
    for key, k in KEYS.items():
        if k.home != home:
            continue
        section = key.split(".")[0] if "." in key else ""
        if section != current:
            out += ["", f"[{prefix + '.' if prefix else ''}{section}]"] if section else []
            current = section
        leaf = key.split(".")[-1]
        out.append(f"# {k.help}")
        if key in values:
            out.append(f"{leaf} = {toml_value(values[key])}")
        else:
            out.append(f"# {leaf} = {toml_value(k.default)}")
    return "\n".join(out) + "\n"
