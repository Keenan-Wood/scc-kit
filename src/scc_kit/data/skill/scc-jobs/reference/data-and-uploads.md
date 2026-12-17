# Data, uploads and Python on the SCC

## Data (BU rules)
- Only Public and Internal data may go to the project spaces (`/projectnb`, `/project`, ...) or a home directory. Confidential data only under `/restricted/` (which `pquota` lists as `/rproject...`), through `scc4.bu.edu`. Restricted Use data (e.g. HIPAA, identifiable health information) never goes to the SCC.
- Before a job reads data whose classification you don't know (patient, human-subjects, licensed or third-party data), ask the user rather than uploading it; keep such data out of the upload with `.sccignore`.
- In a project whose `remote_dir` is in a restricted space (`/restricted/`, `/rproject...`), results and logs may hold Confidential data: don't read them, by any means: file tools and simple shell reads (`cat`, `head`) of the fetched folders are denied there, and running scripts or searches that read them is just as off limits. Ask the user for the numbers you need.
- Never put credentials, tokens or keys in jobs, arguments or uploaded files. The kit refuses to upload common credential files (`.env`, keys, cloud and tool credentials, shell histories), whatever their case.

## Uploads (keep `remote_dir` small)
- Submitting mirrors the project to `remote_dir`, minus `.sccignore` and the built-in rules: `.git`, Python environments, `.scc/`, `.claude/`, the top-level `results/` and `logs/`, credentials. Uploads never delete anything on the SCC.
- Keep `.sccignore` current (you may edit it): outputs, raw data, docs, figures, archives, anything no job reads. rsync patterns: `/name` matches at the root only, `dir/` matches folders, `*` and `**` work; no `!` lines. Tell the user what you added.
- Inputs that `.sccignore` excludes go in `# SCC-INCLUDE: path …` lines of the job (spec: `includes=[...]`). Never include `results/` or `logs/`, and never ignore code or config a job imports.
- In the preview, check the upload size and the largest files. Suggest placing very large shared inputs on the SCC once (under `/projectnb/...`) and reading them by absolute path.
- `remote_dir` is one mirror: a job still in the queue runs whatever is there when it starts, so editing code or task files and submitting again changes queued work too.
- Results come back to `results/` and `logs/` when the user fetches, or automatically when the watcher sees a job leave the queue.

## Results (keep them small)
Space on the SCC is a quota shared by the lab (`/projectnb/LAB`: often 1 TB or less; a home directory: 10 GB), and fetching copies every result to the user's computer too.
- Design the job to keep only what the user will use: final values, summaries, the arrays they will plot or analyse. Not per-step dumps, intermediate states, copies of inputs, or checkpoints once a run has finished (delete them at the end of a successful run; scratch files go in `$TMPDIR`, on the node).
- Use compact formats: binary and compressed (`np.savez_compressed`, Parquet, HDF5 with compression, `.csv.gz`) rather than large text files; `float32` where that precision is enough. Write one file per call or task rather than many small ones: the quota counts files too.
- Estimate the total the job leaves on the SCC (size per call × calls, plus logs), round up, and give it as `results="2G"` in the spec or `# SCC-RESULTS: 2G` in a hand-written script. Tell the user the estimate when you hand the job over.
- Before the user confirms a submit, the kit compares the upload and this estimate with `remote_dir`'s free quota (`pquota`, or `quota -s` in a home directory) and warns if they may not fit. A preview saying "no size estimate" means the line is missing.
- If the results would be large, say so and suggest a smaller design (fewer saved steps, reduced precision, aggregated outputs) before the user submits.

## Python on the SCC
- Jobs never use a local venv. For uv projects, submitting prepares the SCC env from `uv.lock` once per lockfile and passes it as `SCC_ENV`: keep the `SCC_ENV` block and call plain `python` or `python3` (never `uv run` or `uv sync` in a job).
- Prebuilt packages install on the login node; anything that compiles is built by a build job the job waits for (the preview says which). Never build or compile on the login node yourself. Add the job's `module load` lines for libraries its packages compile against.
- Without `uv.lock`, build an environment under `flock` from a requirements file, as `scc new --example fetch_test` does.
