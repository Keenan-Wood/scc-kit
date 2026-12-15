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

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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
    "polling.queue_sec": Key(int, 60, "poll this often (s) in a job's first 10 min of waiting to start; then every 5 min",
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
    # --- usually in the project's settings
    "remote_dir": Key(str, "", "where this project is mirrored on the SCC (under /projectnb/...)",
                      "project", "REMOTE_DIR"),
    "job_name": Key(str, "", "default job name (-N) for this project", "project", "JOB_NAME"),
    "fetch_dirs": Key(list, ["results", "logs"], "folders copied back from the SCC", "project",
                      "FETCH_DIRS"),
    "python_env": Key(str, "auto", "auto: build the SCC Python env from uv.lock at submit; none: never",
                      "project", "PY_ENV", ("auto", "none")),
    "env_prune_days": Key(int, 14, "remove SCC Python envs no job has used for this many days", "project",
                          "ENV_PRUNE_DAYS"),
    "upload_warn_mb": Key(int, 500, "warn when the upload set is larger than this", "project",
                          "UPLOAD_WARN_MB"),
    "resume_exit": Key(int, 3, "exit status meaning 'saved its work, resubmit to continue' (0 = off)",
                       "project", "RESUME_EXIT"),
}
SECTIONS = ("limits", "polling", "job")

# SCC rules from BU Research Computing's documentation (Running Jobs, GPU Computing, Project
# Disk Space); the checks and the job generator apply them whatever the settings say.
SCC_MAX_HRT = "720:00:00"     # longest h_rt on shared nodes (single-core and -pe omp jobs)
GPU_MAX_HRT = "48:00:00"      # longest h_rt for GPU jobs on shared nodes
BUYIN_HRT = "12:00:00"        # most buy-in nodes run other groups' jobs only up to this
OMP_CORES = frozenset([*range(1, 29), 32, 36])   # what '-pe omp N' accepts
RESTRICTED_LOGIN = "scc4.bu.edu"  # the only login node for /restricted (Confidential data)


def hrt_seconds(text: str) -> int:
    h, m, s = (int(x) for x in text.split(":"))
    return h * 3600 + m * 60 + s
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
HEADER = re.compile(r"^\s*\[([^\[\]]+)\]\s*(#.*)?$")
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
    text = path.read_text(encoding="utf-8")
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
    if key == "remote_dir" and v and not re.match(r"^/(projectnb|restricted|project)/\S+$", v):
        return ("expected a path under /projectnb/ or /project/ (/restricted/ for Confidential data), "
                "e.g. /projectnb/lab/you/project")
    if key == "job.gpu_c" and v and not re.fullmatch(r"\d+(\.\d+)?", v):
        return "expected a compute capability such as 7.0"
    if key == "job.mem_per_core" and v and not re.fullmatch(r"\d+[MG]", v):
        return "expected e.g. 4G or 500M"
    if key == "job.target_minutes" and not 10 <= v <= 60:
        return "expected 10 to 60"
    if k.type is int and v < 0:
        return "must not be negative"
    if key == "host" and not v:
        return "must not be empty"
    if k.type is list and not all(isinstance(x, str) and x for x in v):
        return "expected a list of non-empty strings"
    if key == "fetch_dirs" and any(x.startswith("/") or ".." in x for x in v):
        return "folders must be relative to the project, without '..'"
    return None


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


def load(root: Path | None, env: dict | None = None) -> Config:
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
    return cfg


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


def _split_value(rest: str) -> tuple[str, str]:
    """'  "a" # note' -> ('"a"', ' # note'): the value text and what follows it."""
    cuts = sorted({len(rest), *[i for i, c in enumerate(rest) if c == "#"]})
    for cut in cuts:
        try:
            tomllib.loads("x = " + rest[:cut])
        except tomllib.TOMLDecodeError:
            continue
        val = rest[:cut].rstrip()
        return val.strip(), rest[len(rest[:cut].rstrip()):]
    raise ValueError("value spans several lines")


def set_in_text(text: str, prefix: str, key: str, value: Any) -> str:
    """Set key (dotted, relative to prefix) in TOML text, keeping comments and layout."""
    lines = text.splitlines()
    full = f"{prefix}.{key}" if prefix else key
    new_val = toml_value(value)
    where = key_lines(text)
    if full in where:
        i = where[full] - 1
        m = re.match(r"^(\s*[^=]+?=\s*)(.*)$", lines[i])
        old, tail = _split_value(m.group(2))
        lines[i] = m.group(1) + new_val + tail
        return "\n".join(lines) + "\n"
    # not set yet: into [prefix.section] if that table exists, else into [prefix] as a dotted key
    section, _, leaf = key.rpartition(".")
    headers = {_clean(m.group(1)): n for n, line in enumerate(lines) if (m := HEADER.match(line))}
    sub = f"{prefix}.{section}" if prefix and section else section
    if section and sub in headers:
        table, line_key = sub, leaf
    else:
        table, line_key = prefix, key
    if table and table not in headers:
        lines += ([""] if lines and lines[-1].strip() else []) + [f"[{table}]"]
        headers[table] = len(lines) - 1
    start = headers[table] + 1 if table else 0
    end = next((n for n in sorted(headers.values()) if n >= start), len(lines))
    insert = start
    for n in range(start, end):            # after the block's last key line
        if KEYLINE.match(lines[n]):
            insert = n + 1
    lines.insert(insert, f"{line_key} = {new_val}")
    return "\n".join(lines) + "\n"


def write_text(path: Path, text: str) -> None:
    """Atomic write with LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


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
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        new = set_in_text(text, prefix, key, value)
        tomllib.loads(new)
    except (ValueError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"couldn't edit {path} ({e}); change it by hand with `scc config edit`") from None
    write_text(path, new)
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
