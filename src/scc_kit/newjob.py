"""`scc new`: create a job from a spec, flags, the wizard, a template or an example."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import config, jobgen
from ._common import JOB_NAME

DATA = Path(__file__).resolve().parent / "data"
EXAMPLES = {
    "sum_test": ["sum_test.sh", "sum_test.tasks"],
    "gpu_test": ["gpu_test.sh"],
    "fetch_test": ["fetch_test.sh", "fetch_test.tasks", "fetch_test_files/requirements.txt",
                   "fetch_test_files/test_job.py", "fetch_test_files/verify_fetch.py"],
    "pool_test": ["pool_test.sh", "pool_test.units"],
    "net_test": ["net_test.sh"],
}
HELP = """\
scc new                      the wizard: asks what to run and writes jobs/NAME.py and the job
scc new jobs/NAME.py         make (or remake) the job from a spec file
scc new NAME --call src/model.py:run_case --grid phi=0.1,0.2 --grid seed=0:10 --minutes 12
scc new NAME --command "python fit.py --seed {seed}" --grid seed=0:20 --minutes 30
scc new NAME --run "python scripts/train.py" --minutes 240 --gpus 1
scc new jobs/NAME.py --pilot  /  --from-pilot      time a few calls first, then size the job
scc new NAME --template array|single|pool          a template to fill in by hand
scc new --example sum_test|gpu_test|fetch_test|pool_test|net_test
"""


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.description = "Create a job. " + HELP
    p.formatter_class = argparse.RawDescriptionHelpFormatter
    p.add_argument("target", nargs="?", help="a spec file (jobs/NAME.py) or a new job's NAME")
    what = p.add_argument_group("what each call runs (with a NAME)")
    what.add_argument("--call", metavar="FILE.py:FUNC", help="a Python function of the project")
    what.add_argument("--command", metavar="TEMPLATE", help="a shell command with {param} fields")
    what.add_argument("--run", metavar="COMMAND", help="one shell command (a single job)")
    what.add_argument("--grid", action="append", default=[], metavar="NAME=VALUES",
                      help="parameter values: a,b,c, a range first..last (0..9), or start:stop[:step] "
                           "as in Python (0:10 is also 0 to 9); repeat for more")
    what.add_argument("--zip", action="store_true", help="pair the --grid lists instead of combining them")
    s = p.add_argument_group("settings (otherwise from `scc config`, table job)")
    s.add_argument("--minutes", type=float, help="typical minutes per call")
    s.add_argument("--max-minutes", type=float, help="the longest a call may take (uneven times)")
    s.add_argument("--cores", type=int)
    s.add_argument("--gpus", type=int)
    s.add_argument("--kind", choices=("auto", "array", "pool", "single"))
    s.add_argument("--h-rt", metavar="H:MM:SS")
    s.add_argument("--include", action="append", default=[], help="an ignored input the calls read")
    s.add_argument("--module", action="append", default=[], help="a module to load (repeat)")
    s.add_argument("--results", metavar="SIZE",
                   help="what the job leaves on the SCC in all, e.g. 2G (checked against the quota at submit)")
    s.add_argument("--summary")
    s.add_argument("--description")
    o = p.add_argument_group("other")
    o.add_argument("--pilot", nargs="?", type=int, const=jobgen.PILOT_CALLS, metavar="N",
                   help=f"make NAME_pilot, which times the first N calls (default {jobgen.PILOT_CALLS})")
    o.add_argument("--from-pilot", action="store_true", help="size the job from its fetched pilot")
    o.add_argument("--template", choices=("array", "single", "pool"))
    o.add_argument("--example", choices=sorted(EXAMPLES))
    o.add_argument("--dry-run", action="store_true", help="show the plan, write nothing")
    o.add_argument("--force", action="store_true",
                   help="replace existing files: jobs/NAME.py when making it from flags, and job "
                        "scripts or examples not made by scc new")


def say(msg: str) -> None:
    print(msg, flush=True)


def run(a: argparse.Namespace) -> int:
    from .cli import err, open_project
    proj = open_project()
    root, cfg = proj.root, proj.cfg
    try:
        if a.example:
            return copy_example(root, cfg, a.example, a.force)
        if a.template:
            if not a.target:
                return err("give the job a name: scc new NAME --template " + a.template, 2)
            return copy_template(root, cfg, a.target, a.template, a.force)
        if a.target and a.target.endswith(".py"):
            return generate(root, cfg, Path(a.target), a)
        if a.call or a.command or a.run:
            if not a.target:
                return err("give the job a name: scc new NAME --call ...", 2)
            return from_flags(root, cfg, a)
        if a.target:
            spec = root / "jobs" / f"{a.target}.py"
            if spec.is_file():
                return generate(root, cfg, spec, a)
            return err(f"say what to run: --call, --command or --run (or run plain `scc new` for the wizard)\n{HELP}", 2)
        if not sys.stdin.isatty():
            return err("the wizard needs a terminal; use a spec file or flags:\n" + HELP, 2)
        made = jobgen.wizard(root, cfg)
        if made is None:
            return 1
        spec = made
        return generate(root, cfg, spec, a, from_wizard=True)
    except jobgen.SpecError as e:
        return err(str(e), 1)
    except KeyboardInterrupt:
        say("\nstopped; nothing more written")
        return 130


def spec_from_flags(root: Path, a: argparse.Namespace) -> tuple[Path, str]:
    name = a.target
    if not JOB_NAME.fullmatch(name):
        raise jobgen.SpecError(f"job name {name!r}: a letter first, then letters, digits, '_', '-' or '.'")
    path = root / "jobs" / f"{name}.py"
    if path.exists() and not a.force:
        raise jobgen.SpecError(f"jobs/{name}.py exists: edit it and run `scc new jobs/{name}.py` "
                               "(or pass --force to replace it)")
    params = {}
    for g in a.grid:
        k, sep, v = g.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_]\w*", k):
            raise jobgen.SpecError(f"--grid {g!r}: expected NAME=VALUES, e.g. seed=0:10 or phi=0.1,0.2")
        params[k] = jobgen.parse_values(v)
    settings = {}
    for key in ("minutes", "max_minutes", "cores", "gpus", "kind", "h_rt", "results", "summary", "description"):
        v = getattr(a, key)
        if v is not None:
            settings[key] = int(v) if isinstance(v, float) and v.is_integer() else v
    if a.include:
        settings["includes"] = a.include
    if a.module:
        settings["modules"] = a.module
    settings.setdefault("minutes", None)
    if a.call:
        calls = [("zip" if a.zip else "map", a.call, params)]
    elif a.command:
        if a.zip:
            raise jobgen.SpecError("--zip works with --call; for commands, give one --grid per field")
        calls = [("command", a.command, params)]
    else:
        calls = [("run", a.run, {})]
    return path, jobgen.spec_source(name, settings, calls)


def from_flags(root: Path, cfg, a: argparse.Namespace) -> int:
    """Write the spec, make the job from it; keep the spec only if that worked and this isn't a
    dry run (a failed or dry run leaves things as they were, so the same command can run again)."""
    path, source = spec_from_flags(root, a)
    previous = path.read_text(encoding="utf-8") if path.is_file() else None
    config.write_text(path, source)
    kept = False
    try:
        rc = generate(root, cfg, path, a)
        kept = rc == 0 and not a.dry_run
        return rc
    finally:
        if kept:
            say(f"wrote jobs/{path.name} (the spec: edit it and run `scc new jobs/{path.name}` to remake the job)")
        elif previous is None:
            path.unlink(missing_ok=True)
        else:
            config.write_text(path, previous)


def generate(root: Path, cfg, spec: Path, a: argparse.Namespace, from_wizard: bool = False) -> int:
    full = spec if spec.is_absolute() else root / spec
    if not full.is_file():
        raise jobgen.SpecError(f"{spec} not found")
    jobs = jobgen.load_spec(full, root)
    for job in jobs:
        if a.from_pilot:
            times, jid = jobgen.pilot_times(root, job.name)
            say(jobgen.apply_pilot(job, times) + f"  (job {jid})")
            if jobgen.update_spec_minutes(full, job):
                say(f"  saved in {job.spec}")
            else:
                say(f"  add minutes={job.minutes:g} to the Job(...) in {job.spec} to keep it")
        problems = jobgen.check_targets(job, root)
        if problems:
            raise jobgen.SpecError("\n  ".join(["the calls don't match the code:"] + problems))
        if a.pilot or (from_wizard and job.minutes is None):
            pj = jobgen.pilot_job(job, a.pilot or jobgen.PILOT_CALLS)
            plan = jobgen.make_plan(pj, cfg)
            if a.dry_run:
                say(f"[dry run] would write jobs/{pj.name}.sh: {plan.ncalls} calls, h_rt {jobgen.hms(plan.hrt_s)}")
                continue
            w = jobgen.write_job(pj, cfg, root, force=a.force, plan=plan,
                                 spec=job.spec.as_posix() if job.spec else f"jobs/{job.name}.py")
            say(jobgen.describe(w, root, pj))
            say(f"\nnext: submit the pilot (scc submit {w.script.relative_to(root)}, or Ctrl+Alt+S in VS Code);\n"
                f"after it's fetched: scc new {job.spec} --from-pilot")
            continue
        try:
            plan = jobgen.make_plan(job, cfg)
        except jobgen.NeedPilot as e:
            raise jobgen.SpecError(str(e)) from None
        if a.dry_run:
            say(f"[dry run] {job.name}: {plan.kind}, {plan.ncalls} calls; h_rt {jobgen.hms(plan.hrt_s)}, "
                f"EXPECT {jobgen.hms(plan.expect_s)}")
            for n in plan.notes:
                say(f"  {n}")
            continue
        w = jobgen.write_job(job, cfg, root, force=a.force, plan=plan)
        say(jobgen.describe(w, root, job))
        rel = w.script.relative_to(root)
        say(f"\nnext: scc preview {rel}   then submit: scc submit {rel} (or Ctrl+Alt+S in VS Code)")
    return 0


def _fill(text: str, root: Path, cfg, name: str | None) -> str:
    project = cfg["project"] or "YOUR_PROJECT"
    text = text.replace("yourproject", project)
    if name:
        text = re.sub(r"MyJob", name, text)
    if not cfg["require_buyin"]:
        text = re.sub(r"^#\$ -l buyin\n", "", text, flags=re.M)
    elif "#$ -l buyin" not in text:
        text = re.sub(r"^(#\$ -P .*\n)", r"\1#$ -l buyin\n", text, count=1, flags=re.M)
    return text


def _write_new(root: Path, rel: str, text: str, force: bool) -> None:
    p = root / rel
    if p.exists() and not force:
        raise jobgen.SpecError(f"{rel} exists already (pass --force to replace it)")
    config.write_text(p, text)
    if p.suffix == ".sh":
        p.chmod(p.stat().st_mode | 0o111)
    say(f"wrote {rel}")


def copy_template(root: Path, cfg, name: str, kind: str, force: bool) -> int:
    if not JOB_NAME.fullmatch(name):
        raise jobgen.SpecError(f"job name {name!r}: a letter first, then letters, digits, '_', '-' or '.'")
    src = {"array": "TEMPLATE.sh", "single": "TEMPLATE_single.sh", "pool": "TEMPLATE_pool.sh"}[kind]
    text = _fill((DATA / "templates" / src).read_text(encoding="utf-8"), root, cfg, name)
    _write_new(root, f"jobs/{name}.sh", text, force)
    if kind == "array":
        _write_new(root, f"jobs/{name}.tasks",
                   f"# Commands of jobs/{name}.sh: one shell command per line, run from the project root.\n", force)
    elif kind == "pool":
        _write_new(root, f"jobs/{name}.units", (DATA / "templates" / "TEMPLATE.units").read_text(encoding="utf-8"),
                   force)
    say(f"\nfill in jobs/{name}.sh (SUMMARY, EST, EXPECT, resources, the work), then: scc preview jobs/{name}.sh")
    return 0


def copy_example(root: Path, cfg, name: str, force: bool) -> int:
    for rel in EXAMPLES[name]:
        text = (DATA / "examples" / rel).read_text(encoding="utf-8")
        _write_new(root, f"jobs/{rel}", _fill(text, root, cfg, None) if rel.endswith(".sh") else text, force)
    say(f"\nnext: scc preview jobs/{name}.sh, then submit it")
    return 0
