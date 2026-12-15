## SCC batch jobs

I submit all cluster jobs myself. Your job is to prepare them; never run ssh, rsync, qsub or `tools/scc-submit`.

**Choosing whether to run locally or as a job on the SCC**
- Any code expected to take longer than 45 minutes when run locally should be configured as a job and staged to run on the SCC.

**Choosing the job type**
- Many independent runs (parameter sweeps, cases, seeds) → one array job from `jobs/TEMPLATE.sh`, with the commands in `jobs/MyJob.tasks` (one shell command per line, run from the project root, outputs under `results/`).
- Independent units whose run times are uneven or unknown, any GPU work with several units, or work that could run on CPUs or GPUs → a worker pool from `jobs/TEMPLATE_pool.sh`, with the units in `jobs/NAME.units` (format in `jobs/TEMPLATE.units`). Each array task is a worker that claims the next unfinished unit, so the result doesn't depend on how many tasks start, and a resubmit runs only what is missing. When both GPUs and CPUs can do the work, write a CPU + GPU pair: two copies of the template, `DEVICE=cpu` and `DEVICE=gpu`, sharing one units file (GPU lines from the top, CPU lines from the other end).
- One run that can't be split into independent pieces → a single job from `jobs/TEMPLATE_single.sh`.
- Never submit many separate small jobs where an array would do.

**Required directives (both types)**
- `-P yourproject`, `-cwd`, an explicit `-l h_rt` of 12:00:00 or less, and `-l buyin` if REQUIRE_BUYIN==1 in `tools/scc.conf`.
- Set h_rt to about 1.5 × the expected time, plus 15 minutes.
- Keep the file ending with a newline.

**Array jobs**
- Set `-tc` to 16 or less, with `-tc` × cores per task ≤ 32.
- Group work so each array task runs at least 10 minutes (aim for 20–60): CHUNK = ceil(target minutes / minutes per command); array size = ceil(commands / CHUNK).

**Worker pools**
- Set `-tc` equal to `-t`, so all workers start together (GPU pools: the GPU rules below decide how many really run).
- BUDGET is each worker's work time: a unit starts only if elapsed + its estimate fits. Give every kind an estimate in EST; for kinds whose times vary widely add `--est-floor`. Set h_rt to about BUDGET + the longest unit + 15 minutes (≤ 12:00:00), and DEADLINE at least 10 minutes before h_rt.
- EXPECT: total unit time ÷ the workers that run at once, plus the longest unit; for GPU pools count ⌊2 / GPUs per task⌋ workers.
- Units are independent and run in any order. Put the work that needs a GPU, or the longest, first. Where a GPU block and a CPU single can name the same piece, claim each piece in the command (`python3 tools/scc_pool.py claim DIR KEY`).
- Claims live under `results/.pool/` (or `--claims`); never delete or edit them in a job. After a fetch, `python3 tools/scc_pool.py status --units jobs/NAME.units` (local, read-only, no approval needed) shows what is done and what is left; use it before proposing a resubmit.

**Checkpoints**
- Work that could run past h_rt, or that needs more than 12 hours in total, should checkpoint: save its state atomically (write a temp file, then rename) every few minutes, resume from the saved state when restarted, and when the time left before `SCC_DEADLINE` (epoch seconds, set by the pool's DEADLINE) is shorter than the next step, save and exit 3. Exit 3 shows as "stopped · resubmit" and I resubmit to continue. Split long work into independent pieces where possible (e.g. one MCMC chain per task, merged by whichever task finds all done, under a `mkdir` lock).

**Single jobs**
- Request only the cores the code actually uses (`-pe omp N`, with `OMP_NUM_THREADS=$NSLOTS`). Ensure the job will not use more, as that will cause an error.
- If the run would need more than 12 hours, tell me before writing it. Suggest checkpointing it into restartable pieces (see Checkpoints), or note that I'd need to raise MAX_HRT after checking our buy-in group's time limits.
- A short single job (pilot, test) is fine occasionally.

**GPU jobs (array or single)**
- Request GPUs only when the code actually uses them, in whole GPUs: `-l gpus=N` with N ≤ 4 (MAX_GPUS). For arrays, keep `-tc` × GPUs per task ≤ 4.
- Each user gets at most 2 GPUs at once in the shared GPU queues (SHARED_GPUS; SCC quota `shared_gpu_queue_limits`). More start only when idle buy-in GPUs (`*-pub` queues) are free, so don't count on them:
  - Base EXPECT, EST and any work budget on ⌊2 / GPUs per task⌋ array tasks at a time. A `-tc` above that is fine, so extra tasks can use idle buy-in GPUs.
  - Prefer worker pools (`jobs/TEMPLATE_pool.sh`), so the result doesn't depend on how many tasks start; when CPUs can also do the work, add a CPU pool on the same units file.
  - A job needing more than 2 GPUs can only run on idle buy-in nodes; tell me before writing one.
- Add `-l gpu_c=X.Y`, the lowest compute capability the code supports, rather than `gpu_type`. Use `gpu_type` only if a specific model is required, and without a memory suffix (`A100`, not `A100-80G`). Add `-l gpu_memory=#G` only if the code needs that much GPU memory.
- Use at most 8 cores per GPU (`-pe omp N`).
- Never set or change `CUDA_VISIBLE_DEVICES`: the scheduler sets it, and code addresses its GPUs as devices 0..N-1.
- GPU jobs may wait longer in the queue. If the run time on a GPU is unknown, propose a short pilot first.
- For uv projects, CUDA wheels such as torch bring their own CUDA runtime. Load `module load cuda` only for nvcc or CUDA toolkit libraries. The kit's `jobs/gpu_test.sh` is a working example and GPU access test.

**Every script**
- Fill in the `# DESCRIPTION:` lines too. They're shown only on my job dashboard. Cover the purpose, the key parameters and what to look for in the results, one line per paragraph, no secrets.
- Fill in the `# SUMMARY:`, `# EST:` and `# EXPECT:` lines. `# EXPECT: H:MM:SS` is the expected total wall time (for arrays: first task start to last task end, including waves set by `-tc`); the polling loop uses it to decide when to start checking the queue. If you don't know the run time, propose a small pilot SCC job to estimate it first, using a conservative guess for the pilot's run time, or 3:00:00, if a guess cannot reasonably be made.
- Python jobs never use a local venv (local venvs are not uploaded). For uv projects, submit prepares the SCC env from `uv.lock` once per lockfile and passes it to the job as `SCC_ENV`; keep the template's `SCC_ENV` block, and have tasks call plain `python` (never `uv run`/`uv sync`, and don't build envs in jobs). Projects without `uv.lock` build one under `flock` from a requirements file as `jobs/fetch_test.sh` does.
- When the script is ready, run `bash tools/scc-preview jobs/NAME.sh` (local and read-only, no approval needed in WSL) and fix anything it reports. Then tell me its path and that it is ready to run.

**Uploads (keep REMOTE_DIR small)**
- Submitting mirrors the project to REMOTE_DIR, minus `.sccignore` and built-in rules (`.git`, Python envs, `.scc/`, `results/`, `logs/`, …). Uploads never delete anything on the SCC, so anything uploaded once stays there.
- Keep `.sccignore` current; you may read and edit it. List large or unneeded paths there: outputs, raw data, docs, figures, archives, anything no job reads. Use rsync patterns: `/name` for root-only, `dir/` for folders, `*`/`**`; no `!` lines. Tell me what you added.
- When writing a job (array or single), work out which files it reads. Inputs that `.sccignore` excludes go in `# SCC-INCLUDE: path …` lines in that job script (space-separated, relative to the project root); only those paths are uploaded in addition, for that job. Don't add includes for files that aren't ignored, never include `results/` or `logs/`, and never ignore code or config a job imports.
- In the preview, check the upload set's size and largest files; if something big and unneeded shows up, add it to `.sccignore`. If an input is very large and shared by many jobs, suggest I place it on the SCC once (e.g. under `/projectnb/yourproject/...`) and have jobs read it by absolute path instead.
- Results come back to `results/` and `logs/` when I run "SCC: fetch results", or automatically when the polling loop sees a job leave the queue; read them from there.
- Job status is recorded locally in `.scc/jobs.json`. Check it whenever useful, no approval needed: `python3 tools/scc_jobs.py status` (folder opened in WSL) or `python tools/scc_jobs.py status` (opened in Windows) prints it without contacting the SCC. You may also read `.scc/jobs.json` (including per-task states and `qacct` results: exit status, wall time, max memory), `.scc/dashboard.html`, `.scc/watch.log`, `.scc/submissions.log`, `logs/` and `results/` freely.
- Never run `tools/scc_jobs.py watch`, `start`, `update`, `acct`, `mark-fetched` or `cancel` (they call ssh or change the job record), and never use `wsl` to run anything this section forbids. Polling, fetching, submitting and cancelling jobs are mine. If a job looks obsolete, tell me its ID and I'll cancel it.
