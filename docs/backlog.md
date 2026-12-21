# Backlog

Review findings left for later, by the release whose review raised them: what, where, and why it waits. Each commit's changes get an independent review before they are committed; bugs and risks are fixed then, and the nits not fixed are recorded here.

## 1.3.4

From a review of 21 December, for jobs that serve a model: a language model served inside a GPU job and used by the job's own units (planned for a literature-review pipeline; the details are in a handoff outside this repository). Two of its findings are fixed in 1.3.4 (CHANGELOG): a script's own `-v` settings reach qsub, and a GPU job's peak memory is its largest process's. Nothing here was seen on a real job yet.

- **To confirm on the SCC:**
  - how far `vmem` sits above `rss` for a GPU job: compare them in the record of a `gpu_test` run;
  - whether qsub's command-line `-v` replaced a script's own before 1.3.4 (as it did `-hold_jid`, E2-10): a job that prints `$COMPUTE_MODE` and `nvidia-smi --query-gpu=compute_mode --format=csv`.
- **A GPU job's `rss` is its largest process only** (`jobs.py`, `usage`): a server of several processes (vLLM) uses more. A log the job writes itself (below) would give the total.
- **Jobs recorded before 1.3.4 keep their stored figures** (`jobs.py` stores `usage` and `advice` when a job finishes): a GPU job of 1.3.3 keeps its virtual peak in `scc status`, and on the dashboard until it drops off after 3 days (its task table keeps the virtual size too, so the card agrees with itself). Recomputing usage that lacks `mem_peak` would update them; not worth it for a few days' jobs.
- **The credential check on `-v` names goes by words in the name** (`scc-lib.sh`, `prepare_job`: `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PASSWD`, `CREDENTIAL`, in any case). A harmless `MONKEY` is refused, and a key under another name (`HF_AUTH`) passes: a rail against the obvious case.
- **The check can't see the nodes' main memory** (`scc_info.py`, `cluster.py`).
  - The snapshot holds the quota rules and `qgpus -v`, not the nodes' memory. So a `mem_per_core` that no node matching the GPU request offers isn't caught, and the job waits (or qsub refuses it).
  - The check doesn't show a job's share of memory either: cores × `mem_per_core`, or × 4 GB, BU's default. For a GPU job at the kit's 8 cores per GPU, that default is 32 GB.
  - **Possible addition:** `scc_info.py` reads `qhost` and reports, per GPU model, the lowest and highest memory per core of its nodes, without hostnames. The check then shows the share, and warns when no matching node offers it.
  - BU's Technical Summary, which lists node memory, now loads its table by script (`rcs.bu.edu/tech-summary/`), so the README can't simply cite the numbers.
- **Nothing in the README or the skill covers how a GPU job gets main memory** (`README.md`, GPU jobs; `reference/gpu.md`, `rules.md`). What's missing:
  - it comes with the cores;
  - BU checks it only when it places the job, and no reaper stops a job for it;
  - BU says jobs over 64 GB request a whole node, which on a GPU node holds its other GPUs (whether the rule applies there is a question for RCS);
  - the assigned GPU's memory is all the job's own (exclusive mode; `gpu_memory` is a minimum).
- **Additions the same review suggests, not started:**
  - **Serving a model in a job:** a skill reference (`reference/serving.md`, say) and an example (`scc new --example llm_serve`, with a small model). The pool does all of this today with a few script lines; what's missing is the pattern, written down:
    - start the server in the pool script after the GPU preflight, pinned with `taskset -c "$CORES"`;
    - bind it to 127.0.0.1 on a free port (BU allows no internet servers on cluster nodes);
    - give it the key in a file only the user can read, never on the command line or in `-v` (other users on the node see command lines with `ps`; `qstat -j` shows `-v` values);
    - wait until it answers, and stop it on exit (`trap`);
    - use `--slots N` for N units at once against it.
  - **Model weights** (README, GPU jobs; the skill):
    - download them in a job, not on a login node (15 minutes of CPU);
    - put `HF_HOME` under `/projectnb`, outside `results/` and `logs/`, which fetches copy back, and never in `/dev/shm`;
    - set `HF_HUB_OFFLINE=1` once they're downloaded;
    - declare their size in the download job's `# SCC-RESULTS:` so the quota check counts them. The README could say "what the job leaves in the project space" rather than results and logs.
  - **A memory log in the job** (the pool worker, `scc_run.py` or the templates): the peak resident memory of each unit's process tree, in its `=== exit` line. The kit's advice could then use it for GPU jobs.

## 1.3.3

The guard was rewritten (`scc-guard.sh`): the 1.3.2 entries below that name its old functions (`named`, `reads_code`, `sub_scan`, `once`, `hard_text_q`, the second reading) are about code that is gone. What still holds is repeated here. The goal is now explicit: stop Claude's accidental use of an SCC command and its second, slightly different try, not a command built to hide what it runs.

- **Constructed forms are recorded, not followed** (`tests/test_guard_corpus.py`, `NOT_FOLLOWED`): their outcome is pinned, and a change gives a warning, not a failure. Among them: `$'\x73sh'`, `{s,}sh`, `case` inside `$( )`, quotes inside arithmetic, `coproc NAME { ssh …; }`, `cmd /c @ssh …`, a lone CR inside a `powershell -Command` string given from Bash, `$( )` inside a PowerShell `@"…"@` here-string (the here-string is read as an empty string), fish, csh, `flock`, `watch`, `nix-shell`, `strace`, `poetry run`, `conda run`.
- **The guard is about 545 lines, past the ~300 aimed for.** Most of the size is the awk lexer (about 130 lines), which is what makes it fast under bash 3.2; the reviews of the rewrite each added back a little (PowerShell's text, wrappers' long options, the installed kit).
- **Interpreters count as writers by their text** (`protect`): python, node, perl and ruby naming the kit or `.claude/settings*` are blocked when their words say `write`, `dump`, `remove`, `unlink`, `rename`, `rmtree`, `'w`, `"w`, `-i` or `-pi`: a read that says one of these is blocked, and a write that says none passes (`open(p, mode)` with the mode in a variable).
- **Not followed (the last reviews), as constructed:** `cat < <(echo ssh …) | bash` (the substitution's text isn't part of the pipe's); a `<#` or `#>` inside a PowerShell string, and `@'` at the end of an ordinary string (read as a block comment or a here-string); util-linux `script FILE -c CMD` (options after the file); `find .claude -name settings.local.json -delete` and `cp -t .claude/hooks g.sh`.
- **Strict mode asks about `~/.config` itself** (`ls -la ~/.config/`, `export XDG_CONFIG_HOME=$HOME/.config`), so that `rm -rf ~/.config` asks; in this repository that is a block.
- **PowerShell tool:** a quoted string alone at the start of a statement is read as a command (`'ssh'` on its own blocks; PowerShell would print it). `pwsh -Interactive "…"` takes the string for `-Interactive`'s value (the option list is by prefix).
- **Strict mode's settings check asks about reads** (`grep -rn GUARD_STRICT src/`, `cat ~/.config/scc/config.toml`), which this repository's dev guard turns into blocks: use the Read and Grep tools. It now also asks about `~/.config` itself (`rm -rf ~/.config`); `find ~ -name 'g*-s*' -delete` still gets past it.
- **`uv tool install` from a folder or wheel asks, in any project** (`uv tool install .`, `… dist/*.whl`): the guard can't tell whether it is the kit.
- **A program's name is taken from the last 400 characters of a path at most** (`base`): a longer path keeps its folders, so `/…400 characters…/ssh` isn't recognized. No real path is that long; the limit keeps a long first word from taking seconds.
- **BSD awk's `substr()` measures the whole text at each call** (macOS), so the lexer's character-by-character scans (`close_pair`, `close_dq`, `skip_doc`, `subs_in`) are quadratic in the text's length there. A `(` after a word scans at most 4 KB, and at most 16 such scans fail per text; the others run once per quote or substitution, and the macOS CI timing tests set the bounds (8,192 unclosed `a(` took 49 s before the limit, 2.7 s after).
- **bash 3.2's `${x//…}` is quadratic**, and it is still used on: cmd's command text (`^`, `\`), `wsl`'s arguments when re-quoted, here-strings and here-documents that a shell reads, and words naming `scc` or `.claude` (`kit_path`). Each runs only on those words; the macOS CI timing tests set the bounds.
- **The deny rules for the installed kit use the default places** (`claude-settings.json`: `~/.local/share/uv/tools/scc-kit/`, `~/.local/bin/scc`, `~/.vscode*/extensions/local.scc-status-*/`), written with `~` so a settings file shared through git names no one's home. A custom `UV_TOOL_DIR` or `XDG_DATA_HOME` isn't covered, by these rules or by the guard's path check. For a folder opened in Windows, `~` is Windows' home: the rules cover the extension there, not the uv tool folder in WSL (Claude Code's matching of `\\wsl.localhost\…` paths in rules is undocumented, so no such rule is written). The hash check catches a change in all of these cases.
- **The installed extension's files aren't hash-checked** (`integrity.py`): only the `.vsix` the wheel carries is. A changed `~/.vscode/extensions/local.scc-status-*/` shows only if `scc extension install` is run again. `.claude/.scc-kit.json` (the kit's record of the rules it added) isn't compared either.
- **`scc config set --user guard.strict false` in WSL, when the Windows profile can't be found, leaves the Windows copy** (`init.guard_copy`): it errs strict and says the profile couldn't be found; `scc doctor` can't see that copy either.

## 1.3.2

- **Known issue on macOS (tagged anyway, fixed in 1.3.3's guard rewrite):** the macOS CI of `d986bd0` failed two guard tests under `/bin/bash` 3.2.
  - A dense single command with no separators (`ls "$(pwd)" ` to 24 KB) takes 78–100 s, past the hook's 30 s: the 20 s stop is checked only between commands. Claude Code blocks a timed-out hook (`onFailure: block`), so nothing gets through, but it waits.
  - Past bash 3.2's 24 KB parse limit, the text check misses `GIT_SSH_COMMAND=`, `GIT_SSH=`, `RSYNC_RSH=` and `core.sshCommand`: a longer command that sets one is allowed.

  Both are tests the 1.3.3 guard must pass under bash 3.2.
- **The quota check counts the whole upload set** (`scc_kit/quota.py`, `report`), though rsync sends only what changed: a project already mirrored, close to its quota, gets a warning its next upload doesn't deserve. Exact would be a remote `du` of `remote_dir` (slow on GPFS) or an rsync dry run against the SCC (another ssh per submit). The warning says "up to" and "may"; it never blocks.
- **pquota's and quota -s's formats come from BU's documentation** (Storage Quotas page), not from the SCC itself. A row the parser can't read gives "not checked", never a wrong number; check against a real `pquota -u LAB` and `quota -s` once (the lab member's Mac checklist, or the user).
- **Whether pquota lists `/projectnb2` and `/projectnb3` spaces by those names is unknown**: if it doesn't, a `remote_dir` there says "not checked".
- **`/rproject*` as `remote_dir`:** BU's File System Structure page says the `/rproject/NAME` that `pquota` shows must be used as `/restricted/...`. Accepted at your request and treated as restricted; if such a path doesn't exist on the login node, submit fails at its `mkdir` with nothing uploaded.
- **The SCC Python env (`.envs/`) isn't in the estimate**: a new env can take a few GB once per lockfile.
- **A `remote_dir` that is a symlink into `/restricted/` on the SCC counts as unrestricted** (`config.is_restricted` reads the path, not the SCC's file system). Not detectable without an ssh at every command; the README's Data section asks for the `/restricted/` path itself.
- **Bare `/usr` is an allowed root** (`config.REMOTE_ROOTS`), as you asked, though BU's home directories are `/usr1`–`/usr4`: `/usr/local/x` passes the check, then fails at the SCC's `mkdir` (no permission), with nothing uploaded.
- **Reviews of 17 December (round 6), not changed:**
  - **Relaxed mode reads names in lower case inside quotes** (`named`, `scc-guard.sh`): `"$(command -v SSH)" h` and `eval 'SSH' h` ask in strict mode only. Lower case is what keeps prose ("the SSH setup") from asking; a capitalized name in quotes is a disguise, which relaxed mode leaves to Claude Code's rules, as it does `$'\x73sh'` and `bash -c "$(printf …)"`.
  - **PowerShell tool: quoted capital names** (`iex 'SSH h'`, `& '…\SSH.exe' h`) pass in both modes; `hard_text_q` matches other letter cases only where a command starts (as before, above).
  - **Strict mode's settings check asks about reads too** (`cat ~/.config/scc/config.toml`, `grep -n SCC_GUARD_STRICT`), which this repository's dev guard turns into blocks: use the Read and Grep tools there. And a project's `.claude/settings.json` `env` (`HOME`, `SCC_USER_CONFIG`) could point the guard elsewhere; a repository that can do that can also drop the hook from its settings, so the guard can't defend against it.
  - **Unquoted here-documents full of `$( )` are slower than in 1.3.1** (Git Bash: 25 KB with 700 substitutions 5 s, 1.3.1 0.2 s; 48 KB of nothing else 15 s). Realistic sizes take about a second; past 20 s the command is blocked "(too long)", never let through.
  - **doctor reports relaxed when your config.toml doesn't parse**, though the guard's own line reader may still find `guard.strict = true` there.
- **Reviews of 17 December (rounds 7–10): shell options are read strictly, with a few false prompts** (`scc-guard.sh`, the shell branch of `check_words`, `reads_code`). Four rounds of modelling each shell's options (bash's `-posix`, `-Oc VALUE`, zsh's `-O`, ksh's `-R FILE`, `+c`, `-n +o noexec`, `-s`) each found a new hole, so a shell given any option with a `c` now has every word that isn't an option read as a command (blocks and asks) up to the command, the first word that isn't maybe an option's value (an option with an `o`, `O`, `R` or `T`, or a long one but bash's flags); after it, the script's arguments count for their blocks and hard asks only (`sh -c '...' _ "$f"`); and an option with an `s` means it reads its input. What that costs:
  - a script's own arguments are read too when one of them looks like a `c` option: `bash run_tests.sh -c rsync` blocks (1.3.1 asked);
  - a pipe into a script asks when the piped text names an SCC command (`grep -r rsync . | bash count.sh`): without `-c`, the shell is taken to read its input (1.3.1 allowed);
  - `bash -n "$f"` asks in strict mode: `-n` is no longer trusted to run nothing (`+o noexec` undoes it);
  - an argument's run-time ask doesn't count (`bash -c 'eval "$2"' _ x "$CMD"` relies on the command's own ask about `eval`), and an argument naming an SCC command blocks even as data (`sh -c 'echo "$1"' _ ssh`);
  - an option that takes a value but has none of those letters makes the guard read its value as the command, and the command as an argument (soft asks lost; blocks kept); one with them but no value (bash's `-posix`) the other way round (an argument read as the command: a false ask);
  - a `-c` string reads the input if a command in it starts with a shell (`true; /bin/sh`, `env bash`, `sh.exe`) or names `/dev/stdin`; `source <(cat)` and the like aren't seen (1.3.1 saw none of these).

- **Relaxed mode (the default) lets through what names no SCC command** (`scc-guard.sh`, the last check before it answers). A deliberately disguised command passes to Claude Code's own permission rules: `echo submit | xargs scc`, `sc$(true)c submit`, `xargs -I preview scc preview`, `${X:-ssh} scc qstat`, `{s,}sh scc qstat`. The guard is a rail against Claude's mistakes, not against Claude working around it; strict mode asks about all of these.
- **"Only you" switches strict mode, as far as a guard rail goes** (`scc-guard.sh`, the settings check; `claude-settings.json`).
  - The deny rule `Edit(~/.config/scc/**)` covers Claude Code's home. For a folder opened in Windows, that is Windows' home, which holds the copy, not WSL's settings file (`\\wsl.localhost\…`).
  - In strict mode, a shell command that names the settings asks (also with globs, quotes or backslashes: `~/.c*/scc`, `.config/s?c`), but one that never names them can still remove them: `rm -rf ~/.config`, `cd ~/.config && cd scc && rm g*`, `find ~ -name 'g*-s*' -delete`, or a script.
  - `scc config set` is blocked and denied however it's spelled.
- **Strict mode's settings check reads the text, not words** (`scc-guard.sh`): a backslash or `$'…'` inside a word (`rm ~/.conf\ig/s\cc/gu\ard-strict`), or a broad glob (`rm ~/.*/scc/*`), gets past it. A guard rail, as above.
- **`GIT_SSH_COMMAND=… git fetch` is blocked**, also with a key for GitHub: the guard can't tell the remote. Run it yourself.
- **Not followed (as in 1.3.1):** PowerShell strings built at run time (`& ('s'+'sh') scc qstat`, `iex`); `alias x=ssh` then `x scc qstat`; text piped into a shell that names an SCC command in capitals inside quotes (`echo 'SSH scc qstat' | bash`: the quotes may be the data's own); the PowerShell tool's `Get-Command ssh` or `Select-String -Pattern "qsub"`, which ask (its check doesn't read PowerShell).
- **One copy for folders opened in Windows, shared by WSL distributions:** the last `scc config set --user guard.strict` in any of them wins. `scc doctor` in each shows a mismatch.
- **The PowerShell tool reads `SCC SUBMIT` as prose** (`HARD_CI_RE`): scc's subcommands are read only in lower case, as Python's argparse in WSL does, so a Windows-side `scc` wrapper given upper-case subcommands would fail anyway.
- **A long command's second reading, and the CR and line-continuation readings, depend on time** (`SECONDS < 8` after the first). On a slow machine, a dense command between about 30 and 64 KB gets 1.3.1's reading only. The answer then can't differ in a block, only in an ask the second reading adds.
- **A substitution holding a `case` statement, or a `)` in a comment, asks (strict mode) rather than being read** (`sub_scan`). Bash versions differ on where it ends; the second reading still catches a command after it when the substitution is outside quotes.
- **A command name whose folder is a substitution still asks in strict mode** (`$(cygpath -u "$USERPROFILE")/bin/tool`), as in 1.3.1. The second reading, which ends a command at each substitution, sees it as a command made at run time.
- **The pipe check sees the pipeline's text, not what its programs print** (`cat cmds.txt | bash` passes; `echo 'scc submit x' | bash` asks). As for a here-document read by a shell.
- **The PowerShell tool's check ignores quotes for lower-case names** (`git commit -m "fix ssh"` asks, in both modes, as in 1.3.1). Upper-case names count only outside quotes. A PowerShell reader would be needed to tell; the tool is used little with the kit.
- **`$'…'` strings are read as plain single quotes outside substitutions** (`parse`): `$'it\'s'` asks about an unclosed quote in strict mode. As in 1.3.1.
- **Only the first 4 KB of substitutions are remembered to be read once** (`once`). Thousands of different ones in a 32 KB command are each read in full; the timing tests set the bounds.

## 1.3.1

- **Done in 1.3.2: the guard needed a designed rework (first priority, 1.3.2).** Patching it for 1.3.1 opened a new hole each round, so 1.3.1 ships 1.3.0's guard unchanged; the work so far is in `git stash` ("guard rework, for 1.3.2"), with tests. What the reviews of that work found, all to be covered, with a corpus of everyday commands that must keep passing (`env SCC_USER_CONFIG=$(mktemp) uv run pytest`, `source $(conda info --base)/…`, `bash $(git rev-parse --show-toplevel)/x.sh`):
  - **A false positive in 1.3.0:** a command ending in a name like `owner/scc-kit` asks (`gh run view 5 --repo owner/scc-kit`): the tripwire's two subcommand lists, joined, meet in a double space that an empty next word matches. That accident is also what makes `xargs scc` and `scc $(…)` ask today: fix all three together.
  - **`scc` fed by `xargs` or `parallel`:** the subcommand comes from their input (`echo submit | xargs scc`), from options the guard can't skip (`--max-args 1`, BSD `-J`), or from a replace-string that can be spelled like a harmless subcommand (`xargs -I preview scc preview`). `parallel` also runs a quoted command string through a shell (`parallel 'scc submit' ::: jobs/a.sh`) and reaches hosts itself (`parallel -S host …`).
  - **Placeholders and substitutions:** `{}`, `:::`/`::::`, `$VAR`, `$(…)` and backticks as `scc`'s subcommand or `config`'s action, including after `poetry run`, `conda run`, `make` and the like; inside a word (`scc sub$(echo mit)`, `sc$(true)c submit`, `rs$(true)ync`); backtick pairs after the first (the open/close test looks for any earlier backtick, not an odd count); globs (`scc subm?t`).
  - **`python -m scc_kit.jobs`** with a substitution or fed by xargs (`echo watch | xargs python3 -m scc_kit.jobs`).
  - **Text piped into a shell** (`echo 'scc submit jobs/x.sh' | bash`, `… | parallel`), which a here-document read by a shell already gets.
- **The watcher reads its settings when it starts** (`jobs.py`), so after `scc config set limits.shared_gpus …` or a `polling.*` change, it keeps the old values until it restarts, while the status bar's "next poll" (the extension re-reads settings every 10 minutes) already shows the new ones. Restart it (`scc watch --start` after the old one exits) or have it re-read the settings now and then.
- **CI's one-at-a-time macOS jobs serialize only within a run** (`.github/workflows/test.yml`). Two runs at once (a quick second push, a pull request) still compete for GitHub's Apple Silicon runner; a job-level `concurrency` group keeps only one pending job, which would cancel the matrix's second leg. Re-run cancelled jobs.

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
