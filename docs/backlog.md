# Backlog

Review findings left for later, by the release whose review raised them: what, where, and why it waits. Each commit's changes get an independent review before they are committed; bugs and risks are fixed then, and the nits not fixed are recorded here.

## 1.3.0

- **Commands that need no fetch also need rsync 3** (`src/scc_kit/cli.py`, `Project.engine`). `scc session`, `scc queue` and `scc cancel` refuse to run without rsync 3, even when nothing is waiting to be fetched: each may fetch finished jobs, and a refusal up front reads better than a failed fetch halfway. Kept; the CHANGELOG lists them. Revisit if a Mac user wants a session before installing Homebrew's rsync.
- **`scc doctor` still says "rsync found" for Apple's rsync, and asks for `flock`, which now has a fallback** (`src/scc_kit/doctor.py`). Fixed with doctor's macOS support (1.3.0, Phase C): the rsync line comes from `tools.find_rsync`, and `flock` is needed only in WSL.

## 1.2.1

- **`scc doctor` hints `dnf` on CentOS 7, which has only `yum`** (`src/scc_kit/doctor.py`, `MANAGERS["centos"]`). CentOS 7 reached its end of life in June 2024; CentOS Stream and the RHEL rebuilds use `dnf`. Fix if someone reports it: read `VERSION_ID` and use `yum` below 8.
- **A permission rule for the integration test** (`.claude/settings.json`). The guard lets `node vscode/test/run-local.js` through, but outside auto mode Claude Code's own permission rules still ask before it runs. An allow rule such as `Bash(node vscode/test/run-local.js:*)` would stop that; changing the project's permission rules is the maintainer's call, so it isn't added.
