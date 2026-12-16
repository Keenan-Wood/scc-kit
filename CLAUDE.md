# scc-kit (development)

This repo is the `scc-kit` package (the `scc` command) and the SCC Jobs VS Code extension. The README covers users; this file covers working on the kit.

## Safety
- Never run ssh, scp, sftp, rsync to a remote, qsub or qdel, and never run the `scc` commands that contact the SCC or change a job record (`submit`, `session`, `queue`, `fetch`, `cancel`, `watch`, `keepalive`, `cluster`, `task` with any of these). Not through `python -m scc_kit`, `uvx` or `wsl` either. Real submits are mine.
- Tests use scratch projects and a stub `scc` (`vscode/test/stub-scc`); keep it that way. Tests that capture remote commands stub `ssh` and `rsync` on PATH (`tests/test_remote_commands.py`) and point the Host at 192.0.2.1.
- `.claude/settings.json` runs the guard hook (`src/scc_kit/data/templates/scc-guard.sh`) on every Bash command here too. If it blocks something harmless, fix the hook (with a test in `tests/test_guard.py`), don't route around it.
- Don't write to the real `~/.config/scc/config.toml` in tests: set `SCC_USER_CONFIG` (and `XDG_CACHE_HOME`) to scratch paths.

## Layout
- `src/scc_kit/`:
  - `cli.py`: the `scc` command;
  - `config.py`: layered TOML settings;
  - `init.py`: `scc init` and migrating old projects;
  - `jobgen.py`: `Job` specs, planning by the rules, rendering, pilots, the wizard;
  - `scc_info.py`: runs on the SCC login node (piped over ssh by `scc cluster`); reduces `qconf -srqs` and `qgpus -v` there to your own limits and per-model GPU totals. Python 3.6 syntax, stdlib only. `cluster.py` keeps the snapshot locally and uses it;
  - `envplan.py`: predicts from `uv.lock` whether the SCC env installs on the login node or needs the build job (`scc-env`);
  - `newjob.py`: `scc new`;
  - `jobs.py`: the job record and watcher;
  - `pool.py` and `run.py`: uploaded to jobs as `scc_pool.py` and `scc_run.py`; stdlib only, Python 3.8 syntax, no relative imports;
  - `_io.py`: `atomic_write` for the local side (unique temp file, fsync, symlinks kept); `_common.py`: `hrt_seconds`, `hms`, `OMP_CORES`, `JOB_NAME`, `in_wsl` (job-side files keep their own copies);
  - `doctor.py`, `vsix.py`.
- `src/scc_kit/data/engine/`: the bash engine (scc-submit, scc-lib.sh, scc-preview, scc-task, scc-env) and the dashboard template. The CLI passes settings to it as environment variables (`Config.engine_env`, plus `SCC_ROOT`, `SCC_ENGINE`, `SCC_PY`, `SCC_KIT_VERSION`, `SCC_KIT_STAGE`).
- `src/scc_kit/data/skill/scc-jobs/`: the Claude Code skill `scc init` installs into projects (`init.write_skill`; only `@@VERSION@@` is filled in; `tests/test_skill.py` checks its frontmatter, links and examples). `src/scc_kit/data/templates/scc-guard.sh`: the PreToolUse hook `scc init` writes to `.claude/hooks/` and registers through `claude-settings.json`.
- `vscode/`: the extension, plain JavaScript with `@ts-check` and no build step. `hatch_build.py` zips it into the wheel with the package's version.
- `legacy/`: the old scc-vscode-kit layout, kept for reference only (git-ignored).

## Checks before calling a change done
- `uv run --group dev python -m pytest -q` in WSL (as CI does; plain `PYTHONPATH=src` lacks tomlkit), and `uv run --group dev mypy`. `uv.lock` is committed: keep it, and change it only with `uv lock`. The tests that need bash, rsync or fcntl are skipped on Windows.
- `uvx ruff check src tests`; shellcheck (every level: give a reviewed exception its own `# shellcheck disable=... # reason`), actionlint and zizmor as in `.github/workflows/test.yml`.
- `node vscode/test/model.test.js`; `tsc -p vscode/jsconfig.json` (install TypeScript and the types as the test workflow does); the VS Code integration test after extension changes: `node vscode/test/run-local.js <new scratch folder>` (the installed VS Code; the guard lets it through, and `tests/test_guard.py` keeps it so). Run it as that one command: a script path built at run time (`bash "$(wslpath …)"`) makes the guard ask, rightly. Details in the header of `vscode/test/integration.js`.
- Keep files LF; the version lives only in `src/scc_kit/__init__.py`.
