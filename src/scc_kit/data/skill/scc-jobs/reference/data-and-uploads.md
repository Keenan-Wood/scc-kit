# Data, uploads and Python on the SCC

## Data (BU rules)
- Only Public and Internal data may go to `/projectnb` or `/project`. Confidential data only under `/restricted/`, through `scc4.bu.edu`. Restricted Use data (e.g. HIPAA, identifiable health information) never goes to the SCC.
- Before a job reads data whose classification you don't know (patient, human-subjects, licensed or third-party data), ask the user rather than uploading it; keep such data out of the upload with `.sccignore`.
- In a project whose `remote_dir` is under `/restricted/`, results and logs may hold Confidential data: don't read them, by any means: file tools and simple shell reads (`cat`, `head`) of the fetched folders are denied there, and running scripts or searches that read them is just as off limits. Ask the user for the numbers you need.
- Never put credentials, tokens or keys in jobs, arguments or uploaded files. The kit refuses to upload common credential files (`.env`, keys, cloud and tool credentials, shell histories), whatever their case.

## Uploads (keep `remote_dir` small)
- Submitting mirrors the project to `remote_dir`, minus `.sccignore` and the built-in rules: `.git`, Python environments, `.scc/`, `.claude/`, the top-level `results/` and `logs/`, credentials. Uploads never delete anything on the SCC.
- Keep `.sccignore` current (you may edit it): outputs, raw data, docs, figures, archives, anything no job reads. rsync patterns: `/name` matches at the root only, `dir/` matches folders, `*` and `**` work; no `!` lines. Tell the user what you added.
- Inputs that `.sccignore` excludes go in `# SCC-INCLUDE: path …` lines of the job (spec: `includes=[...]`). Never include `results/` or `logs/`, and never ignore code or config a job imports.
- In the preview, check the upload size and the largest files. Suggest placing very large shared inputs on the SCC once (under `/projectnb/...`) and reading them by absolute path.
- `remote_dir` is one mirror: a job still in the queue runs whatever is there when it starts, so editing code or task files and submitting again changes queued work too.
- Results come back to `results/` and `logs/` when the user fetches, or automatically when the watcher sees a job leave the queue.

## Python on the SCC
- Jobs never use a local venv. For uv projects, submitting prepares the SCC env from `uv.lock` once per lockfile and passes it as `SCC_ENV`: keep the `SCC_ENV` block and call plain `python` or `python3` (never `uv run` or `uv sync` in a job).
- Prebuilt packages install on the login node; anything that compiles is built by a build job the job waits for (the preview says which). Never build or compile on the login node yourself. Add the job's `module load` lines for libraries its packages compile against.
- Without `uv.lock`, build an environment under `flock` from a requirements file, as `scc new --example fetch_test` does.
