# Changelog

## 1.3.1

A crash fix for single jobs, and calmer polling while your GPU share is in use.

- **Single jobs no longer stop with "could not choose cores".** Grid Engine sets `SGE_TASK_ID` to `undefined` in a single (non-array) job, and the core pinning that generated scripts run read it as a number. On a node that doesn't confine a job to its own cores, the job stopped within a second, before its command ran. A task ID that isn't a number now counts as task 1, in generated scripts, the pool template and the env build job. A single job's start line no longer prints "task undefined", and `results/.runs/` and pool claims record no task number for it rather than "undefined". **Regenerate single jobs** made by earlier versions (`scc new SPEC`): preview and submit now refuse a single-job script with the old pinning. A job made with `kind="array"` was never affected.
- **The watcher polls less while your GPU share is in use.** A GPU job waiting behind your own running GPU jobs (their GPUs in the shared queues and its own exceed `limits.shared_gpus`) is unlikely to start before one of them ends, so once the watcher has seen it in the queue, it no longer polls every few minutes for it: it polls at the long rate, and every 5 minutes from shortly before the running job's expected end. With the long poll off, it is still checked every 15 minutes. Buy-in jobs (`-l buyin` or `buyin=true`, now recorded), jobs asking for more GPUs than the share, and tasks outside the shared GPU queues aren't counted. Jobs recorded before 1.3.1 keep the old rates. The status bar's "next poll" follows the same rule.
- **CI:** the macOS jobs run one at a time. GitHub gives the repository about one Apple Silicon runner at once, and jobs queued beside it were cancelled unrun.

## 1.3.0

macOS, as a preview: the kit runs on a Mac with its own bash and tools, plus Homebrew's rsync. CI tests it on macOS 15 and 26 (Apple Silicon); validation on real Macs is under way (`docs/macos-testing.md`). On Windows (WSL) and Linux, the extension's install, `scc doctor`'s VS Code checks, the dashboard's watcher status and the polling text change (below).

- **Installing on a Mac:** Homebrew, `brew install rsync`, uv and the release wheel (README, Install, macOS). The walkthrough has a macOS step, and the extension's **Install the scc Command** types `brew install rsync` first (it says to install Homebrew if it isn't there).
- **`scc doctor` on macOS:** the platform ("macOS 26.1 arm64"), the bash the engine runs, the rsync the engine runs (now on every platform: version 3 or the fix), Homebrew hints, and a warning when VS Code's `code` command can't be found. `flock` is asked for only in WSL.
- **VS Code's `code` command** is found inside VS Code's app on macOS when it isn't on PATH (for `scc extension install`).
- **iCloud:** projects in iCloud Drive or in macOS's CloudStorage folders (OneDrive, Google Drive, Dropbox) count as cloud-synced; a `/restricted/` project in `~/Desktop` or `~/Documents` gets a warning to check iCloud's Desktop & Documents option.
- **Durable writes on macOS** flush the drive's cache too (`F_FULLFSYNC`).
- **The extension installs from an ordinary WSL terminal.** `scc init` and `scc extension install` gave Windows VS Code a `\\wsl.localhost\...` path, which its `code` command refuses from an ordinary WSL terminal (`ERR_UNC_HOST_NOT_ALLOWED`); it worked only from VS Code's own terminal. The extension is now copied to a private folder in Windows' `%TEMP%` and installed from there (the folder is removed afterwards). An install counts only if VS Code then lists the new version. A failed one gives VS Code's error and the manual route (`scc extension build`, **Install from VSIX…**), and `scc init` shows it as its last line (it still exits 0: the project is set up).
- **`scc doctor`:** an extension older than the kit is a problem (✗), not a warning: the old kit's has none of the new commands. A newer one is a warning, and `scc init` no longer downgrades it. The summary counts warnings ("all good" only without any). A new check names bindings in your VS Code `keybindings.json` that run the old kit's tasks: they stopped working with the migration and override the extension's Ctrl+Alt+S. `scc init`'s migration names them too; the kit never edits the file.
- **The dashboard no longer says "watcher not running" while the watcher runs.** The page is rewritten every 5 minutes (so a synced folder isn't re-synced every 30 s), but it judged the watcher by the heartbeat it was written with, which it took for dead after 2 minutes: for most of every 5 minutes it was wrong (since 1.1.0). It now checks that the heartbeat was fresh when the page was written, and that the page itself is current.
- **Polling text follows `polling.queue_sec`:** the "tracked job" message after a submit, the dashboard's footer and the README said "every minute … every 5 min after 10 min" whatever the setting was. After 10 minutes a waiting job is polled every 5 minutes, or every `queue_sec` if that is longer.
- **The engine and the Claude Code guard run on macOS's `/bin/bash` 3.2 and BSD tools,** and still the same under bash 5 and GNU tools:
  - no bash 4 syntax (case conversion, `mapfile`); possibly empty arrays written so `set -u` accepts them under bash 3.2;
  - `timeout`, `sha256sum` and `flock` used where they exist, with fallbacks: a watchdog for the session check (a live SSH session was closed by every command), `shasum -a 256` (the same env keys), a `mkdir` lock for the task log (a stale one, left by a killed task, is cleared after a minute);
  - local Python envs are found with `find -print`, not GNU's `-printf`. A failed search now says so instead of silently uploading the envs;
  - macOS's `.DS_Store`, `._*`, `.Spotlight-V100/`, `.Trashes/`, `.fseventsd/` and `.TemporaryItems/` are never uploaded;
  - the guard parses commands up to 24 KB in full under bash 3.2 (64 KB under bash 4 and later): bash 3.2 is slower, and the hook has 30 s.
- **rsync 3 or later is required, and the kit finds it** (`scc_kit/tools.py`): the new setting `tools.rsync` (or `SCC_TOOLS_RSYNC`), then `rsync` on PATH, then Homebrew's and MacPorts' folders. A macOS login shell puts Apple's rsync first; it rejects the uploads' `-s`. Without rsync 3, every command that runs rsync (preview, submit, session, queue, fetch, cancel) stops before contacting the SCC: "Apple's rsync can't do this: brew install rsync". `tools.rsync` is yours only: a project's settings file can't set it.
- **Tests:** a healthy and a hung SSH session (the watchdog), local envs and macOS metadata kept home, the env key equal to the lockfile's SHA-256, the rsync search and refusals. The `scc-env` tests run on Linux only: `scc-env` runs on the SCC.
- **CI:** the macOS job is required now; it reports its results as annotations (readable without a GitHub sign-in), probes macOS's own rsync (refused) and Homebrew's (found), and records the guard's time on long commands. A new job runs the VS Code integration test on macOS.
- **For testers:** `docs/macos-testing.md`, a checklist for a first sitting on a real Mac, and a matching issue template (**macOS validation**).
- **The guard reads long commands in time under bash 3.2:** there it undoes the command's JSON escapes with awk, which makes the same replacements in linear time (bash 3.2's `${s//a/b}` is quadratic: a 64 KB command took over 30 s on macOS, the hook's whole time).
- **Developing:** this repository's own hook (`.claude/hooks/dev-guard.sh`) runs the guard without prompts: its blocks stand, and what it would ask about is blocked too. For live testing, `.claude/full-guard` switches it to the full guard (CLAUDE.md).

## 1.2.1

Linux, documented; installs from the release wheel.

- **Linux is supported and documented.** It always worked (it is the WSL code path without the WSL parts, tested in CI); now the README, the walkthrough and `scc doctor` say so:
  - the README's install section has a part for Windows (WSL) and one for Linux, with each distribution's packages, which VS Code package to use (not the Flatpak), and what to do if VS Code can't find `scc`;
  - the walkthrough shows the install step for your platform;
  - notes on logging out and on Remote-SSH windows.
- **`scc doctor`** prints the platform ("WSL: Ubuntu 24.04", "Linux: Fedora Linux 43"), and gives install hints for apt, dnf, pacman and zypper. On macOS it says support is still in preparation.
- **Installs from the release wheel:** `uv tool install https://github.com/Keenan-Wood/scc-kit/releases/download/vX.Y.Z/scc_kit-X.Y.Z-py3-none-any.whl`. It needs no git, and it is the file the release workflow attests. The README, the walkthrough, `scc doctor` and the extension's **Install the scc Command** use it. Installs from git still work.
- **CI:** a macOS job (macOS 15 and the newest image, `macos-latest`; `/bin/bash` 3.2, Homebrew rsync), informational until macOS support lands in 1.3.0.
- **The Claude Code guard** asks about a command name made at run time even when its substitution holds a path: `"$(command -v ~/.local/bin/scc)" fetch`, `${SCC:-/usr/bin/scc} fetch` and `bash "$(ls …/scc-sub*)"` were let through, because the guard read the end of the path as the name. So were names made by a glob or a brace expansion (`~/.local/bin/sc? fetch`, `{ssh,scc} qstat`). `scc init` updates a project's copy.
- **Developing:** `node vscode/test/run-local.js` runs the VS Code integration test in the installed VS Code (the project's Claude Code guard lets it run without asking).

## 1.2.0

The rest of the second code review: the engine's edge cases, the job record and pools, a closer Claude Code guard, the extension, and CI hardening.

- **Any login shell.** Remote work that isn't one plain command goes to `bash -s` on standard input, and the env setup uses `env VAR=value`, so a tcsh or zsh login shell on the SCC no longer breaks env setup or the accounting records. `scc doctor` shows the login shell.
- **Checks before submitting.**
  - A tasks or units file is checked against the real upload set: a `.sccignore` rule for its folder (`/data/`) is caught too.
  - `TASKS=${TASKS:-…}` and other values with a variable get a warning, not a refusal.
  - `-t N` is accepted; `-t 1-10:0`, `-t 08-09`, `-tc 08` and an overflowing h_rt are read correctly or refused.
  - `module load a && module load b` gives both modules to the env build.
  - A script's own `#$ -hold_jid` is kept when the kit adds the env build's.
  - SCC-INCLUDE previews report rsync errors; only the tasks or units file the script reads is checked for CRLF.
- **Python envs on the SCC.**
  - Jobs moved to a new build keep their other holds.
  - A failed build of an older lockfile that jobs still wait for is reported at the next submit, or cleaned up when nothing waits.
  - uv's cache is pruned after an env is removed, so the space comes back; the env lock waits at most 15 minutes.
- **Fetching.** Jobs submitted before `remote_dir` changed are fetched from where they ran. Once per kit version, the submit looks for credential files an older version uploaded to `remote_dir`, and lists them.
- **Pools.** Only the worker whose attempt failed a unit out exits 1, so one bad unit reads as one failed task. Workers stop re-checking units they've seen finished. Core pinning treats nearly idle cores alike, so tasks that start together spread out.
- **Jobs.** Single and array jobs (generated, and the templates) export `SCC_DEADLINE` (h_rt less a margin), as pool units had: the checkpoint advice works in every job. Specs take `gpu_type=`.
- **The job record.** New files follow the umask; archived jobs are listed once; the task log rotates to `tasks.log.1` instead of losing lines.
- **Claude Code.**
  - The guard reads redirections, and the command strings of `watch`, `flock`, `script -c` and `cmd /c`; it allows `jobs cancel --check`, `git log --grep=sshCommand` and `cat < scc-submit`; its parse time grows linearly (52 KB in under 3 s).
  - The PowerShell tool is checked too (matcher `Bash|PowerShell`).
  - `scc init` refuses a `.claude/settings.json` it can't merge, before writing anything; removes only rules it added (listed in `.claude/.scc-kit.json`); backs up files it removes; writes rules in the `Bash(cmd *)` form.
  - `/restricted/` read denials follow `fetch_dirs`, are written from the project root (`Read(/results/**)`), and switch on or off at once with `scc config set remote_dir`.
  - `scc doctor` checks the rules, the guard's registration and file, `disableAllHooks`, and warns when a `/restricted/` project is in a cloud-synced folder (so do preview and submit).
  - The skill: its rule no longer depends on the hook; restricted data reads are worded for what is actually denied.
- **VS Code extension.**
  - An unreadable job record shows a warning (with the last state read) instead of "no tracked jobs".
  - Finished jobs whose fetch keeps failing show "not fetched · retrying"; with the session closed, you are asked to log in.
  - A record change during a load is no longer missed; a folder added or removed later starts or stops the status bar cleanly, and tasks follow it.
  - The submit picker is offered only for the check that just ran, for the same script; the watcher's heartbeat is judged by this computer's clock.
  - Failures of background starts and tasks are logged; the CLI prompts have Retry and Show Log, and per-reason "Don't Show Again"; the update prompt can be dismissed per version and shows progress.
  - Settings open by their Windows path from the CLI (no guessed WSL distro); "set up project" is offered only in Python projects.
- **CI and releases.**
  - The release workflow tests and builds with a read-only token in one job; a second job attests the files (`gh attestation verify`) and publishes the release with its files attached.
  - `uv.lock` is committed and the CI tools pinned; Dependabot also updates `uv.lock`, with a week's cooldown.
  - New checks: mypy, `tsc --checkJs` for the extension, shellcheck at every level, zizmor; the integration test drives the real submit picker.
  - PEP 639 licence metadata.

## 1.1.1

Fixes from the second code review: the High findings, a guard that fails closed, and small fixes.

- **Projects with many files can be checked and submitted.** With more than about 900 files, `scc preview` and `scc submit` stopped after listing the largest files (exit 141, no message): a `sort | head` pipeline died of SIGPIPE under `pipefail`.
- **Python env builds that failed.**
  - When the failed build job was deleted (`qdel`, `scc cancel`, cleaned up), every later submit with that lockfile failed with "python env setup failed"; it now builds again.
  - When the retry failed too (offline login node, a rejected `qsub`), the failed build job and the jobs waiting on it were forgotten; the next submit now still retires it and moves them.
  - A rejected build job submission shows qsub's message.
- **Job IDs are digits only.** An entry in `.scc/jobs.json` whose key isn't a job ID could have run a command on the SCC login node at the next poll; such entries are dropped, `register` refuses them, and the engine checks the IDs before any remote command.
- **Submitting.**
  - An unreadable job record stops a submit (and the VS Code check) before anything is uploaded, instead of submitting a job that can't be tracked.
  - `scc submit --yes` goes only with a fresh check of the same, unchanged script (`--precheck`, as VS Code runs it): a tasks.json `submit` entry can no longer skip the check and the confirmation. Paths with spaces compare correctly.
  - A failing `qsub` says so ("qsub failed …; job not submitted"); an env build job submitted for it stays tracked.
- **Fetching.**
  - `scc session` carries on after a failed fetch and restarts the watcher for the jobs still running.
  - Files that vanish while copying (a running pool's claims) no longer make a fetch count as failed.
  - The watcher doesn't retry fetches while the SSH session is closed (each try would have been a login attempt nobody can answer); it waits for `scc session`, and backs off up to an hour after failures.
- **Credentials.** Credential files are kept back in any folder (`app/.streamlit/secrets.toml`, `sub/.config/gcloud/…`), and the list adds `.npmrc`, `.yarnrc.yml`, `pip.conf`, `.pip/`, `.condarc`, `.databrickscfg`, `.azure/`, `.terraformrc`, `*.tfvars`, `.cache/huggingface/`, `.htpasswd` and `*.env`.
- **Claude Code guard.**
  - Line continuations (`scc \⏎ submit`), comments with an apostrophe (`# Let's …`), uv's own options (`uv --project p run scc …`, `uv run -m scc_kit`), wrapper options with values (`env -u X ssh`), shells reading a here-document and `(( a << b ))` no longer get past it.
  - When it can't tell (a command name made at run time, a command string for `watch`, `tmux`, `cmd.exe` or `powershell`, an unclosed quote, such a name as a bare argument), it asks you instead of allowing.
  - It fails closed: unreadable input is blocked, and `scc init` registers it with `"onFailure": "block"` and a 30 s timeout (Claude Code 2.1.295 or later), upgrading the entry in existing projects.
  - Long commands (here-documents of tens of KB) are checked in well under a second instead of a minute.
  - `scc init`, `scc extension` and `scc config set` get their own reason; messages point to the skill, not the removed `.claude/scc.md`.
  - New ask rules: edits to `.scc/`, `.claude/` and `.sccignore`; `Edit(/scc.toml)` replaces the `Write(scc.toml)` rule, which never matched. `uv run scc` and `uv run -m scc_kit` are denied.
- **VS Code extension.**
  - **Open log** no longer opens an older run's log for a resubmitted job.
  - `scc.cliPath` and `scc.installSource` now apply in WSL windows too (application scope).
  - `wsl.exe` is started by its full path, never from the project folder.
  - Typing while the submit picker appears can't select **Submit**.
  - Ctrl+Alt+S is limited to a folder named exactly `jobs`.
- **Smaller fixes.**
  - `resume_exit` accepts only 0 (off) or 3–125; with 0, `Stop()` is a failure, and the generated loops don't count successes as stopped.
  - `host` must be an SSH alias (never an ssh option).
  - `-t 1-10:0` no longer divides by zero in the job record.
  - The skill no longer suggests `gpu_type` in specs (hand-written scripts only).
  - CI actions run on Node 24 (checkout 7, setup-node 7, setup-uv 10, action-gh-release 3).

## 1.1.0

The rest of the code review's fixes, and a Claude Code skill for writing jobs.

- **Claude Code skill `scc-jobs`.** `scc init` installs `.claude/skills/scc-jobs/`, replacing `.claude/scc.md`: a short workflow (spec, `scc new`, `scc preview`, hand-over) that loads when the task calls for it or Claude works on files in `jobs/`, with reference files read only when needed (rules, GPUs, pools and checkpoints, data and uploads, status and sizing) and three example specs. You can start it yourself: `/scc-jobs sweep run_case over phi and 10 seeds`. It reads your limits with `scc config`, so it never goes stale. The safety rules stay always on: the CLAUDE.md sentence, the permissions and the guard hook.
- **Guard hook:** here-documents, `$(...)` inside quotes and `bash -n` are read correctly, so harmless commands aren't blocked.
- **Python envs on the SCC.**
  - An env is never pruned while a queued or running job may need it: a submit counts as use, and none goes sooner than `limits.max_hrt` plus a week; `env_prune_days = 0` means never.
  - A busy scheduler no longer makes a running build look finished; jobs waiting on a failed build move to the new one instead of starting on a missing env.
  - The build prediction checks wheels against the Python in `.python-version`; `module load x # comment` works.
- **Checks before submitting.**
  - An array whose `-t` × `CHUNK` misses lines of its tasks file is refused; a tasks or units file that `.sccignore` keeps back is refused.
  - A script changed after its check (picker still open) is refused; the picker's check is used once.
  - A warning when this project still has jobs queued or running: their unstarted tasks will run what this upload brings.
  - rsync errors in the upload preview (a broken `.sccignore`) stop the check instead of showing a too-small upload.
  - GPU jobs with `-l buyin` may ask for more than 48 hours (a warning, not an error).
- **The job record and pools.**
  - Return values are saved per call, named by a hash of the target and arguments, with the arguments, job and task IDs and time: an edited spec never mixes up old results.
  - A missing accounting record is asked for again at the next checks before "no accounting record".
  - `--from-pilot` replaces or removes `max_minutes` too.
  - Pool claims are owned by an exclusive `owner.json`, safe against NFS retransmissions; one listing of the claims folder per pass.
  - Jobs finished more than 30 days ago move to `.scc/jobs-archive.jsonl`; the dashboard and status file are rewritten only when something changed (or every 5 minutes), not every 30 s.
  - A job submitted while the watcher was stopping is no longer left unwatched.
- **SSH and the SCC.**
  - `~/.ssh/config` is read properly (`Keyword=value`, quotes, options from `Host *`), and `ssh -G` gives the effective settings when available.
  - Login-profile output on the SCC no longer breaks the cluster snapshot.
  - Tasks are pinned to the cores the scheduler gave the job, or to the node's idlest cores, instead of fixed offsets that piled jobs onto the same cores; `net_test` reports which applies.
  - `scc doctor` lists the SCC rules the kit applies, with BU's pages and the date they were checked (720 h for any OMP job, 48 h for GPU jobs, buy-in 12 h, the reapers).
- **Confidential data.** With `remote_dir` under `/restricted/`, Claude Code is denied reading `results/` and `logs/`.
- **`scc new`.** Ranges can be written `0..9` (both ends); command jobs default to their script's name.
- **VS Code extension.**
  - Finished but unfetched jobs keep the watcher going; without one the bar says "done · not fetched".
  - Error states show next to failures; job names can't render as icons; dates follow your locale.
  - Nothing runs in Remote-SSH, Dev Container or Codespaces windows; settings are re-read only while jobs need watching; a workspace folder added later is picked up; overlapping reloads and a deleted record are handled; failures are logged in the SCC Jobs output channel; prompts can be silenced.
- **Engineering.** CI runs ruff, shellcheck and actionlint, the tests on Python 3.11 and 3.13, the Windows read-only commands, a contract test between the extension and the CLI, and the VS Code integration test under a virtual display. Releases carry `SHA256SUMS`. Small helpers live in one module (`_common.py`).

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
