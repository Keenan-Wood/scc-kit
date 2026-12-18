# Trying scc-kit on a Mac

Thank you for trying the kit on a Mac. macOS support is new in scc-kit 1.3.0: it passes the test suite on GitHub's Macs, but it hasn't met a real one yet. This checklist tries the parts a test can't, in one sitting of about two hours, including a short job and closing the lid for ten minutes.

You run everything yourself, on your own SCC account. Nothing here needs anyone else's access. When you're done, file the results as a GitHub issue: **New issue > macOS validation** at <https://github.com/Keenan-Wood/scc-kit/issues>. It has the same steps as checkboxes, and a place for what each one printed. A step that fails is as useful as one that passes: copy what it printed.

## Before you start

- A Mac on macOS 15 or later (Apple Silicon or Intel; say which), with VS Code.
- Your BU login, Duo, and the BU VPN if you're off campus.
- Your lab's SCC project name, and a folder under `/projectnb/` you can write to.
- About 1 GB free, and a project to try it on. A copy of a real one is best; a new empty folder works too.

## Install

1. Install [Homebrew](https://brew.sh) if you haven't (it also installs Apple's command line tools).
2. **Before** installing rsync, install uv and the kit, and run the check, to see what it says with only Apple's rsync:
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh        # then open a new terminal
   uv tool install https://github.com/Keenan-Wood/scc-kit/releases/download/v1.3.3/scc_kit-1.3.3-py3-none-any.whl
   scc doctor
   ```
   **Expect:** a ✗ on rsync saying "Apple's rsync can't do this: brew install rsync".
3. Then:
   ```bash
   brew install rsync
   scc doctor
   scc extension install
   ```
   **Expect:** ✓ on rsync (Homebrew's, version 3), bash 3.2.57, and the rest. `scc extension install` installs the SCC Jobs extension into VS Code; if it says it can't find `code`, run **Shell Command: Install 'code' command in PATH** from VS Code's Command Palette and try again.
4. Add the `Host scc` block from the README (Install, step 2) to `~/.ssh/config`, with your BU login.

## The checklist

Copy what each step prints into the issue.

| # | Do | Expect |
|---|---|---|
| 1 | `scc doctor` before and after `brew install rsync` (above) | ✗ with the `brew` hint, then ✓; bash 3.2.57 and Homebrew's rsync shown |
| 2 | In your project: `scc init` (your lab's project, a `remote_dir` under `/projectnb/`). Make a `venv` (`python3 -m venv venv`) and open the folder in Finder once (that makes `.DS_Store`). Then `scc preview` on a job script (`scc new` makes one) | "not uploaded (local Python envs): venv"; `.DS_Store` doesn't appear in the upload set |
| 3 | `scc session` (password and Duo), then `scc queue` and `scc fetch` | **one** login for all three; no "SCC session not responding" |
| 4 | In VS Code, open a small job script (an array of a few one-minute tasks) and submit it with **Control+Option+S** or the cloud button | the confirmation picker; upload, `qsub`, the job in the status bar; the watcher starts |
| 5 | While it waits or runs, close the lid for ten minutes, then open it | the status bar asks you to log in; **Open Session** catches up |
| 6 | When the job finishes | its files fetched into `results/` and `logs/`; **SCC: Open Dashboard** opens in your browser |
| 7 | Submit it again, and cancel it while it runs (**SCC: Cancel Job…**) | `qdel`, recorded as cancelled, its logs fetched |
| 8 | In Claude Code (if you use it), in the project, in its default permission mode (not auto or bypass): ask it to run `ssh -G scc`, then `scc submit --help`, then `/opt/homebrew/bin/rsync --version`. These are harmless even if they ran; answer **No** to any permission prompt | each one blocked by the SCC kit guard before it runs |
| 9 | The guard's speed on a long command: run the command below in the project | under 10 seconds |
| 10 | Make a second project in `~/Documents` with a `remote_dir` under `/restricted/` (it needn't exist), then `scc doctor` | a warning about iCloud's Desktop & Documents option (other warnings about `/restricted/`, such as its login node, are expected) |
| 11 | `rsync --version` | copy the first lines, and whether "iconv" is listed |
| 12 | The first `scc session` of a day, on macOS 26.3 or later | copy any lines about a "post-quantum key exchange" |

The command for step 9 (it times the guard on a 60 KB command; nothing is run):

```bash
python3 - <<'EOF'
import json, subprocess, time
body = "a line about ssh, qsub and scc submit, written to a file\n" * 1100
payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": f"cat > notes.md <<'X'\n{body}X\nls"}})
t = time.time()
subprocess.run(["bash", ".claude/hooks/scc-guard.sh"], input=payload, text=True, capture_output=True)
print(f"{time.time() - t:.1f} s")
EOF
```

**Fixed in 1.3.3:** under macOS's `/bin/bash` 3.2, 1.3.2's guard could take more than its 30 seconds on a long single command packed with `$( )` substitutions (Claude Code then blocked it after a wait). If Claude Code ever stalls on a long command, note it in the issue; step 9 isn't affected.

## Also useful in the issue

- `sw_vers`, and Apple Silicon or Intel;
- `scc --version`, `bash --version | head -1`, `echo $SHELL`;
- anything that surprised you, even if every step passed.

To remove the kit afterwards: `uv tool uninstall scc-kit`, then uninstall SCC Jobs in VS Code. Your projects keep their `scc.toml` and `.scc/` folder; delete them if you like.
