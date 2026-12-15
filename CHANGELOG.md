# Changelog

## 1.0.1

Fixes from an independent code review: failures now show as failures, nothing is lost quietly, and the safety promises match what the code enforces.

- **Failures are no longer reported as success.**
  - A pool worker exits 1 when units failed out, or when its own units failed and none finished, so the task shows as failed, not ok; the log says "N unit(s) failed".
  - The array template and the `sum_test` and `fetch_test` examples exit 1 if a command failed and 3 if one stopped (they always exited 0).
  - An `h_rt` the check can't read is an error; `100::0` (100 hours, as SGE reads it) no longer slips past every time limit.
- **Nothing is lost quietly.**
  - A corrupt `.scc/jobs.json` is never replaced by an empty record: the last good copy (`jobs.json.bak`) is restored and the bad file kept aside, or nothing is written until you fix it.
  - Settings edits go through tomlkit (the kit's first dependency): `scc config set` no longer writes into a following `[[tool.uv.index]]` table, and `scc init` fills an empty `[tool.scc]` instead of adding a second one. Every edit is checked after writing.
  - Files are written through unique, fsynced temporary files; a symlinked settings file keeps its link.
  - `scc_pool.py release` refuses an empty or `..` key (an unset `$CASE` deleted every claim).
  - `scc_run.py` exits with `resume_exit` (it always used 3) and prints `SystemExit("message")`.
  - qstat and qacct times are read in the SCC's time zone (`scc_tz`, default America/New_York), not this computer's.
  - `scc new --dry-run` writes nothing, and a failed `scc new` no longer blocks running it again.
- **Uploads and remote commands.**
  - `remote_dir` must be a plain path (letters, digits, `. _ + - /`, no `..`), checked by the CLI and again by the engine before any ssh; the `qsub -v` list is quoted and rsync runs with `--protect-args`.
  - `fetch_dirs` and `job.modules` are checked too; a project's settings file that sets your host, project or limits is flagged on every command that reaches the SCC, and by `scc doctor`.
  - Only the top-level `results/` and `logs/` are kept back from uploads (a nested `src/pkg/results/` is code); the fetch folders are created at submit, and a missing one fetches as empty.
  - Many more credential files are never uploaded, matched in any case; uploads drop group and world write permission.
  - `scc config set host` refuses a host with no `Host` block.
- **Claude Code.**
  - `scc new` and `scc preview` now ask first (on a spec they run its Python), as do edits to `scc.toml`.
  - A guard hook, `.claude/hooks/scc-guard.sh`, blocks commands that reach the SCC however they're written (any path, `uv run`, `python -m scc_kit`, `wsl.exe -e`, `bash -c`); quoted text and here-documents pass.
  - Only `jobs/NAME.py` files are run as specs.
  - The README and `.claude/scc.md` say what this does and doesn't guarantee.
- **VS Code extension.**
  - The submit picker starts on **Don't submit** and shows the destination; the cancel dialog's buttons are **Delete job (qdel)** and **Keep job**.
  - Ctrl+Alt+S works only on `jobs/*.sh` and `jobs/*.py`; Ctrl+Alt+Q and the macOS binding are gone (AltGr layouts type through them).
  - `scc.cliPath` and `scc.installSource` are user settings only; the test hooks exist only in tests.
  - Tasks started from Run Task keep WSL running too; a Python project without `[tool.scc]` no longer starts WSL; profile banners no longer break Open Settings; a malformed record no longer freezes the status bar; CLI start-up failures say what went wrong; the extension never offers a downgrade.
- **Releases.** Installs are pinned to a release tag (`…/scc-kit@v1.0.1`), never the default branch; workflow actions are pinned to commit SHAs, with Dependabot. CI fails instead of skipping engine tests, and checks the job-side files' Python versions.

## 1.0.0

The kit becomes an installable package, `scc-kit`, with the `scc` command (installed in WSL with `uv tool install`) and the SCC Jobs VS Code extension bundled at the same version. It replaces `scc-install`, which copied the kit into every project.

- **Install and upgrade once per computer.**
  - `uv tool install` / `uv tool upgrade scc-kit` for the command; `scc extension install` for the extension.
  - Projects keep only their settings, `.sccignore`, `jobs/`, `.claude/scc.md` and Claude permissions.
- **Layered TOML configuration.**
  - Your defaults live in `~/.config/scc/config.toml`; project settings in `scc.toml` or `[tool.scc]` in `pyproject.toml`; `SCC_*` environment overrides on top.
  - `scc config` shows every value and where it comes from; `scc config set|edit|path` changes them.
  - Values are checked on every command.
- **`scc init`** sets up, upgrades and migrates projects: it moves the old kit files to `.scc/old-kit/`, removes the kit's tasks from `tasks.json`, and swaps the old Claude permissions for new ones.
- **Making jobs without an agent.** `scc new` covers:
  - a wizard;
  - Python job specs (`Job(...).map("file.py:function", ...)`) and shell-command specs;
  - flags;
  - pilots (`--pilot`, `--from-pilot`);
  - templates and examples.

  The job type, chunking, array size, `-tc`, h_rt, EXPECT and pool budgets follow the kit's rules. Calls run on the SCC through `scc_run.py`, which saves return values.
- **Kit files for jobs are uploaded at submit** to `remote_dir/.scc-kit/<version>/` and found through `$SCC_KIT`: `scc_pool.py`, `scc_run.py` and `scc-env`.
- **Claude Code:** the kit's rules move from CLAUDE.md to `.claude/scc.md`; CLAUDE.md keeps one sentence pointing to it.
- **The extension:**
  - provides the SCC tasks itself (task type `scc`);
  - adds commands with keybindings (Ctrl+Alt+S submit, Ctrl+Alt+Q queue) and a Submit button for job scripts;
  - adds Open/Show Settings, Set Up Project, Check Setup and New Job, a getting-started walkthrough, and an install prompt when `scc` is missing.
- **`.scc/status.txt`** holds the `scc status` text and is rewritten on every change.
- **`scc doctor`** checks the computer and the project.
- **BU's SCC rules, checked whatever the settings say:**
  - h_rt at most 720:00:00, and 48:00:00 for GPU jobs (`scc new` caps generated jobs there); a warning when h_rt is over 12:00:00 without `-l buyin`;
  - `-pe omp` with 1 to 28, 32 or 36 cores;
  - a `remote_dir` under `/restricted/` only through `scc4.bu.edu`;
  - credentials and keys (`.env`, `.ssh/`, `*.pem`, SSH keys, …) are never uploaded.
- **The SSH host isn't asked:** `scc init` uses the `Host scc` block (or another block pointing at an SCC login node, also through `Include`). A server name such as `scc1.bu.edu` (from `--host`, `scc config set`, an old setting) becomes its block's alias, and commands that connect check the block before anything runs.
- **Python envs that need compiling are built in a job, not on the login node.** Prebuilt wheels still install on the login node at submit (`uv sync --no-build`); a package that needs compiling (or a maturin/scikit-build/meson project) is built by a 4-core build job, and the submitted job waits for it (`-hold_jid`). Still one submit: the preview says which way it goes. A failed build holds the waiting job; submitting again retries.
- **`scc new --example net_test`** checks that a batch node can download packages (PyPI), Python (GitHub) and compile C.
- **What jobs used, and advice.** The `qacct` records the kit already fetches now keep CPU time, slots, resident and virtual peak memory, the queue and the wait to start, with plain reasons for failures. Finished jobs get a usage line and suggestions (h_rt, cores, memory) in `scc status`, `.scc/status.txt`, the dashboard and the finish notification. No extra SCC queries; own jobs only.
- **`scc cluster`: your real limits and the GPUs.** A snapshot of the quota rules that apply to you (`qconf -srqs`) and per-model GPU totals (`qgpus -v`), reduced on the login node so no other users' names, hostnames or group queues leave the SCC; refreshed at most daily when a session opens. The GPU check says which GPUs match a request and how many are free, and warns when none or only buy-in GPUs do; `scc doctor` compares your limits with the kit's settings.
- **Lighter polling:** a job waiting to start is checked every minute for its first 10 minutes, then every 5 minutes.
- **README:** data rules for the SCC, and where to get help from BU Research Computing.
- **Public, under the MIT license.** The README says the kit is independent of BU Research Computing, and where its own issues go; the wheel and the VSIX carry the license; tests run on GitHub for every push and pull request.

## 0.6 and earlier

Distributed as the `scc-vscode-kit` folder, installed per project by `scc-install`. The worker pool, the "stopped · resubmit" exit status, polling rates, cancel, task logging and the status bar extension date from these versions.
