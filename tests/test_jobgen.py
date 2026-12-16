import json
import os
import re
import time
from pathlib import Path

import pytest

from scc_kit import config, jobgen
from scc_kit.jobgen import Job, SpecError, make_plan

from .conftest import needs_linux


@pytest.fixture
def cfg():
    c = config.load(None, env={})
    c.values["project"] = "lab"
    return c


def job(**kw):
    jobgen._REGISTRY.clear()
    return Job("j", **kw)


def test_array_chunking(cfg):
    p = make_plan(job(minutes=12, cores=4).map("m.py:f", x=range(30)), cfg)
    assert (p.kind, p.chunk, p.ntasks, p.tc) == ("array", 3, 10, 8)       # 8 x 4 cores = 32
    assert p.hrt_s == 70 * 60                                              # 1.5 x 36 + 15 = 69 -> 70 min
    assert p.expect_s == 2 * 36 * 60                                       # 2 waves of 36 min


def test_small_work_becomes_single(cfg):
    p = make_plan(job(minutes=2).map("m.py:f", x=range(20)), cfg)
    assert p.kind == "single" and p.expect_s == 40 * 60


def test_one_call_single(cfg):
    p = make_plan(job(minutes=300).run("python long.py"), cfg)
    assert p.kind == "single" and p.hrt_s == _min(1.5 * 300 + 15)


def _min(m):
    return int(-(-m * 60 // 300) * 300)


def test_gpu_makes_pool_and_counts_shared_gpus(cfg):
    p = make_plan(job(minutes=60, gpus=1, cores=4).map("m.py:f", x=range(10)), cfg)
    assert p.kind == "pool" and p.device == "gpu"
    assert p.workers_at_once == 2 and p.ntasks == 4 and p.tc == 4      # 2 shared + 2 for idle buy-in
    assert p.budget_min == 360 and p.deadline_min == p.hrt_s // 60 - 10
    assert p.gpu_c == "6.0"


def test_uneven_times_make_pool_with_floor(cfg):
    p = make_plan(job(minutes=30, max_minutes=240).map("m.py:f", x=range(40)), cfg)
    assert p.kind == "pool" and p.est_floor and p.est_min == 240
    assert p.hrt_s <= 12 * 3600


def test_long_calls_reduce_chunk_and_refuse_impossible(cfg):
    p = make_plan(job(minutes=200, kind="array").map("m.py:f", x=range(5)), cfg)
    assert p.chunk == 1 and p.hrt_s <= 12 * 3600
    with pytest.raises(SpecError, match="checkpoint"):
        make_plan(job(minutes=800, kind="array").map("m.py:f", x=range(5)), cfg)
    with pytest.raises(SpecError, match="limits.max_hrt"):
        make_plan(job(minutes=800).run("x"), cfg)


def test_limits_respected(cfg):
    cfg.values["limits.max_tc"] = 4
    p = make_plan(job(minutes=40).map("m.py:f", x=range(100)), cfg)
    assert p.tc == 4 and p.ntasks == 100
    with pytest.raises(SpecError, match="cores per GPU"):
        make_plan(job(minutes=10, gpus=1, cores=16).map("m.py:f", x=range(3)), cfg)


def test_unknown_minutes_needs_pilot(cfg):
    with pytest.raises(jobgen.NeedPilot, match="--pilot"):
        make_plan(job().map("m.py:f", x=range(3)), cfg)


def test_grid_zip_calls_and_format():
    j = job(minutes=1).map("m.py:f", a=[1, 2], b=["x", "y"], out="r/{a}_{b}.json")
    assert [c.args for c in j.call_list][-1] == {"a": 2, "b": "y", "out": "r/2_y.json"}
    assert len(j.call_list) == 4
    j = job(minutes=1).zip("m.py:f", a=[1, 2, 3], b=[4, 5, 6], c=0)
    assert [c.args for c in j.call_list] == [{"a": 1, "b": 4, "c": 0}, {"a": 2, "b": 5, "c": 0}, {"a": 3, "b": 6, "c": 0}]
    with pytest.raises(SpecError, match="different lengths"):
        job().zip("m.py:f", a=[1, 2], b=[1, 2, 3])
    j = job(minutes=1).calls("m.py:f", [{"a": 1}, [2, 3]])
    assert [c.args for c in j.call_list] == [{"a": 1}, [2, 3]]
    j = job(minutes=1).command("python fit.py --seed {seed}", seed=range(3))
    assert [c.target for c in j.call_list][-1] == "python fit.py --seed 2"
    with pytest.raises(SpecError, match="no parameter named 'x'"):
        job().map("m.py:f", out="r/{x}.json")


def test_non_json_arguments_refused():
    with pytest.raises(SpecError, match="not a JSON value"):
        job().map("m.py:f", x=[object()])
    with pytest.raises(SpecError, match="not a JSON value"):
        job().map("m.py:f", x=float("nan"))


def test_target_checks(proj):
    j = job(minutes=1).map("src/model.py:run_case", phi=[1], seed=[2], nope=3)
    assert "no parameter named 'nope'" in jobgen.check_targets(j, proj)[0]
    j = job(minutes=1).map("src/model.py:run_case", phi=[1])
    assert "'seed' is required" in jobgen.check_targets(j, proj)[0]
    j = job(minutes=1).map("src/model.py:missing", x=[1])
    assert "has no function 'missing'" in jobgen.check_targets(j, proj)[0]
    j = job(minutes=1).map("src/nofile.py:f", x=[1])
    assert "not found" in jobgen.check_targets(j, proj)[0]
    assert jobgen.check_targets(job(minutes=1).map("src.model:run_case", phi=[1], seed=[1]), proj) == []


SPEC = '''\
from scc_kit import Job
job = Job("sweep", minutes=12, cores=4, summary="test sweep")
job.map("src/model.py:run_case", phi=[0.1, 0.2, 0.3], seed=range(10), out="results/s/{phi}_{seed}.json")
'''


@needs_linux
@pytest.mark.parametrize("spec,kind,companion", [
    (SPEC, "array", "tasks"),
    (SPEC.replace("cores=4", "cores=4, gpus=1"), "pool", "units"),
    (SPEC.replace("minutes=12", "minutes=1"), "single", "tasks"),
    (SPEC.replace("minutes=12", "minutes=30, max_minutes=200"), "pool", "units"),
])
def test_generated_scripts_pass_preview(proj, scc, spec, kind, companion):
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "sweep.py").write_text(spec)
    r = scc(proj, "new", "jobs/sweep.py")
    assert f"type: {kind}" in r.stdout, r.stdout
    sh = (proj / "jobs" / "sweep.sh").read_text()
    assert sh.startswith("#!/bin/bash -l\n") and sh.endswith("\n") and jobgen.GENERATED in sh
    lines = [ln for ln in (proj / "jobs" / f"sweep.{companion}").read_text().splitlines() if not ln.startswith("#")]
    assert len(lines) == 30 and '"$SCC_KIT/scc_run.py" --job sweep --call 1 ' in lines[0]
    r = scc(proj, "preview", "jobs/sweep.sh", check=False)
    assert r.returncode == 0 and "✓ checks passed" in r.stdout, r.stdout + r.stderr
    if kind == "pool":
        assert " pool jobs/sweep.units: 30 of 30 units" in r.stdout


@needs_linux
def test_regenerate_switches_companion_and_protects_hand_written(proj, scc):
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "sweep.py").write_text(SPEC)
    scc(proj, "new", "jobs/sweep.py")
    assert (proj / "jobs" / "sweep.tasks").exists()
    (proj / "jobs" / "sweep.py").write_text(SPEC.replace("cores=4", "cores=4, gpus=1"))
    scc(proj, "new", "jobs/sweep.py")
    assert (proj / "jobs" / "sweep.units").exists() and not (proj / "jobs" / "sweep.tasks").exists()
    (proj / "jobs" / "mine.sh").write_text("#!/bin/bash -l\n# mine\n")
    (proj / "jobs" / "mine.py").write_text(SPEC.replace('"sweep"', '"mine"'))
    r = scc(proj, "new", "jobs/mine.py", check=False)
    assert r.returncode == 1 and "wasn't made by scc new" in r.stderr
    assert (proj / "jobs" / "mine.sh").read_text() == "#!/bin/bash -l\n# mine\n"


@needs_linux
def test_flags_write_the_same_as_a_spec(proj, scc):
    scc(proj, "new", "a", "--call", "src/model.py:run_case", "--grid", "phi=0.1,0.2,0.3", "--grid", "seed=0:10",
        "--grid", "out=results/s/{phi}_{seed}.json", "--minutes", "12", "--cores", "4", "--summary", "test sweep")
    (proj / "jobs" / "b.py").write_text(SPEC.replace('"sweep"', '"b"'))
    scc(proj, "new", "jobs/b.py")
    a = (proj / "jobs" / "a.tasks").read_text().replace("--job a ", "--job X ").split("\n", 1)[1]
    b = (proj / "jobs" / "b.tasks").read_text().replace("--job b ", "--job X ").split("\n", 1)[1]
    assert a == b


@needs_linux
def test_wizard_scripted(proj, scc):
    answers = "\n".join([
        "1",                          # a Python function
        "src/model.py:run_case",
        "0.1,0.2,0.3",                # phi
        "0:10",                       # seed
        "results/s/{phi}_{seed}.json",  # out (has a default; given here)
        "grid",
        "12",                         # minutes
        "",                           # similar times
        "4",                          # cores
        "0",                          # gpus
        "sweep",                      # name
        "test sweep",                 # summary
    ]) + "\n"
    r = _wizard(proj, answers)
    assert "wrote jobs/sweep.py" in r
    spec = (proj / "jobs" / "sweep.py").read_text()
    assert "minutes=12" in spec and "cores=4" in spec and "seed=range(0, 10)" in spec
    scc(proj, "new", "jobs/sweep.py")                  # what `scc new` does after the wizard
    (proj / "jobs" / "ref.py").write_text(SPEC.replace('"sweep"', '"ref"'))
    scc(proj, "new", "jobs/ref.py")
    a = (proj / "jobs" / "sweep.tasks").read_text().replace("--job sweep ", "--job X ").split("\n", 1)[1]
    b = (proj / "jobs" / "ref.tasks").read_text().replace("--job ref ", "--job X ").split("\n", 1)[1]
    assert a == b


def _wizard(proj, answers):
    """Drive jobgen.wizard with scripted answers, then generate as `scc new` would."""
    import contextlib
    import io
    import os
    feed = iter(answers.split("\n"))
    out = io.StringIO()
    old = os.getcwd()
    os.chdir(proj)
    try:
        c = config.load(proj)
        with contextlib.redirect_stdout(out):
            path = jobgen.wizard(proj, c, ask=lambda prompt: next(feed), say=print)
    finally:
        os.chdir(old)
    return out.getvalue() + f"\n{path}"


@needs_linux
def test_pilot_and_from_pilot(proj, scc):
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "sweep.py").write_text(SPEC.replace("minutes=12", "minutes=None"))
    r = scc(proj, "new", "jobs/sweep.py", check=False)
    assert r.returncode == 1 and "--pilot" in r.stderr
    r = scc(proj, "new", "jobs/sweep.py", "--pilot")
    pilot = (proj / "jobs" / "sweep_pilot.sh").read_text()
    assert "#$ -l h_rt=3:00:00" in pilot and "-N sweep_pilot" in pilot
    assert len([x for x in (proj / "jobs" / "sweep_pilot.tasks").read_text().splitlines() if not x.startswith("#")]) == 3
    # a fetched pilot: record + log with per-call times (8, 10 and 30 minutes: uneven)
    (proj / ".scc").mkdir(exist_ok=True)
    (proj / ".scc" / "jobs.json").write_text(json.dumps({"jobs": {"77": {
        "id": "77", "name": "sweep_pilot", "state": "finished", "fetched_at": time.time(), "submitted": 1}}}))
    (proj / "logs").mkdir(exist_ok=True)
    (proj / "logs" / "sweep_pilot.77.log").write_text(
        "=== exit 0 after 480 s | a\n=== exit 0 after 600 s | b\n=== exit 0 after 1800 s | c\n=== exit 1 after 5 s | d\n")
    r = scc(proj, "new", "jobs/sweep.py", "--from-pilot")
    assert "median 10.0 min, longest 30.0 min -> minutes=12, max_minutes=36" in r.stdout, r.stdout
    spec = (proj / "jobs" / "sweep.py").read_text()
    assert "minutes=12, max_minutes=36" in spec
    assert "type: pool" in r.stdout and (proj / "jobs" / "sweep.units").exists()


@needs_linux
def test_template_and_example(proj, scc):
    scc(proj, "new", "mypool", "--template", "pool")
    text = (proj / "jobs" / "mypool.sh").read_text()
    assert "#$ -P lab" in text and "#$ -N mypool" in text and "UNITS=jobs/mypool.units" in text
    assert "#$ -l buyin" not in text and (proj / "jobs" / "mypool.units").exists()
    for name in ("pool_test", "net_test", "sum_test", "gpu_test"):
        scc(proj, "new", "--example", name)
        r = scc(proj, "preview", f"jobs/{name}.sh", check=False)
        assert r.returncode == 0 and "#$ -P lab" in (proj / "jobs" / f"{name}.sh").read_text(), r.stdout + r.stderr


@needs_linux
def test_submit_py_generates_then_prechecks_nothing_remote(proj, scc, env):
    """`scc submit jobs/x.py --precheck` makes the script, runs the local check, saves key points."""
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "sweep.py").write_text(SPEC)
    r = scc(proj, "submit", "jobs/sweep.py", "--precheck")
    check = json.loads((proj / ".scc" / "submit-check.json").read_text())
    assert check["script"] == "jobs/sweep.sh" and any(p.startswith("array 10 tasks") for p in check["points"])
    assert "scc submit 'jobs/sweep.sh'" in r.stdout


@needs_linux
def test_submit_checks_the_ssh_host_first(proj, scc, tmp_path):
    """A server name is used through its Host block; a host with no block stops before anything runs."""
    user = tmp_path / "user" / "config.toml"
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "sweep.py").write_text(SPEC)
    user.write_text(user.read_text().replace('host = "scc"', 'host = "scc1.bu.edu"'))
    r = scc(proj, "submit", "jobs/sweep.py", "--precheck")
    assert "using its SSH Host alias 'scc'" in r.stderr and "scc config set --user host scc" in r.stderr
    user.write_text(user.read_text().replace('host = "scc1.bu.edu"', 'host = "nowhere"'))
    (proj / ".scc" / "submit-check.json").unlink()
    r = scc(proj, "submit", "jobs/sweep.py", "--precheck", check=False)
    assert r.returncode == 2 and "no 'Host nowhere' block" in r.stderr
    assert not (proj / ".scc" / "submit-check.json").exists()


def test_scc_core_and_gpu_time_limits(cfg):
    with pytest.raises(SpecError, match="1 to 28, 32 or 36"):
        make_plan(job(minutes=10, cores=30).map("m.py:f", x=range(3)), cfg)
    cfg.values["limits.max_cores"] = 64
    assert make_plan(job(minutes=10, cores=32).map("m.py:f", x=range(3)), cfg).cores == 32
    cfg.values["limits.max_hrt"] = "100:00:00"
    p = make_plan(job(minutes=1200, gpus=1, kind="pool").map("m.py:f", x=range(2)), cfg)
    assert 40 * 3600 < p.hrt_s <= 48 * 3600                   # 100 h allowed, GPU jobs capped at 48 h
    with pytest.raises(SpecError, match="48:00:00"):
        make_plan(job(minutes=2000, gpus=1, kind="pool").map("m.py:f", x=range(2)), cfg)
    with pytest.raises(SpecError, match="48:00:00"):
        make_plan(job(minutes=10, gpus=1, h_rt="60:00:00").map("m.py:f", x=range(3)), cfg)


HAND = """#!/bin/bash -l
#$ -P lab
#$ -N hand
#$ -cwd
{extra}
echo hi
"""


@needs_linux
@pytest.mark.parametrize("extra,ok,text", [
    ("#$ -l h_rt=13:00:00", True, "over 12:00:00"),
    ("#$ -l h_rt=800:00:00", False, "720:00:00"),
    ("#$ -l h_rt=01:00:00\n#$ -pe omp 30", False, "1 to 28, 32 or 36"),
    ("#$ -l h_rt=01:00:00\n#$ -pe omp 36", True, "checks passed"),
    ("#$ -l h_rt=50:00:00\n#$ -l gpus=1\n#$ -l gpu_c=7.0", False, "48:00:00"),
    ("#$ -l h_rt=50:00:00\n#$ -l buyin\n#$ -l gpus=1\n#$ -l gpu_c=7.0", True, "buy-in GPUs to allow longer"),
    ("#$ -l h_rt=01:00:00\n# SCC-INCLUDE: conf/.env", False, "credentials"),
    # h_rt forms SGE accepts, or doesn't: never a silent pass (review E-6)
    ("#$ -l h_rt=100::0", True, "over 12:00:00"),            # 100 h: SGE reads empty fields as 0
    ("#$ -l h_rt=800::", False, "720:00:00"),
    ("#$ -l h_rt=50::\n#$ -l gpus=1\n#$ -l gpu_c=7.0", False, "48:00:00"),
    ("#$ -l h_rt=1:30", False, "can't read h_rt=1:30"),
    ("#$ -l h_rt=soon", False, "can't read h_rt=soon"),
    ("#$ -l h_rt=7200", True, "checks passed"),
])
def test_check_applies_scc_limits(proj, scc, extra, ok, text):
    scc(proj, "config", "set", "--user", "limits.max_hrt", "720:00:00")
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "conf").mkdir(exist_ok=True)
    (proj / "conf" / ".env").write_text("TOKEN=x\n")
    (proj / "jobs" / "hand.sh").write_text(HAND.format(extra=extra))
    r = scc(proj, "preview", "jobs/hand.sh", check=False)
    assert (r.returncode == 0) == ok and text in r.stdout + r.stderr, r.stdout + r.stderr


@needs_linux
def test_credentials_never_uploaded(proj, scc):
    (proj / ".env").write_text("TOKEN=x\n" * 100_000)      # the largest files: the preview lists
    (proj / "deploy.pem").write_text("x\n" * 100_000)       # the five largest it would upload
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "hand.sh").write_text(HAND.format(extra="#$ -l h_rt=01:00:00"))
    r = scc(proj, "preview", "jobs/hand.sh", check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert ".env" not in r.stdout and "deploy.pem" not in r.stdout


DATA = Path(jobgen.__file__).resolve().parent / "data"


@needs_linux
@pytest.mark.parametrize("script", ["templates/TEMPLATE.sh", "examples/sum_test.sh", "examples/fetch_test.sh"])
@pytest.mark.parametrize("cmds,code", [("true\ntrue\n", 0), ("true\nfalse\n", 1), ("exit 3\ntrue\n", 3),
                                       ("exit 3\nexit 7\n", 1)])
def test_hand_written_scripts_keep_exit_codes(tmp_path, script, cmds, code):
    """The array template and examples exit 1 when a command failed, 3 when one stopped (review E-10)."""
    import subprocess
    text = (DATA / script).read_text()
    tasks = re.search(r"^TASKS=(\S+)", text, re.M).group(1)
    (tmp_path / "jobs").mkdir()
    (tmp_path / tasks).write_text(cmds)
    # just the part that runs the commands: from the line count (arrays) or the job banner (single)
    body = text[text.index("N=$(grep") if "N=$(grep" in text else text.index("echo \"job $JOB_ID"):]
    head = f"TASKS={tasks}\nCHUNK=5\n"
    r = subprocess.run(["bash", "-c", head + body], cwd=tmp_path, capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "SGE_TASK_ID": "1", "JOB_ID": "1", "HOSTNAME": "h"})
    assert r.returncode == code, r.stdout + r.stderr
    assert r.stdout.count("=== exit ") == 2
    # D2-2: with resuming off (0), a command that succeeds doesn't count as stopped
    r = subprocess.run(["bash", "-c", head + body], cwd=tmp_path, capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "SGE_TASK_ID": "1", "JOB_ID": "1", "HOSTNAME": "h",
                            "SCC_RESUME_EXIT": "0"})
    assert r.returncode == (1 if code else 0), r.stdout + r.stderr


@needs_linux
def test_dry_run_and_failures_write_no_spec(proj, scc):
    """Review U-1: --dry-run writes nothing, and a failed `scc new` doesn't block its own retry."""
    flags = ["--grid", "phi=0.1,0.2", "--grid", "seed=0:10", "--minutes", "12"]
    r = scc(proj, "new", "sweep", "--call", "src/model.py:run_case", *flags, "--dry-run")
    assert "[dry run]" in r.stdout and not (proj / "jobs" / "sweep.py").exists()
    r = scc(proj, "new", "sweep", "--call", "src/model.py:run_cse", *flags, check=False)    # a typo
    assert r.returncode != 0 and not (proj / "jobs" / "sweep.py").exists()
    r = scc(proj, "new", "sweep", "--call", "src/model.py:run_case", *flags)                # the fix works
    assert (proj / "jobs" / "sweep.py").is_file() and (proj / "jobs" / "sweep.sh").is_file()
    before = (proj / "jobs" / "sweep.py").read_text()
    r = scc(proj, "new", "sweep", "--call", "src/model.py:run_cse", *flags, "--force", check=False)
    assert r.returncode != 0 and (proj / "jobs" / "sweep.py").read_text() == before         # restored


@needs_linux
def test_only_specs_in_jobs_are_run(proj, scc):
    """Review S-2: preview/new/submit never run a .py outside jobs/ as a spec."""
    (proj / "src" / "train.py").write_text("open('ran.txt', 'w').write('x')\n")
    for args in (["preview", "src/train.py"], ["new", "src/train.py"], ["submit", "src/train.py", "--precheck"]):
        r = scc(proj, *args, check=False)
        assert r.returncode != 0 and "jobs/NAME.py" in r.stdout + r.stderr, args
    assert not (proj / "ran.txt").exists()


ARRAY = """#!/bin/bash -l
#$ -P lab
#$ -N arr
#$ -cwd
#$ -l h_rt=01:00:00
#$ -t {t}
#$ -tc 2
TASKS=jobs/arr.tasks
CHUNK=5
echo hi
"""


@needs_linux
@pytest.mark.parametrize("t,ok,text", [
    ("1-2", False, "runs only 10: use -t 1-3"),            # 12 commands, CHUNK=5: lines 11-12 never ran
    ("1-3", True, "checks passed"),
    ("1-10", True, "the other tasks run nothing"),
])
def test_array_covers_every_command(proj, scc, t, ok, text):
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "arr.tasks").write_text("".join(f"echo {i}\n" for i in range(12)))
    (proj / "jobs" / "arr.sh").write_text(ARRAY.format(t=t))
    r = scc(proj, "preview", "jobs/arr.sh", check=False)
    assert (r.returncode == 0) == ok and text in r.stdout + r.stderr, r.stdout + r.stderr


@needs_linux
def test_tasks_file_must_be_uploaded(proj, scc):
    (proj / "jobs").mkdir(exist_ok=True)
    (proj / "jobs" / "arr.tasks").write_text("".join(f"echo {i}\n" for i in range(10)))
    (proj / "jobs" / "arr.sh").write_text(ARRAY.format(t="1-2"))
    (proj / ".sccignore").write_text((proj / ".sccignore").read_text() + "\n*.tasks\n")
    r = scc(proj, "preview", "jobs/arr.sh", check=False)
    assert r.returncode != 0 and "jobs/arr.tasks isn't uploaded" in r.stdout, r.stdout
    (proj / "jobs" / "arr.sh").write_text(ARRAY.format(t="1-2").replace("echo hi", "# SCC-INCLUDE: jobs/arr.tasks\necho hi"))
    r = scc(proj, "preview", "jobs/arr.sh", check=False)
    assert "isn't uploaded" not in r.stdout, r.stdout


@pytest.mark.parametrize("before,max_minutes,after", [
    ('Job("s", minutes=5, max_minutes=60, cores=2)', None, 'Job("s", minutes=12, cores=2)'),
    ('Job("s", max_minutes=60, minutes=5)', None, 'Job("s", minutes=12)'),
    ('Job("s", minutes=5, max_minutes=60)', 40, 'Job("s", minutes=12, max_minutes=40)'),
    ('Job("s", minutes=5)', 40, 'Job("s", minutes=12, max_minutes=40)'),
])
def test_from_pilot_rewrites_max_minutes(tmp_path, before, max_minutes, after):
    """D-10: the measured max_minutes replaces the old one, or removes it when calls were even."""
    spec = tmp_path / "s.py"
    spec.write_text(f"from scc_kit import Job\njob = {before}\n")
    j = job(minutes=12)
    j.max_minutes = max_minutes
    assert jobgen.update_spec_minutes(spec, j)
    assert f"job = {after}\n" in spec.read_text()


@needs_linux
def test_doctor_lists_the_scc_rules_with_sources(proj, scc):
    out = scc(proj, "doctor", check=False).stdout
    assert f"checked {config.SCC_RULES_CHECKED}" in out
    assert "720:00:00" in out and "https://www.bu.edu/tech/support/research/system-usage/running-jobs/process-reaper/" in out


def test_ranges_and_default_names():
    """U-6: 0..9 includes both ends; 0:10 is also 0 to 9; command jobs are named after their script."""
    assert jobgen.parse_values("0..9") == range(0, 10) == jobgen.parse_values("0:10")
    assert list(jobgen.parse_values("-2..2")) == [-2, -1, 0, 1, 2]
    assert jobgen.name_hint("map", "src/model.py:run_case") == "run_case"
    assert jobgen.name_hint("command", "python scripts/fit.py --seed {seed}") == "fit"
    assert jobgen.name_hint("run", "bash run_all.sh") == "run_all"
    assert jobgen.name_hint("run", "Rscript --vanilla analyse.R") == "analyse"
    assert jobgen.name_hint("run", "./simulate --n 3") == "simulate"


def _render(spec_text, tmp_path):
    (tmp_path / "jobs").mkdir(exist_ok=True)
    spec = tmp_path / "jobs" / "s.py"
    spec.write_text(spec_text)
    cfg = config.load(None, env={})
    cfg.values["project"] = "lab"
    [job] = jobgen.load_spec(spec, tmp_path)
    plan = jobgen.make_plan(job, cfg)
    return plan, jobgen.render(job, plan, cfg, "jobs/s.py")[0]


def test_single_and_array_jobs_get_a_deadline(tmp_path):
    """C2-13: the checkpoint advice reads $SCC_DEADLINE, which only pool units got."""
    for kind in ("single", "array"):
        plan, text = _render("from scc_kit import Job\n"
                             f"Job('s', minutes=20, kind='{kind}').command('echo {{x}}', x=list(range(6)))\n", tmp_path)
        assert plan.kind == kind
        assert f"export SCC_DEADLINE=$(( $(date +%s) + {plan.hrt_s - min(600, plan.hrt_s // 5)} ))" in text


def test_gpu_type_in_a_spec(tmp_path):
    """C2-14: the skill named gpu_type; a spec now takes it."""
    _, text = _render("from scc_kit import Job\n"
                      "Job('s', minutes=20, gpus=1, gpu_c='8.0', gpu_type='A100').command('echo {x}', x=[1, 2])\n",
                      tmp_path)
    assert "#$ -l gpu_type=A100" in text and "#$ -l gpu_c=8.0" in text
    with pytest.raises(jobgen.SpecError, match="memory suffix"):
        jobgen.Job("t", gpus=1, gpu_type="A100-80G")


@needs_linux
def test_templates_set_the_deadline_from_their_h_rt(tmp_path):
    import subprocess
    import time
    for name in ("TEMPLATE.sh", "TEMPLATE_single.sh"):
        tpl = DATA / "templates" / name
        block = re.search(r"^hrt=.*?^fi$", tpl.read_text(), re.M | re.S).group(0)
        r = subprocess.run(["bash", "-c", block + '\necho "$SCC_DEADLINE"', str(tpl)], capture_output=True, text=True)
        hrt = re.search(r"h_rt=(\d+):(\d+):(\d+)", tpl.read_text()).groups()
        want = time.time() + int(hrt[0]) * 3600 + int(hrt[1]) * 60 + int(hrt[2]) - 600
        assert abs(int(r.stdout.strip()) - want) < 30, (name, r.stdout, r.stderr)


# ---------------------------------------------------------------- SGE_TASK_ID in a single job
def _pinning_snippets():
    """Every copy of the core-pinning code: jobgen's, the pool template's, the env build job's."""
    data = Path(jobgen.__file__).parent / "data"
    out = {"jobgen.PIN_CORES_PY": jobgen.PIN_CORES_PY}
    for f in (data / "templates" / "TEMPLATE_pool.sh", data / "engine" / "scc-env"):
        out[f.name] = re.search(r"python3 -c '\n(.*?)\n'", f.read_text(encoding="utf-8"), re.S).group(1)
    return out


def test_no_copy_of_the_pinning_reads_the_task_id_as_a_number():
    for name, src in _pinning_snippets().items():
        assert 'int(os.environ.get("SGE_TASK_ID"' not in src and "t.isdigit()" in src, name


@pytest.mark.skipif(not hasattr(os, "sched_getaffinity") or len(os.sched_getaffinity(0)) < 2,
                    reason="needs Linux and more than one core (the jobs' nodes)")
@pytest.mark.parametrize("task", ["undefined", None, "", "3"])
def test_core_pinning_takes_any_task_id(task):
    """Grid Engine sets SGE_TASK_ID=undefined in a single job. On a node that doesn't confine
    the job to its cores, the pinning raised on it and the job stopped: "could not choose cores"."""
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if k != "SGE_TASK_ID"}
    env["NSLOTS"] = "1"                       # fewer than this machine's cores: the unconfined branch
    if task is not None:
        env["SGE_TASK_ID"] = task
    for name, src in _pinning_snippets().items():
        r = subprocess.run([sys.executable, "-c", src], env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, (name, task, r.stderr)
        cores = r.stdout.strip().split(",")
        assert len(cores) == 1 and int(cores[0]) in os.sched_getaffinity(0), (name, task, r.stdout)


def test_a_single_job_prints_no_task_number(tmp_path):
    """Its start line printed "task undefined"; an array's names its task."""
    for kind, want in (("single", False), ("array", True)):
        plan, text = _render("from scc_kit import Job\n"
                             f"Job('s', minutes=20, kind='{kind}').command('echo {{x}}', x=list(range(6)))\n", tmp_path)
        line = next(x for x in text.splitlines() if "on $HOSTNAME: cores $CORES" in x)
        assert plan.kind == kind and ("task $SGE_TASK_ID" in line) == want, line


@needs_linux
def test_records_hold_a_task_number_or_nothing(monkeypatch):
    from scc_kit import pool, run
    monkeypatch.setenv("SGE_TASK_ID", "undefined")
    assert run.task_id() is None and pool.who()["task"] == "-"
    monkeypatch.setenv("SGE_TASK_ID", "4")
    assert run.task_id() == "4" and pool.who()["task"] == "4"
