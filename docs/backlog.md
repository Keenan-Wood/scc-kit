# Backlog

Review findings left for later, by the release whose review raised them: what, where, and why it waits. Each commit's changes get an independent review before they are committed; bugs and risks are fixed then, and the nits not fixed are recorded here.

## 1.3.0

- **Commands that need no fetch also need rsync 3** (`src/scc_kit/cli.py`, `Project.engine`). `scc session`, `scc queue` and `scc cancel` refuse to run without rsync 3, even when nothing is waiting to be fetched: each may fetch finished jobs, and a refusal up front reads better than a failed fetch halfway. Kept; the CHANGELOG lists them. Revisit if a Mac user wants a session before installing Homebrew's rsync.
- **`scc doctor` doesn't show the OpenSSH version** (`src/scc_kit/doctor.py`). The port plan listed it for macOS's post-quantum notice (M-20); running `ssh -V` in doctor (and so in its tests) wasn't worth it while the README covers the notice. The tester's checklist asks for the notice instead.
- **Names that collide when case is ignored, and Unicode forms, are documented, not warned about** (M-15, M-16). A fetch could list each folder first and warn about `Run1.log` and `run1.log`; the preview could warn about non-ASCII names. Waiting for a Mac user to hit it.
- **The iCloud reminder for a `/restricted/` project in `~/Desktop` or `~/Documents` repeats on every command that reaches the SCC** (`src/scc_kit/cli.py`), with no way to say "iCloud is off here". As with the synced-folder warning; a setting to acknowledge it could come if Mac users find it noisy.
- **A watcher killed without its cleanup looks alive on the dashboard for up to about 8 minutes** (`scc-dashboard.html`, `watcherAlive`; `wsl --shutdown`, an out-of-memory kill). The page is rewritten only every 5 minutes, so it can't tell sooner; before, it said "not running" after 2 minutes, but also most of the time while the watcher ran. The extension's status bar reads the heartbeat itself and notices within 3 minutes.
- **A dashboard written by Windows Python** (`jobs.py dashboard`, for folders opened in Windows, run by hand) compares a Windows time with WSL's heartbeat. The extension always goes through WSL; no worse than before.
- **A migration doesn't say which settings it carried over** (`src/scc_kit/init.py`). `scc init` copies the old `scc.conf` values into your defaults where they're unset, so a `polling.queue_sec = 1800` from the old kit keeps polling a waiting job every 30 minutes without anyone seeing why. Listing the non-default values it carried over would make that visible. Not a bug; the polling text now shows the real intervals.
- **The awk unescaping test compares awk with a Python model of the bash replacements** (`tests/test_guard.py`), not with bash itself, and never feeds a raw newline (Claude Code's JSON has none). It now runs every awk installed (gawk, mawk, BWK on macOS).

## 1.2.1

- **`scc doctor` hints `dnf` on CentOS 7, which has only `yum`** (`src/scc_kit/doctor.py`, `MANAGERS["centos"]`). CentOS 7 reached its end of life in June 2024; CentOS Stream and the RHEL rebuilds use `dnf`. Fix if someone reports it: read `VERSION_ID` and use `yum` below 8.
- **A permission rule for the integration test** (`.claude/settings.json`). The guard lets `node vscode/test/run-local.js` through, but outside auto mode Claude Code's own permission rules still ask before it runs. An allow rule such as `Bash(node vscode/test/run-local.js:*)` would stop that; changing the project's permission rules is the maintainer's call, so it isn't added.
