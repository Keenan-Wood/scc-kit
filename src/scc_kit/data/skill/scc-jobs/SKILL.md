---
name: scc-jobs
description: Prepare, check and explain batch jobs for Boston University's SCC cluster with this project's scc-kit (the `scc` command), from job specs in jobs/ (arrays, worker pools, single and GPU jobs, checkpoints) to job status, failures and sizing the next job.
when_to_use: Use when work should run on the SCC (anything that would take more than about 45 minutes locally, parameter sweeps, many seeds or cases, GPU training), when writing or editing files in jobs/, when the user asks about a job's status, logs, results or failures, or when they type /scc-jobs with what to run.
argument-hint: "[what to run, e.g. sweep run_case over phi and 10 seeds]"
paths: ["jobs/**", "scc.toml", ".sccignore"]
metadata:
  scc-kit: "@@VERSION@@"
---
<!-- scc-kit @@VERSION@@: written by `scc init` and replaced on upgrades; don't edit (settings: `scc config`) -->

# SCC jobs with scc-kit

## Rules (always)
The user submits every job. Never run ssh, scp, sftp, rsync, qsub, qdel, or the `scc` commands that contact the SCC or change the job record: `scc submit`, `session`, `queue`, `fetch`, `cancel`, `watch`, `task`, `keepalive`, `cluster`, `init`, `extension`, `config set`, `config edit`, by any path or launcher (`python -m scc_kit`, `uv run`, `uvx`, `wsl`, `bash -c`), and never write code that calls them. The user runs these: suggest the exact command instead. A hook (`.claude/hooks/scc-guard.sh`) blocks them when Claude Code was started in the project folder, but the rule holds whether or not it is active (a session started in a subfolder has the skill without the hook); never look for ways around it, and never change how strictly it checks (`guard.strict`, the user's setting, and its copy `~/.config/scc/guard-strict` in the Windows profile). Never modify, reinstall, upgrade or uninstall the kit itself: the installed `scc` (its uv tool folder, `~/.local/bin/scc`), the SCC Jobs extension, or the files `scc init` wrote (`.claude/hooks/scc-guard.sh`, `.claude/skills/scc-jobs/`, `.claude/.scc-kit.json`); reading them is fine. To update, suggest the user's commands (`uv tool install --force …`, then `scc init`). If a job looks obsolete, give the user its ID to cancel.

## Workflow
1. **Local or SCC?** Run it on the SCC when it would take more than about 45 minutes locally, or needs a GPU or many runs.
2. **Read the limits:** `scc config` (no permission prompt). Use its values (`project`, `limits.*`, `job.*`), not guesses.
3. **Write the job:** a spec `jobs/NAME.py` ([reference/spec.md](reference/spec.md), [examples/](examples/)). Hand-write a script only when a spec can't express the work: `scc new NAME --template array|single|pool`, then follow [reference/rules.md](reference/rules.md). Have it keep only the results the user needs, in compact files, and estimate their total size (`results="2G"`; [reference/data-and-uploads.md](reference/data-and-uploads.md#results-keep-them-small)).
4. **Generate:** `scc new jobs/NAME.py` (Claude Code asks the user first: it runs the spec). If the time per call is unknown, make a pilot first: `--pilot`, then `--from-pilot` once the user has run and fetched it.
5. **Check:** `scc preview jobs/NAME.sh` (asks first). Fix every `✗`; consider every `!`, the upload size and the results estimate.
6. **Hand over:** give the script path, the job type, tasks, h_rt and EXPECT from the preview, the expected size of the results, and the command for the user: `scc submit jobs/NAME.sh` (or Ctrl+Alt+S in VS Code).

## Choosing the job type (`scc new` applies this)
- Many independent runs of similar length: an **array** (each task 10 to 60 minutes).
- Uneven or unknown run times, GPU work in several units, or work that can run on CPUs or GPUs: a **worker pool** ([reference/pools-and-checkpoints.md](reference/pools-and-checkpoints.md)).
- One run that can't be split: a **single** job. If it needs more than `limits.max_hrt`, propose checkpointing before writing it.
- Never many separate small jobs where an array would do.

## Reference (read the one you need)
- [reference/spec.md](reference/spec.md): the `Job` API (`map`, `zip`, `calls`, `command`, `run`), settings, return values, `Stop`, pilots, `scc new` flags.
- [reference/rules.md](reference/rules.md): required directives, h_rt, cores and the SCC's limits, for hand-written scripts.
- [reference/gpu.md](reference/gpu.md): before requesting any GPU.
- [reference/pools-and-checkpoints.md](reference/pools-and-checkpoints.md): pools, claims, deadlines, resuming long work.
- [reference/data-and-uploads.md](reference/data-and-uploads.md): what data may go to the SCC, `.sccignore`, `SCC-INCLUDE`, keeping results small, the quota, Python environments.
- [reference/status-and-sizing.md](reference/status-and-sizing.md): job status, logs, failures, sizing a job from finished ones, the cluster snapshot.
- [examples/](examples/): `cpu_sweep.py`, `uneven_pool.py`, `gpu_train.py`, specs `scc new` accepts once copied to `jobs/` and pointed at real functions.
