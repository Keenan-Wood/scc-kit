"""scc_run: call one Python function of the project with JSON arguments (runs in SCC jobs).

Jobs made by `scc new` from a Python function run each call as

    python3 "$SCC_KIT/scc_run.py" --job NAME --call N TARGET 'JSON'

from the project root, with the job's own Python (the SCC env from uv.lock, if any).

- TARGET is ``path/to/file.py:function`` or ``package.module:function``; the project root is
  put first on ``sys.path``, so the function's own imports work as they do locally.
- JSON is an object (keyword arguments) or a list (positional arguments).
- A return value other than None is saved as JSON in ``results/.runs/NAME/<key>.json``, where
  key is a hash of the target and its arguments (so editing the spec never gives an old file a
  new meaning), as {"target", "args", "value", "call", "job_id", "task_id", "finished"}
  (``repr`` for values JSON can't hold), so a small function needn't write files itself.
- A ``src/`` layout works: ``module:function`` is found under the project root or ``src/``.
- Exit status: 0 on success; 1 if the function raised (the traceback is printed); the
  ``resume_exit`` status (3 unless set otherwise; SCC_RESUME_EXIT in jobs) if it saved its
  work and stopped early: ``raise scc_kit.Stop()`` (inside jobs, ``scc_kit`` is provided by
  this runner if the job's Python doesn't have the package) or ``raise SystemExit(3)`` with
  that status. It shows as "stopped · resubmit" and a resubmit continues.
- ``SCC_DEADLINE`` (epoch seconds), when the job sets one, is passed through unchanged;
  ``scc_kit.deadline_left()`` returns the seconds left (inf without one).

Standard library only, Python 3.8+ (it runs under whatever Python the job uses).
"""
import argparse
import hashlib
import importlib
import importlib.util
import json
import os
import sys
import time
import traceback
import types
from pathlib import Path


def resume_exit() -> int:
    """The 'saved and stopped, resubmit' exit status: SCC_RESUME_EXIT (as qsub passes it to
    jobs) or RESUME_EXIT, else 3; 0 means resuming is off. As in scc_pool.py."""
    try:
        return int(os.environ.get("SCC_RESUME_EXIT") or os.environ.get("RESUME_EXIT") or "3")
    except ValueError:
        return 3


class Stop(Exception):
    """Raise after saving state: the call exits with the resume status (3 unless set
    otherwise), shown as "stopped · resubmit"."""


def deadline_left() -> float:
    """Seconds until $SCC_DEADLINE, or infinity without one."""
    try:
        return float(os.environ["SCC_DEADLINE"]) - time.time()
    except (KeyError, ValueError):
        return float("inf")


def provide_scc_kit() -> None:
    """Make `import scc_kit` (Stop, deadline_left) work in jobs whose Python lacks the package."""
    try:
        import scc_kit  # noqa: F401  (the real package: nothing to do)
        return
    except ImportError:
        pass
    shim = types.ModuleType("scc_kit")
    setattr(shim, "Stop", Stop)                  # noqa: B010  (a module made at run time)
    setattr(shim, "deadline_left", deadline_left)  # noqa: B010
    shim.__doc__ = "Minimal scc_kit provided by scc_run.py inside SCC jobs."
    sys.modules["scc_kit"] = shim


def load_function(target: str):
    """'file.py:func' or 'pkg.mod:func' (relative to the current folder) -> the function."""
    mod_part, sep, func_name = target.rpartition(":")
    if not sep or not mod_part or not func_name:
        raise SystemExit(f"scc_run: target must be 'file.py:function' or 'module:function', got {target!r}")
    root = os.getcwd()
    if root not in sys.path:
        sys.path.insert(0, root)
    src = os.path.join(root, "src")              # a src/ layout, as the local check accepts
    if os.path.isdir(src) and src not in sys.path:
        sys.path.insert(1, src)
    if mod_part.endswith(".py") or "/" in mod_part:
        path = Path(mod_part)
        if not path.is_file():
            raise SystemExit(f"scc_run: {path} not found (run from the project root)")
        name = "_scc_target_" + "".join(c if c.isalnum() else "_" for c in path.with_suffix("").as_posix())
        spec = importlib.util.spec_from_file_location(name, str(path))
        if spec is None or spec.loader is None:
            raise SystemExit(f"scc_run: can't load {path} as Python")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    else:
        module = importlib.import_module(mod_part)
    try:
        func = getattr(module, func_name)
    except AttributeError:
        raise SystemExit(f"scc_run: {mod_part} has no function {func_name!r}") from None
    if not callable(func):
        raise SystemExit(f"scc_run: {target} is not callable")
    return func


def result_key(target: str, args) -> str:
    """The name of a call's result file: the same call always gets the same name."""
    text = json.dumps([target, args], sort_keys=True, separators=(",", ":"), default=repr)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def task_id():
    """This array task's number (as Grid Engine gives it, a string), or None: Grid Engine sets
    SGE_TASK_ID to "undefined" in a single (non-array) job."""
    t = os.environ.get("SGE_TASK_ID", "")
    return t if t.isdigit() else None


def save_result(job: str, call: str, target: str, args, value) -> Path:
    out = Path("results") / ".runs" / job / "{}.json".format(result_key(target, args))
    out.parent.mkdir(parents=True, exist_ok=True)
    record = {"target": target, "args": args, "value": value, "call": call,
              "job_id": os.environ.get("JOB_ID"), "task_id": task_id(),
              "finished": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    try:
        text = json.dumps(record, indent=1, default=repr)
    except (TypeError, ValueError):
        record["value"] = repr(value)
        text = json.dumps(record, indent=1, default=repr)
    tmp = out.with_name(".{}.{}.tmp".format(out.name, os.getpid()))   # unique per writer
    tmp.write_text(text + "\n", encoding="utf-8")
    os.replace(str(tmp), str(out))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scc_run.py", description=__doc__.split("\n")[0])
    ap.add_argument("--job", default="job", help="job name (folder for return values)")
    ap.add_argument("--call", default="0", help="call number (file name for the return value)")
    ap.add_argument("target", help="file.py:function or module:function")
    ap.add_argument("args", nargs="?", default="{}", help="JSON object or list of arguments")
    a = ap.parse_args(argv)
    try:
        args = json.loads(a.args)
    except ValueError as e:
        print(f"scc_run: arguments are not valid JSON: {e}", file=sys.stderr)
        return 2
    provide_scc_kit()
    func = load_function(a.target)
    stop_types = (Stop,) + ((sys.modules["scc_kit"].Stop,) if hasattr(sys.modules.get("scc_kit"), "Stop") else ())
    print(f"scc_run: {a.target}({json.dumps(args)[:300]})", flush=True)
    try:
        value = func(**args) if isinstance(args, dict) else func(*args) if isinstance(args, list) else func(args)
    except stop_types as e:
        if not resume_exit():          # resume_exit = 0: off, so stopping early is a failure (D2-2)
            print(f"scc_run: stopped early ({e or 'saved'}), but resuming is off (resume_exit = 0): failed",
                  flush=True)
            return 1
        print(f"scc_run: stopped early ({e or 'saved'}); resubmit to continue", flush=True)
        return resume_exit()
    except SystemExit as e:
        if e.code is not None and not isinstance(e.code, int):
            print(f"scc_run: {e.code}", file=sys.stderr, flush=True)   # SystemExit("message")
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if code and code == resume_exit():
            print(f"scc_run: stopped early (exit {code}); resubmit to continue", flush=True)
        return code
    except Exception:                                      # noqa: BLE001
        traceback.print_exc()
        return 1
    if value is not None:
        print(f"scc_run: returned {json.dumps(value, default=repr)[:300]} -> {save_result(a.job, a.call, a.target, args, value)}",
              flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
