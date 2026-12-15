# Changelog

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
