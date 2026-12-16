# SCC Jobs

The VS Code front end of **scc-kit** (the `scc` command, installed in WSL on Windows, on Linux, or on a Mac as a preview). It shows the local job record (`.scc/jobs.json`) in the status bar, and runs `scc` for everything else: **SCC: New Job…**, **SCC: Submit Job Script** (Ctrl+Alt+S in `jobs/*.sh` and `jobs/*.py`, or the cloud button there), **Open Session**, **Refresh Queue**, **Fetch Results**, **Cancel Job…**, **Open/Show Settings**, **Set Up Project**, **Check Setup**. The same commands appear under **Tasks: Run Task → scc**; no `.vscode/tasks.json` is needed. The extension itself never writes the record or contacts the SCC.

On Windows it works in folders opened in Windows (it runs `scc` through `wsl.exe` and keeps WSL running while needed) or through WSL; on Linux and macOS it runs `scc` directly. On a Mac, **Ctrl+Alt+S** is Control+Option+S. It activates in projects with `scc.toml` or `[tool.scc]` in `pyproject.toml` (other Python projects get only **SCC: Set Up Project**; nothing else runs), not in Remote-SSH, Dev Container or Codespaces windows; in an old-style project (`tools/scc.conf`) it offers to migrate it with `scc init`. If `scc` can't be found, it offers to install it; `scc.cliPath` names it explicitly. The **Get started with SCC Jobs** walkthrough covers the setup.

## Status bar

The status bar shows the first state that applies:

| Shows | Meaning |
|---|---|
| `$(error) sweep 2 failed · Eqw` (red) | Tasks failed, and/or a job is in an error state in the queue (`Eqw`, shown next to any failures). Failures clear once you open the job list; an error state stays until the job is fixed or deleted. |
| `$(debug-pause) sweep 2 stopped · resubmit` (amber) | Tasks saved their work and stopped before the time limit (exit 3, `RESUME_EXIT`); resubmit the job to continue. Clears once you open the job list. |
| `$(lock) sweep 12/40 · log in` (amber) | Jobs are active, but the SCC session is closed, so polling and fetching are paused. |
| `$(server-process) sweep 12/40 · ~18m` | Running: tasks done out of total, and the estimated time left. Shows "overdue" after the expected end. |
| `$(clock) sweep queued` | Waiting in the queue. |
| `$(cloud-download) sweep done · fetching` | Finished; results are being fetched. Without a running watcher it reads `done · not fetched` (amber): start the watcher or run Fetch Results. |
| `$(pass) sweep 40 ok` | Finished and fetched. Clears once you open the job list. |
| `$(circle-slash) sweep cancelled` | Deleted with qdel (by **Cancel Job…**); shown as cancelled, not failed. |
| `$(server)` | Nothing to report. Click it for the job list and actions. |

With several jobs, the name becomes "N jobs" and the counts are summed. A trailing `$(debug-disconnect)` means jobs are active (or finished but not fetched yet) but the watcher isn't running, so nothing polls or fetches automatically.

**Hover** to see each job's progress bar, times, cores and GPUs, and its SUMMARY line, plus recent results, the watcher's next poll, and buttons for Jobs, Open session, Refresh and Dashboard.

**Click** to open the job list. Choose a job to open its log; for arrays you pick a task log, with failed tasks listed first, then stopped ones. The list also has these actions:
- Open session (password + Duo)
- Start watching jobs
- New job… (the wizard)
- Refresh queue (contacts the SCC)
- Open dashboard
- Job status
- Settings… (this project, or your defaults)

Each active job has a $(circle-slash) button to cancel it: a dialog shows what qdel stops, with **Delete job (qdel)** and **Keep job**. Failures and anything the extension couldn't run are logged in the **SCC Jobs** output channel.

## Notifications

The setting `scc.notifications` controls pop-ups:
- `all` (default): when a job's results are fetched, when tasks fail or a job hits an error state, and when the SCC session closes while jobs are active;
- `failures`: only failures, error states and a closed session;
- `off`: no pop-ups.

## Install and update

The extension comes with the `scc` command, at the same version:

```bash
scc extension install
```

Then reload open VS Code windows. After installing a newer release of the `scc` command, run it again (VS Code also offers to when the command is newer).

## Keys and safety

- **Ctrl+Alt+S** submits only from a job script or spec in `jobs/`. On keyboards where AltGr is Ctrl+Alt (German, Polish, …), rebind it in **Keyboard Shortcuts** (search "SCC: Submit"); there is no default key for Refresh Queue.
- The submit picker starts on **Don't submit** and shows the destination (`host:remote_dir`). Typing doesn't move it to **Submit**: pick with the arrow keys or the mouse. Submitting always needs that check and confirmation; a tasks.json `submit` task without them is refused. The cancel dialog's buttons are **Delete job (qdel)** and **Keep job**.
- `scc.cliPath` and `scc.installSource` can only be set in your user settings (not by a workspace), and apply in WSL windows too.
- On Windows, `wsl.exe` is started from `System32` by its full path, never from the project folder.

## About

An independent tool, not made or endorsed by Boston University or BU Research Computing Services. Source, issues and the MIT license: https://github.com/Keenan-Wood/scc-kit
