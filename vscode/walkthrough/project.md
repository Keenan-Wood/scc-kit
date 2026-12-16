# Set up this project

**Set Up Project** runs `scc init`. It asks:

- the first time on this computer: your lab's SCC project, saved as your default for every project (the SSH host is your `Host scc` block, found by itself);
- for this project: the folder on the SCC (`remote_dir`) and a default job name.

It writes `scc.toml` (or `[tool.scc]` in `pyproject.toml`) and `.sccignore` (paths never uploaded). For Claude Code it adds the `scc-jobs` skill (`.claude/skills/scc-jobs/`), a guard hook and permission rules, and one line in `CLAUDE.md`. Start Claude Code in the project folder, so these apply.

Change settings any time with **SCC: Open Settings**; **SCC: Show Settings** lists every value and where it comes from.
