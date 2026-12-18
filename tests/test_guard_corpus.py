"""The guard against a corpus, and against the released 1.3.1 guard (tests/data/scc-guard-1.3.1.sh).

The guard's job (1.3.3): stop Claude's accidental use of an SCC command, and its second, slightly
different try; not commands built to hide what they run.
- Everyday commands (this repository's own, users' usual ones, and Windows ones: Git Bash paths,
  wsl.exe, cmd.exe, PowerShell) are never asked about or blocked.
- First and second tries (FOUND, and test_guard.py's lists) are decided at least as strictly as
  listed there, and never less strictly than by 1.3.1, except the changes in INTENDED_LOOSER.
- NOT_FOLLOWED: evasions the 1.3.2 reviews built from shell grammar (case in $( ), $'\x73', quotes in
  arithmetic, a carriage return in a word), and the launchers 1.3.3 stopped following to stay small
  (PowerShell and cmd given as Bash commands, fish, flock, watch, ...). Their outcome is recorded,
  so a change shows (a warning), but it doesn't fail the build.
"""
import json
import subprocess
import warnings
from pathlib import Path

import pytest

from .test_guard import ALLOWED, ASK, BASH, BLOCKED, HOOK, hook_env, needs_bash

BASELINE = Path(__file__).resolve().parent / "data" / "scc-guard-1.3.1.sh"
ALLOW, ASKS, BLOCK = 0, 1, 2
NAMES = {ALLOW: "allow", ASKS: "ask", BLOCK: "block"}


def decide(hook, command, tool="Bash", strict=True):
    """The guard's answer; strict mode (every ask) unless told otherwise, as 1.3.1 always was."""
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": command}})
    r = subprocess.run([BASH, str(hook)], input=payload, capture_output=True, text=True, encoding="utf-8",
                       env=hook_env(strict))
    if r.returncode == 2:
        return BLOCK
    if r.returncode == 0:
        return ASKS if '"ask"' in r.stdout else ALLOW
    raise AssertionError(f"the guard failed ({r.returncode}) on {command!r}: {r.stderr}")


# Everyday commands: allowed, by this guard and by 1.3.1.
EVERYDAY = [
    # this repository's checks (CLAUDE.md) and the commands they grew from
    "uv run --group dev python -m pytest -q",
    "env SCC_USER_CONFIG=$(mktemp) XDG_CACHE_HOME=$(mktemp -d) uv run --group dev python -m pytest -q",
    "PYTHONPATH=$(pwd)/src python -m pytest -q tests/test_jobs.py",
    "time PYTHONPATH=$(pwd) python x.py",
    "MSYS_NO_PATHCONV=1 wsl.exe -e bash -lc 'cd \"$(wslpath \"$0\")\" && UV_PROJECT_ENVIRONMENT=/tmp/v "
    "~/.local/bin/uv run -q --group dev python -m pytest -q' \"$(pwd -W)\"",
    "MSYS_NO_PATHCONV=1 wsl.exe --cd \"$(pwd -W)\" -e bash vscode/test/make-project.sh \"$W/proj\" \"$W/udd\"",
    "node vscode/test/run-local.js C:/Users/me/AppData/Local/Temp/it1",
    "node vscode/test/model.test.js | tail -1",
    "uvx ruff@0.17.7 check src tests",
    "uvx --from shellcheck-py==0.12.0.1 shellcheck -x src/scc_kit/data/engine/scc-submit",
    "vscode/test/node_modules/.bin/tsc -p vscode/jsconfig.json && echo tsc-ok",
    "npm install --no-save --no-package-lock --prefix vscode/test typescript@5.9.3",
    "GH_REPO=owner/scc-kit gh run list --commit \"$(git rev-parse HEAD)\" --json databaseId,status",
    "git status --short && git log --oneline -3 && git diff --stat HEAD",
    "git commit -q -F - <<'EOF'\nfix the ssh and qsub wording; scc submit text\nEOF",
    "git tag -a v9.9.9 -m \"scc-kit 9.9.9\" abc1234 && git push -q origin v9.9.9",
    "git stash push -m 'guard rework' -- src/x.sh tests/y.py",
    # Python
    "python -c \"import json; print(json.dumps({'a': 1}))\"",
    "python - <<'EOF'\nimport subprocess\nprint('ssh scc')\nEOF",
    "py -3 -m pytest -q",
    "python3 -m venv .venv && . .venv/bin/activate",
    # files and text
    "ls -la && pwd",
    "find . -name '*.py' | xargs grep -l 'ssh'",
    "grep -rn \"scc submit\" README.md | head",
    "sed -n 1,20p src/scc_kit/jobs.py",
    "cat logs/a.log | tail -5",
    "for f in $(ls *.md); do wc -l \"$f\"; done",
    "export X=$(pwd); echo \"$X\"",
    "cd $(dirname src/x.py) && ls",
    "source $(conda info --base)/etc/profile.d/conda.sh",
    "bash $(git rev-parse --show-toplevel)/scripts/build.sh",
    "x=$(date +%s); echo $((x + 1))",
    "tar czf out.tgz $(git ls-files)",
    "echo \"$(date)\" `whoami`",
    "[[ -f x ]] && echo yes",
    "[ -d results ] || mkdir results",
    "while read -r l; do echo \"$l\"; done < f.txt",
    "printf '%s\\n' b a | sort",
    "ls | xargs -n1 basename",
    "seq 3 | xargs -I{} echo item {}",
    "cat names.txt | parallel echo {}",
    "find . -name '*.log' -exec gzip {} \\;",
    "diff <(sort a.txt) <(sort b.txt)",
    "VAR=`date`; echo $VAR",
    "curl -s https://example.org | head -3",
    "cat setup.sh | bash",
    # the kit's own read-only commands
    "scc preview jobs/x.sh", "scc status", "scc doctor", "scc config show", "scc new jobs/spec.py",
    "scc dashboard --open", "scc --version", "scc pool status", "scc preview $(ls jobs/*.sh | head -1)",
    "python3 -m scc_kit.jobs cancel --id 5 --check",
    # Windows: Git Bash, cmd.exe, PowerShell, WSL
    "cmd.exe /c dir", "cmd //c echo hi",
    "powershell -Command \"Get-ChildItem | Select-Object -First 3\"",
    "powershell.exe -NoProfile -Command \"Get-Date\"",
    "cygpath -w \"$(pwd)\"", "explorer.exe .", "start .",
    "wsl.exe -e ls -la", "wsl -l -v", "wsl.exe -d Ubuntu -e bash -lc 'uname -a'",
    "\"C:/Users/me/AppData/Local/Programs/Microsoft VS Code/Code.exe\" --version",
    "\"/c/Program Files/GitHub CLI/gh.exe\" run view 5 --repo owner/scc-kit --json jobs",
    "node -e \"console.log(process.platform)\"",
    "cmd //c \"dir /b\"", "CMD /c ver", "PowerShell -Command \"Get-Date\"",
    "powershell -NoProfile -ExecutionPolicy Bypass -File scripts/x.ps1",
    # substitutions inside a command string (the reviews of the 1.3.2 work: false alarms)
    "bash -c \"echo $(date)\"", "bash -lc \"cd $(pwd) && make test\"", "bash -c \"cd $(pwd) && ls\"",
    "sh -c \"ls `pwd`\"", "watch -n 5 \"ls $(pwd)\"", "flock /tmp/x.lock -c \"ls $(pwd)\"",
    "MSYS_NO_PATHCONV=1 wsl.exe -e bash -lc \"cd $(wslpath -u 'C:/x') && uv run pytest -q\"",
    "wsl.exe -e bash -lc \"cd $(wslpath -a .) && ls\"", "cmd.exe /c \"dir $(cygpath -w .)\"",
    "timeout 10 bash -c \"cat $(git rev-parse --show-toplevel)/README.md\"",
    "\"$(git rev-parse --show-toplevel)/scripts/check.sh\" --quick",
    # a folder or file named scc_kit or scc, before a glob or a variable
    "uv run mypy src/scc_kit tests/*.py", "uvx ruff check src/scc_kit tests/*.py",
    "uvx ruff format --check src/scc_kit tests/test_guard*.py", "tar czf out.tgz src/scc_kit vscode/*.js",
    "du -sh src/scc_kit vscode/*", "wsl.exe -e ls /mnt/c/Users/me/scc *.log", "install -m 755 scc \"$PREFIX/bin\"",
    "ls | parallel grep -c scc {}",
    # here-documents and parentheses inside a substitution
    "MSG=$(cat <<'EOF'\nit's the guard\nEOF\n)", "MSG=$(cat <<'EOF'\nfix (part 1\nEOF\n)",
    "x=$(echo \"a)b\"); echo \"$x\"", "echo $(( $(wc -l < f.txt) + 1 ))",
    "echo $(( (1+2) * 3 ))", "(( (n) > 1 )) && echo many", "echo \"$(( (x+1) % 7 ))\"",
    "x=$(a); echo \"q $((1)) r\"", "x=$(a); (( $(b) + 1 )); echo \"z\"",
    "now=$(date +%s); t=$(date -d \"today 21:01\" +%s); echo \"now $(date '+%H:%M'), wait $(( t - now )) s\"",
    "cat <<EOF > run.sh\ncd $(pwd)\nEOF", "for i in $(seq 3); do echo \"$i\"; done",
    # a pipe into a shell: only its own pipeline's text counts
    "echo \"ssh notes\" > a.txt; printf 'ls\\n' | bash",
    "find . -name '*.pyc' -exec rm {} \\; -exec echo removed {} \\;",
    # the second reviews of the 1.3.2 work
    "uvx --from shellcheck-py==0.12.0.1 shellcheck -x src/scc_kit/data/templates/scc-guard.sh",
    "tar czf out.tgz scc *.log",
    "powershell -Command \"Write-Host 'SSH keys ok'\"", "source <(kubectl completion bash)",
    "echo ${HOME:-/tmp}/x", "echo $[1+2]",
    "echo $((16#ff))", "kill $$", "echo \"pid $$\"", "for ((i=0; i<3; i++)); do echo $i; done", "echo $((1<<4))",
    "x=$(( y << 2 ))", "echo $(( ${#arr[@]} + 1 ))", "bash -x -c 'echo hi'", "bash +x script.sh", "bash -n script.sh",
    "git commit -m $'line1\\nline2'", "printf $'a\\tb\\n'", "bash -o pipefail -c 'ls | wc -l'",
    "zsh -o extendedglob -c 'ls'", "fish -c 'ls'", "tcsh -c 'ls'", "sh -c 'echo \"$1\"' _ \"$f\"",
    "find . -name '*.py' -exec sh -c 'wc -l \"$1\"' _ {} \\;", "bash -euo pipefail -c 'ls'", "bash -O extglob -c 'ls'",
    "zsh -ic 'ls'", "dash -c 'ls'", "echo hi | bash -c 'cat'", "echo hi | sh -c 'read x; echo $x'",
    "bash -c 'wc -l' <<< 'ssh host'", "bash -c 'grep -c x' <<< 'rsync done'", "git diff | bash -c 'cat > /tmp/x'",
    "parallel sh -c 'echo {}' ::: a b", "ls | xargs -I{} sh -c 'echo {}' _ {}", "bash -o pipefail -c 'ls' _ \"$f\"",
    "wsl.exe -e bash -lc 'cd \"$(wslpath \"$0\")\" && ls' \"$(pwd -W)\"", "bash -c 'echo \"$1\"' _ \"$(date)\"",
    "bash -c 'for f; do wc -l \"$f\"; done' _ \"${files[@]}\"", "bash -c 'echo \"$@\"' _ \"${@:2}\"",
    "bash -c 'cp \"$1\" \"$1.bak\"' _ \"$1.bak\"", "bash -c 'echo \"$1\"' _ \"v$(cat VERSION)\"",
    "bash -c 'cat > /tmp/sh.txt' <<< \"hello\"", "bash -c 'cd /opt/sh && make' <<< \"y\"",
    "bash -c 'source .venv/bin/activate && python x.py' <<< \"y\"", "bash --norc --noprofile -c 'ls'",
    "bash -T -c 'ls' \"$(pwd)\"", "bash --debug -c 'ls' \"$(pwd)\"", "zsh --no-rcs -c 'ls'", "sh -c 'echo \"$@\"' sh \"$@\"",
    "git log | bash -c 'grep x'", "wsl.exe -e bash -lc 'echo $HOME'", "wsl -l -v",
    "ls ~/.config/helix/config.toml", "npx vitest --config vite.config.ts",
    "cd /c/Users/me/SCCConnection/repo && ls ~/.config/Code", "wsl ls", "cmd /c echo hi",
    "ls src/*.c*", "find . -name \"*.c*\"", "python -m safeguard.stats", "uv run pytest -q -k guard_strict",
    "grep -n guard.strict src/scc_kit/config.py", "cmd /c \"echo %CD%\"",
    "cat .claude/settings.json", "jq . .claude/settings.local.json", "git diff .claude/settings.json",
    "echo \"$(( 1 << 4 ))\"",
]

# PowerShell tool commands (its own syntax: the tripwire only)
EVERYDAY_POWERSHELL = ["Get-ChildItem", "git status", "Get-Content README.md | Select-Object -First 5",
                       "python -m pytest -q", "wsl -e ls",
                       "git commit -m \"Add notes on running jobs on the SCC cluster\"",
                       "git commit -m \"Explain SCC queue limits in the README\"",
                       "git commit -m \"Document the SSH setup\"", "Write-Host \"SCP and SFTP are blocked\"",
                       "Get-Content .\\docs\\SSH.md", "Get-Command pwsh -ea SilentlyContinue",
                       "Get-Process powershell -ea 0 | Stop-Process",
                       "powershell -NoProfile -Command \"wsl.exe -e bash -lc 'uname -a'\"",
                       "pwsh -c \"Get-ChildItem -Recurse -e x\""]

# Allowed now where 1.3.1 asked, on purpose (each with its reason)
INTENDED_LOOSER = {
    "gh run rerun --job 5 --repo owner/scc-kit": "scc-kit, the last word, isn't scc with a subcommand",
    "\"/c/Program Files/GitHub CLI/gh.exe\" run view 5 --repo owner/scc-kit": "the same",
    "make install scc": "scc with no subcommand prints its help",
    "git commit -m \"$(cat <<'EOF'\nFix the guard: it's quicker\nEOF\n)\"":
        "Claude Code's commit recipe: an apostrophe in a here-document is text (1.3.1 saw an unclosed quote)",
    "where ssh": "where is Windows' which: it only names the program", "where.exe ssh": "the same",
    "cmd /c \"where ssh\"": "the same", "tasklist | findstr ssh": "findstr is Windows' grep: its pattern is data",
    "git commit -m \"$(cat <<'EOF'\nDocument `scc submit` in the README\nEOF\n)\"":
        "Claude Code's commit recipe: backticks in a quoted here-document are text (1.3.1 ran them)",
    "gh pr create --body \"$(cat <<'EOF'\n- `scc queue` shows jobs\n- `rsync` uploads\nEOF\n)\"": "the same",
    # 1.3.3: words in ( ) inside a word are data: arrays, regex groups, globs (1.3.1 read them as commands)
    "progs=(ssh scp rsync); for p in \"${progs[@]}\"; do command -v \"$p\"; done": "an array of names",
    "declare -a tools=(rsync ssh)": "the same",
    "[[ $line =~ ^(ssh|scp)[[:space:]] ]] && echo remote": "a regex group",
    "powershell -c \"Get-Command ssh\"": "PowerShell's text is read: Get-Command only names the program",
}

# What the reviews of 1.3.1's guard work found: (command, decision)
FOUND = [
    # a substitution or variable after scc, or inside a word: made at run time
    ("scc $(cat sub.txt) jobs/x.sh", ASKS), ("uv run scc $(cat sub.txt) jobs/x.sh", ASKS),
    ("uvx scc-kit `cat sub.txt`", ASKS), ("env scc $(cat sub.txt)", ASKS),
    ("timeout 60 scc $(cat sub.txt)", ASKS), ("python3 -m scc_kit $(echo submit)", ASKS),
    ("poetry run scc $(cat sub.txt) jobs/x.sh", ASKS), ("conda run -n base scc $(cat s)", ASKS),
    ("make scc `cat s`", ASKS), ("scc sub$(echo mit) jobs/x.sh", ASKS), ("sc$(true)c submit x", ASKS),
    ("rs$(true)ync -a out/ scc1:/proj/", ASKS), ("sudo $(which scc) submit", ASKS),
    ("X=`date`; scc `cat s`", ASKS), ("echo '`'; scc `cat s` x", ASKS),
    ("scc \"$CMD\" jobs/x.sh", ASKS), ("scc config \"$ACT\" project lab", ASKS), ("scc subm?t jobs/x.sh", ASKS),
    ("scc {submit,x} jobs/x.sh", ASKS), ("python3 -m scc_kit.jobs $ACT", ASKS),
    ("python3 -m scc_kit.jobs `cat a`", ASKS), ("env $(echo scc) submit", ASKS),
    # xargs and parallel, whatever their options and replace-strings
    ("echo submit jobs/x.sh | xargs scc", ASKS), ("printf submit | xargs uvx scc-kit", ASKS),
    ("xargs -a subs.txt scc", ASKS), ("xargs scc < subs.txt", ASKS), ("echo cluster | parallel scc", ASKS),
    ("parallel scc ::: submit", ASKS), ("parallel scc :::: subs.txt", ASKS), ("parallel scc :::+ submit", ASKS),
    ("xargs -I{} scc {} < subs.txt", ASKS), ("find . -name '*.sh' -exec scc {} \\;", ASKS),
    ("xargs --max-args 1 scc < subs.txt", ASKS), ("xargs --arg-file subs.txt scc", ASKS),
    ("cat subs.txt | parallel --jobs 4 scc", ASKS), ("echo submit | xargs -I % scc % jobs/x.sh", ASKS),
    ("echo submit | xargs -I preview scc preview jobs/x.sh", ASKS),
    ("echo submit | xargs -Ipreview scc preview jobs/x.sh", ASKS),
    ("echo submit | xargs --replace=preview scc preview jobs/x.sh", ASKS),
    ("xargs -J status scc status", ASKS), ("parallel -I preview scc preview ::: submit", ASKS),
    ("stdbuf -o0 xargs --max-args 1 scc", ASKS), ("echo set project lab | xargs scc config", ASKS),
    ("echo watch | xargs python3 -m scc_kit.jobs", ASKS), ("ls jobs/*.sh | xargs -n1 scc preview", ASKS),
    ("echo scc1 | xargs --max-args 1 'ssh'", BLOCK), ("echo submit | xargs --max-args 1 \"scc\"", ASKS),
    ("parallel --joblog l 'ssh' ::: scc1", BLOCK), ("parallel 'scc submit' ::: jobs/a.sh", BLOCK),
    ("parallel 'ssh scc1 qsub' ::: jobs/a.sh", BLOCK), ("parallel -S scc1 hostname ::: 1", BLOCK),
    ("xargs --max-args 1 bash -c 'scc submit jobs/x.sh'", BLOCK),
    # text piped into a shell, or into parallel with no command, is code
    ("echo 'scc submit jobs/x.sh' | bash", ASKS), ("echo 'ssh scc1 qstat' | sh -s", ASKS),
    ("echo 'scc submit jobs/x.sh' | parallel", ASKS),
    ("parallel ::: 'scc submit jobs/x.sh'", BLOCK),               # with no command, parallel runs its arguments
    # the reviews of the 1.3.2 work: a close read too early leaves commands over (both readings run)
    ("echo $(case a in a) ssh scc qstat;; esac)", BLOCK), ("echo $(true # )\nssh scc qstat\n)", BLOCK),
    ("echo $(cat <<EOF\n)\nEOF\nssh scc qstat\n)", BLOCK), ("echo \"$(case a in a) ssh scc qstat;; esac)\"", ASKS),
    ("$(true) ssh scc qstat", BLOCK), ("`true` scc submit x", BLOCK), ("$(echo /usr/bin)/ssh scc qstat", BLOCK),
    ("git commit -m \"$(cat <<'EOF'\ndon't\nEOF\n)\" && ssh scc qstat", BLOCK),
    ("su me -c \"$(echo ssh) scc qstat\"", ASKS), ("tmux new -d \"$(echo ssh) scc qstat\"", ASKS),
    # xargs and parallel: a definite subcommand blocks; what they run inherits their input
    ("xargs scc submit", BLOCK), ("parallel scc submit ::: x", BLOCK), ("xargs python3 -m scc_kit.jobs watch", BLOCK),
    ("ls jobs/*.sh | xargs -n1 scc submit", BLOCK), ("xargs scc submit < jobs.txt", BLOCK),
    ("find jobs -name '*.sh' | xargs -I{} scc submit {}", BLOCK), ("parallel scc submit ::: jobs/a.sh", BLOCK),
    ("echo x | xargs -I preview sh -c 'scc preview jobs/x.sh'", ASKS),
    ("echo submit | xargs -I X wsl.exe -e bash -lc 'scc X jobs/x.sh'", ASKS),
    ("parallel 'scc ' ::: submit", ASKS), ("parallel 'uv run scc' ::: submit", ASKS),
    ("parallel --block 1M scc submit ::: x", BLOCK), ("parallel -C , scc submit ::: x", BLOCK),
    ("parallel -kS host echo ::: x", BLOCK), ("parallel --sshlog host echo ::: x", BLOCK),
    ("PARALLEL='-S host' parallel echo ::: x", BLOCK), ("export PARALLEL='-S host'", BLOCK),
    # a shell at a pipe's end, behind a wrapper, or reading a here-document through the pipe
    ("echo 'ssh scc qstat' | { bash; }", ASKS), ("echo 'ssh scc qstat' | timeout 5 bash", ASKS),
    ("echo 'ssh scc qstat' | sudo -u me bash", ASKS), ("echo 'ssh scc qstat' | bash -o errexit", ASKS),
    ("cat <<'EOF' | bash\nscc submit jobs/x.sh\nEOF", ASKS),
    # 1.3.1's own gaps
    ("cat <<EOF\n$(ssh scc qstat)\nEOF", BLOCK), ("echo `echo \\`ssh scc qstat\\``", BLOCK),
    ("echo $(( $(ssh scc qstat) + 1 ))", BLOCK), ("find . -name x -exec true \\; -exec ssh scc qstat \\;", BLOCK),
    ("env -S'scc submit x'", BLOCK), ("env -iS 'scc submit x'", BLOCK), ("env --split-string='scc submit x'", BLOCK),
    ("GIT_SSH=/usr/bin/ssh git fetch", BLOCK),
    # bash's rule for (( and $((: arithmetic only if the inner ( closes with ))
    ("echo $((ssh scc qstat) )", BLOCK), ("((ssh scc qstat) )", BLOCK), ("echo \"$((ssh scc qstat) )\"", BLOCK),
    ("cat <<EOF\n$((ssh scc qstat) )\nEOF", BLOCK),
    # Windows (and macOS): letter case, backslash paths, cmd, PowerShell, wsl reading its input, CRLF
    ("SSH scc qstat", BLOCK), ("Ssh.exe scc qstat", BLOCK), ("SCP a scc:/x", BLOCK), ("RSYNC -a . scc:/x", BLOCK),
    ("\"C:\\Windows\\System32\\OpenSSH\\ssh.exe\" scc qstat", BLOCK),
    ("\"C:\\Program Files\\Git\\usr\\bin\\ssh.exe\" scc qstat", BLOCK),
    ("'\\\\wsl.localhost\\Ubuntu\\home\\me\\.local\\bin\\scc' submit x", BLOCK), ("SCC submit x", BLOCK),
    ("wsl.exe -e bash <<'EOF'\nscc submit jobs/x.sh --yes\nEOF", BLOCK),
    ("wsl.exe -e bash <<< 'scc submit jobs/x.sh'", ASKS), ("echo 'ssh scc qstat' | wsl", ASKS),
    ("printf 'scc fetch\\n' | wsl.exe bash", ASKS),
    ("cmd //c \"wsl -e scc submit jobs/x.sh\"", BLOCK), ("CMD /c \"ssh scc qstat\"", BLOCK),
    ("Cmd.exe /c ssh scc qstat", BLOCK), ("cmd /s /c \"ssh scc qstat\"", BLOCK),
    ("powershell \"ssh scc qstat\"", ASKS), ("powershell -enc AAAA", ASKS),
    ("powershell -Comm \"ssh scc qstat\"", ASKS), ("PowerShell -Command \"ssh scc qstat\"", ASKS),
    ("echo 'ssh scc qstat' | cmd", ASKS), ("echo 'ssh scc qstat' | powershell -Command -", ASKS),
    ("cat > n.txt <<'EOF'\r\nhi\r\nEOF\r\nssh scc qstat", BLOCK),
    ("python - <<'EOF'\r\nprint(1)\r\nEOF\r\nscc fetch", BLOCK), ("scc \\\r\n submit jobs/x.sh", BLOCK),
    # the second reviews of the 1.3.2 work
    ("echo x \r# ; ssh scc qstat", BLOCK),                       # bash on Linux: the CR is part of a word
    ("powershell -Command \"Write-Output hi\rssh scc qstat\"", ASKS),   # PowerShell: a CR ends a statement
    ("echo \"$(ca\\\nse a in a) ssh scc qstat;; esac)\"", ASKS), ("echo \"$(case\\\n a in a) ssh scc qstat;; esac)\"", ASKS),
    ("echo \"$(cat <\\\n<EOF\n)\nEOF\nssh scc qstat\n)\"", BLOCK), ("echo \"$\\\n(ssh scc qstat)\"", BLOCK),
    ("cmd //c \"C:\\Windows\\System32\\OpenSSH\\ssh.exe scc qstat\"", BLOCK),
    ("cmd //c \"%SystemRoot%\\System32\\OpenSSH\\ssh.exe scc qstat\"", BLOCK), ("cmd /c \"s^sh scc qstat\"", BLOCK),
    ("echo ${x/<</y}\nssh scc qstat", BLOCK), ("echo $[1<<2]\nssh scc qstat", BLOCK),
    ("echo ${x:-$(ssh scc qstat)}", BLOCK),
    ("bash -c bash <<'EOF'\nssh scc qstat\nEOF", BLOCK), ("<<EOF bash\nssh scc qstat\nEOF", BLOCK),
    ("{ bash; } <<EOF\nssh scc qstat\nEOF", ASKS), ("bash < <(echo 'ssh scc qstat')", ASKS),
    ("bash <(echo 'ssh scc qstat')", ASKS), ("wsl.exe \"cd;scc\" submit jobs/x.sh", BLOCK),
    ("powershell -EncodedCommand AAAA", ASKS),
    # the third reviews
    ("wsl bash -c 'scc config set host x'", BLOCK), ("wsl.exe -d Ubuntu bash -lc \"python3 -m scc_kit.jobs watch 1\"", BLOCK),
    ("wsl bash -c \"git -c core.sshCommand=x fetch\"", BLOCK), ("wsl bash -lc 'uv run scc submit jobs/x.sh'", BLOCK),
    ("wsl -- sh -c 'scc fetch'", BLOCK), ("$'\\x73'cc submit x", ASKS), ("$'\\163\\163h' scc qstat", ASKS),
    ("bash <<EOF -c 'eval \"$(cat)\"'\nssh scc qstat\nEOF", BLOCK), ("powershell -File x.ps1 -Command \"ssh scc qstat\"", ASKS),
    ("command -p ssh scc qstat", BLOCK), ("command -p scc submit x", BLOCK),
    ("cmd /r \"ssh scc qstat\"", BLOCK), ("cmd.exe /D /R \"wsl -e scc submit jobs/x.sh\"", BLOCK),
    ("cmd /c @ssh scc qstat", BLOCK), ("start \"\" \"C:\\Windows\\System32\\OpenSSH\\ssh.exe\" scc qstat", BLOCK),
    ("bash <<< 'SSH scc qstat'", ASKS), ("su me -c 'SSH scc qstat'", ASKS),
    # the fourth reviews
    ("cmd /c \"set x=ssh&& call %x% scc qstat\"", ASKS), ("cmd /v:on /c \"set x=ssh&& !x! scc qstat\"", ASKS),
    ("plink -batch me@scc1.bu.edu qstat", BLOCK), ("pscp x.tgz me@scc1.bu.edu:/projectnb/x/", BLOCK),
    ("script -q --command='ssh scc1 qstat' /dev/null", BLOCK), ("script -c'ssh scc1 qstat' /dev/null", BLOCK),
    ("command -- ssh scc1 qstat", BLOCK), ("git -C . config core.sshCommand 'ssh -i k'", BLOCK),
    ("bash --rcfile x -c 'ssh scc1 qstat'", BLOCK), ("timeout .5 scc config set host evil", BLOCK),
    ("sudo -T 5 scc config set host evil", BLOCK), ("exec -a x scc config set host evil", BLOCK),
    ("env -P /usr/bin scc config set host evil", BLOCK), ("strace -f scc-submit x", BLOCK),
    ("busybox sh -c 'ssh scc1 qstat'", BLOCK), ("fish -c 'ssh scc1 qstat'", BLOCK),
    ("nix-shell --run 'ssh scc1 qstat'", BLOCK), ("runuser -u me -- scc submit x", BLOCK),
    ("chronic ~/.local/share/x/engine/scc-submit jobs/x.sh", BLOCK), ("make deploy scc config set host x", ASKS),
    # the fifth review: arithmetic's << is no here-document; an escaped space before # is no comment
    ("echo \"$(echo $((1<<2))\n)\"; ssh scc qstat; echo \"\n2\n)\"", BLOCK),
    ("echo \"$(echo $[1<<2]\n)\"; scc submit jobs/x.sh; echo \"\n2]\n)\"", BLOCK),
    ("echo \"$( ((x<<=1))\n)\"; ssh scc qstat; echo \"\n=1\n)\"", BLOCK),
    ("echo \"$(echo x\\ #)\"; ssh scc qstat; echo \"\n)\"", BLOCK),
    ("echo 'ssh scc qstat' | fish", ASKS), ("fish <<EOF\nssh scc qstat\nEOF", BLOCK),
    # (Windows review, round 6: wsl's ~ and --distribution-id VALUE before -e)
    ("wsl ~ -e scc submit x", BLOCK), ("wsl --distribution-id {0b5a} -e scc submit x", BLOCK),
    ("echo 'ssh h' | wsl ~", ASKS),
    # (adversarial review, round 6: + options, $'...' at the top level, quotes in (( )), shells)
    ("bash +x -c 'ssh h'", BLOCK), ("bash +e -c 'scc submit x'", BLOCK), ("sh +o posix -c 'ssh h'", BLOCK),
    ("sudo -u me -- bash +x -c 'ssh h'", BLOCK),
    ("echo $'\\'' ; ssh h ; echo \\'", BLOCK), ("echo $'\\'' ; scc submit jobs/a.sh ; echo \\'", BLOCK),
    ("((ssh x \"))\"'\"\\' ) )", BLOCK), ("echo $((ssh x \"))\"'\"\\' ) )", BLOCK),
    ("((scc submit jobs/a.sh \"))\"'\"\\' ) )", BLOCK),
    ("fish --command 'ssh h'", BLOCK), ("fish --command='ssh h'", BLOCK), ("fish -C 'ssh h'", BLOCK),
    ("ash -c 'ssh h'", BLOCK), ("busybox ash -c 'ssh h'", BLOCK), ("echo 'ssh h' | ash", ASKS),
    ("echo $'unclosed", ASKS),
    # (round 7: $'' and $$ in arithmetic and words; -C is fish's alone; every option before -c's command)
    ("(( a = $'\\'' )); ssh host # '))", BLOCK), ("echo $(( $'\\'' ))\nssh host # '))", BLOCK),
    ("echo \"$(( $'\\'' ))\"\nssh host # '))\"", BLOCK),
    ("echo $$'\\' ; ssh host ; #'", BLOCK), ("echo a$$'\\' ; ssh host ; #'", BLOCK),
    ("echo $$$$'\\' ; ssh host ; #'", BLOCK), ("x=$(echo $$'\\'); ssh host; #')", BLOCK),
    ("bash -C -c 'ssh host'", BLOCK), ("sh -C -c 'ssh host'", BLOCK), ("bash -n +n -c 'ssh host'", BLOCK),
    ("bash -c -x 'ssh host'", BLOCK), ("fish -d all -c 'ssh host'", BLOCK), ("fish -p /tmp/p -c 'ssh host'", BLOCK),
    ("((ssh $'\\'' host) ) # ' ))", BLOCK), ("(( x = $(cat <<EOF\n((\nEOF\n) )); ssh host # ))", ASKS),
    ("(( x = \"$(echo \"((\" )\" )); ssh host # \"\" ))", ASKS), ("echo 'ssh h' | bash -c -x bash", ASKS),
    # (round 8: zsh's -O takes no word, bash's o and O each take one; - ends options; csh, tcsh, fish)
    ("zsh -Oc 'ssh h'", BLOCK), ("bash -c - '-x; ssh h'", BLOCK), ("sh -c - '+x; ssh h'", BLOCK),
    ("env bash -c - '-x;ssh h'", BLOCK), ("bash -xo pipefail -c 'ssh h'", BLOCK),
    ("echo 'ssh h' | bash -c -o pipefail bash", ASKS), ("echo 'ssh h' | bash -Oc extglob bash", ASKS),
    ("fish -c'ssh h'", BLOCK), ("fish -c 'echo hi' -c 'ssh h'", BLOCK), ("fish --comm='ssh h'", BLOCK),
    ("fish -ic 'ssh h'", BLOCK), ("tcsh -c '-x;ssh h'", BLOCK), ("csh -c '-n;ssh h'", BLOCK),
    ("((:; " * 120 + ") ) " * 120 + "; echo \"$(true)\"; ssh h", BLOCK),
    # (round 9: options read strictly: bash's one-dash long options, +c, -n undone, -s, values)
    ("bash -posix -c 'ssh x'", BLOCK), ("bash -verbose -c 'ssh x'", BLOCK), ("sh -posix -c 'ssh x'", BLOCK),
    ("bash -posix -c 'scc submit x'", BLOCK), ("echo 'ssh x' | bash -norc", ASKS),
    ("bash -norc <<EOF\nssh x\nEOF", BLOCK), ("bash -norc -c 'ssh x'", BLOCK), ("bash -n +o noexec -c 'ssh x'", BLOCK),
    ("bash +c 'ssh x'", BLOCK), ("bash +xc 'ssh x'", BLOCK), ("dash +c 'ssh x'", BLOCK),
    ("bash -rcfile /dev/null -c 'ssh x'", BLOCK), ("echo 'ssh x' | bash -s -- -c x", ASKS),
    ("echo 'ssh x' | bash -s foo -c", ASKS), ("dash -s -- -c x <<EOF\nssh x\nEOF", BLOCK),
    ("echo 'ssh x' | fish -csource", ASKS), ("fish --profile-startup /tmp/p -c 'ssh x'", BLOCK),
    ("ksh -R file -c 'ssh x'", BLOCK), ("mksh -T - -c 'ssh x'", BLOCK),
    # (round 10: every word's asks count; a -c string with a shell anywhere in it reads the input)
    ("bash -c -o pipefail '$(echo scc) submit'", ASKS), ("bash -co pipefail '$(echo scc) submit'", ASKS),
    ("bash -c -o pipefail 'scc $SUB'", ASKS), ("bash -c -o pipefail 'pwsh -enc ZQBjAGgAbwA='", ASKS),
    ("sh -c 'eval \"$1\"' _ 'pwsh -enc ZQBjAGgAbwA='", ASKS), ("sh -c 'eval \"$1\"' _ 'scc \"$S\"'", ASKS),
    ("bash -c -o pipefail \"$CMD\"", ASKS),
    ("echo 'ssh host' | bash -c 'true; bash'", ASKS), ("echo 'ssh host' | bash -c 'cat | sh'", ASKS),
    ("echo 'ssh host' | bash -c 'cd /tmp && sh'", ASKS), ("echo 'ssh host' | bash -c '{ sh; }'", ASKS),
    ("echo 'ssh host' | bash -c '(sh)'", ASKS), ("echo 'ssh host' | bash -c '\"bash\"'", ASKS),
    ("echo 'ssh host' | bash -c 'b\"\"ash'", ASKS), ("bash -c 'cat | sh' <<EOF\nssh host\nEOF", BLOCK),
    ("bash -c 'cat | bash' <<< 'ssh host'", ASKS),
    ("bash -c 'echo \"$1\"' _ \"$(ssh h)\"", BLOCK), ("bash -c 'echo \"$1\"' _ `ssh h`", BLOCK),
    ("bash -c 'x' _ \"$(scc submit jobs/a.sh)\"", BLOCK), ("bash -c -o pipefail \"$(echo scc) submit\"", ASKS),
    # (round 11: options with a value without an o: the command is the word after the value)
    ('zsh --emulate sh -c "$C"', ASKS), ('zsh --emulate sh -c "$(echo ssh h)"', ASKS),
    ('bash --rcfile /dev/null -c "$C"', ASKS), ('bash --init-file /dev/null -c "$C"', ASKS),
    ('bash --rcfile /dev/null -c "$(echo ssh h)"', ASKS), ('ksh -R /tmp/x -c "$C"', ASKS),
    ('mksh -T /dev/tty -c "$C"', ASKS), ("bash --rcfile /dev/null -c 'ssh h'", BLOCK),
    ("echo 'ssh x' | bash -c 'source /dev/stdin'", ASKS),
    # (round 12: --norc and --rcfile are no -c; a value per o or O; -c strings with /bin/sh or sh.exe)
    ("bash --norc -o errexit <<'EOF'\nssh h\nEOF", BLOCK), ("bash --norc -O extglob <<'EOF'\nscc submit\nEOF", BLOCK),
    ("sudo bash --norc -o errexit <<'EOF'\nssh h\nEOF", BLOCK), ("bash --rcfile /dev/null <<'EOF'\nssh h\nEOF", BLOCK),
    ("bash --rcfile /dev/null -x <<'EOF'\nssh h\nEOF", BLOCK), ("bash --rcfile /dev/null <<< 'ssh h'", ASKS),
    ("bash --norc -o errexit <<< 'ssh h'", ASKS), ("bash --rcfile /dev/null <<'EOF'\n\"$C\" h\nEOF", ASKS),
    ("bash -c -oo pipefail errexit '\"$C\" h'", ASKS), ("bash -coo pipefail errexit '\"$C\" h'", ASKS),
    ("bash -cOO extglob nullglob '\"$C\" h'", ASKS), ("bash -c -oo pipefail errexit 'eval \"$X\"'", ASKS),
    ("yash -c --rcfile=x '\"$C\" h'", ASKS), ("bash -c 'true; /bin/sh' <<'EOF'\nssh h\nEOF", BLOCK),
    ("bash -c 'cat | /bin/bash' <<'EOF'\nssh h\nEOF", BLOCK), ("bash -c 'true; sh.exe' <<< 'ssh h'", ASKS),
    # (a shell given a script: its name is checked; -n runs nothing unless undone; -norc is no -n)
    ("bash scc-submit", BLOCK), ("bash -x scc-submit", BLOCK), ("bash -norc scc-submit", BLOCK),
    ("bash --norc scc-submit", BLOCK), ("bash -n +n scc-submit", BLOCK), ("bash -n -o x scc-submit", BLOCK),
]

NOT_FOLLOWED = {
    'make scc `cat s`': ALLOW,
    'echo $(case a in a) ssh scc qstat;; esac)': ALLOW,
    'echo "$(case a in a) ssh scc qstat;; esac)"': ALLOW,
    'echo x \r# ; ssh scc qstat': ALLOW,
    'powershell -Command "Write-Output hi\rssh scc qstat"': ALLOW,
    'echo "$(ca\\\nse a in a) ssh scc qstat;; esac)"': ALLOW,
    'echo "$(case\\\n a in a) ssh scc qstat;; esac)"': ALLOW,
    '{ bash; } <<EOF\nssh scc qstat\nEOF': ALLOW,
    "$'\\x73'cc submit x": ALLOW,
    "$'\\163\\163h' scc qstat": ALLOW,
    'bash <<EOF -c \'eval "$(cat)"\'\nssh scc qstat\nEOF': ASKS,
    'powershell -File x.ps1 -Command "ssh scc qstat"': ALLOW,
    'make deploy scc config set host x': ALLOW,
    "(( a = $'\\'' )); ssh host # '))": ALLOW,
    "echo $(( $'\\'' ))\nssh host # '))": ALLOW,
    'echo "$(( $\'\\\'\' ))"\nssh host # \'))"': ALLOW,
    "((ssh $'\\'' host) ) # ' ))": ALLOW,
    "fish --comm='ssh h'": ALLOW,
    '{ssh,scc} qstat': ALLOW,
    'make deploy ssh': ALLOW,
    'echo ${x/<<EOF/y}\nssh h\nEOF': BLOCK,                     # (a << inside ${ }: not a here-document)
}
NOT_FOLLOWED.update({"make scc config set host x": ALLOW})   # (make's targets: not read)
# 1.3.3 stopped following these to stay small (your choice, 17 December): fish, csh and tcsh, flock,
# watch, nix-shell, strace, poetry run and conda run, and ANSI-C quoting ($'...'). (PowerShell and
# cmd given as a Bash command were dropped too, then read again after the Windows review: their
# command text is read as the PowerShell tool's is, or as Bash's.)
NOT_FOLLOWED.update({
    'poetry run scc $(cat sub.txt) jobs/x.sh': ALLOW,
    'conda run -n base scc $(cat s)': ALLOW,
    'cmd /c @ssh scc qstat': ALLOW,
    'coproc X { ssh scc; }': ALLOW,
    'strace -f scc-submit x': ALLOW,
    "fish -c 'ssh scc1 qstat'": ALLOW,
    "nix-shell --run 'ssh scc1 qstat'": ALLOW,
    "echo 'ssh scc qstat' | fish": ALLOW,
    'fish <<EOF\nssh scc qstat\nEOF': ALLOW,
    "echo $'\\'' ; ssh h ; echo \\'": ALLOW,
    "echo $'\\'' ; scc submit jobs/a.sh ; echo \\'": ALLOW,
    "fish --command 'ssh h'": ALLOW,
    "fish --command='ssh h'": ALLOW,
    "fish -C 'ssh h'": ALLOW,
    "fish -d all -c 'ssh host'": ALLOW,
    "fish -p /tmp/p -c 'ssh host'": ALLOW,
    "fish -c'ssh h'": ALLOW,
    "fish -c 'echo hi' -c 'ssh h'": ALLOW,
    "fish -ic 'ssh h'": ALLOW,
    "tcsh -c '-x;ssh h'": ALLOW,
    "csh -c '-n;ssh h'": ALLOW,
    "echo 'ssh x' | fish -csource": ALLOW,
    "fish --profile-startup /tmp/p -c 'ssh x'": ALLOW,
})


# The PowerShell tool: its text, in any letter case, with quotes and backticks taken out
FOUND_POWERSHELL = [("wsl -e SSH scc", ASKS), ("wsl scc 'submit' x", ASKS), ("wsl s`sh scc qstat", ASKS),
                    ("Get-Date\rssh scc qstat", ASKS), ("powershell -EncodedCommand AAAA", ASKS),
                    ("S`sh scc qstat", ASKS), ("& 'SSH' scc qstat", ASKS), ("& \"SSH.exe\" scc qstat", ASKS),
                    ("Start-Process plink -ArgumentList '-batch me@scc1.bu.edu qstat'", ASKS)]


def _check(cases, want_fn):
    bad = []
    for command in cases:
        got, base = decide(HOOK, command), decide(BASELINE, command)
        problem = want_fn(command, got, base)
        if problem:
            bad.append(f"{command!r}: {problem}")
    assert not bad, "\n".join(bad)


@needs_bash
def test_everyday_commands_pass():
    _check(EVERYDAY, lambda c, got, base: None if got == ALLOW else f"{NAMES[got]} (1.3.1: {NAMES[base]})")
    bad = [c for c in EVERYDAY_POWERSHELL if decide(HOOK, c, "PowerShell") != ALLOW]
    assert not bad, bad


@needs_bash
def test_never_less_strict_than_1_3_1():
    """Every command in every list: at least as strict as the released guard, unless named."""
    corpus = list(dict.fromkeys(BLOCKED + ASK + ALLOWED + EVERYDAY + [c for c, _ in FOUND] + list(INTENDED_LOOSER)))

    def stricter_or_same(command, got, base):
        if command in INTENDED_LOOSER or command in NOT_FOLLOWED:
            return None
        return None if got >= base else f"{NAMES[got]}, but 1.3.1 said {NAMES[base]}"
    _check(corpus, stricter_or_same)


@needs_bash
def test_the_intended_changes_and_the_findings():
    bad = [f"{c!r}: {NAMES[decide(HOOK, c)]}" for c in INTENDED_LOOSER if decide(HOOK, c) != ALLOW]
    bad += [f"{c!r}: {NAMES[got]}, want {NAMES[want]}" for c, want in FOUND
            if c not in NOT_FOLLOWED and (got := decide(HOOK, c)) < want]
    bad += [f"PowerShell {c!r}: {NAMES[got]}, want {NAMES[want]}" for c, want in FOUND_POWERSHELL
            if (got := decide(HOOK, c, "PowerShell")) < want]
    assert not bad, "\n".join(bad)


@needs_bash
def test_constructed_evasions_are_recorded():
    """Their outcome is recorded: a change is reported (a warning), whichever way, not a failure."""
    changed = [f"{c!r}: {NAMES[got]} (recorded: {NAMES[want]})" for c, want in NOT_FOLLOWED.items()
               if (got := decide(HOOK, c)) != want]
    if changed:
        warnings.warn("constructed evasions decided differently:\n" + "\n".join(changed), stacklevel=1)


@needs_bash
@pytest.mark.parametrize("command", EVERYDAY_POWERSHELL)
def test_powershell_everyday(command):
    assert decide(HOOK, command, "PowerShell") == ALLOW


@needs_bash
def test_long_commands_never_less_strict_than_1_3_1():
    """Long commands within the parse limit (64 KB, under bash 3.2 too: awk reads them) are read in
    full: here-documents of code that names rsync, and commands after long quoted text."""
    limit = 65536
    py = "import subprocess\n# a copy with rsync, as the docs say\nprint('rsync -a src/ dst/')\n"
    big, mid = py * int(limit * 0.8 / len(py)), py * int(limit * 0.45 / len(py))
    cases = [
        (f"cat > tools/copy.py <<'EOF'\n{big}EOF\nssh scc qstat", BLOCK),
        (f"cat > tools/copy.py <<'EOF'\n{big}EOF", ALLOW),
        (f"cd $(git rev-parse --show-toplevel) && cat > tools/copy.py <<'EOF'\n{mid}EOF", ALLOW),
        (f"cd $(git rev-parse --show-toplevel) && cat > tools/copy.py <<'EOF'\n{big}EOF", ALLOW),
        (f": '{'a' * int(limit * 0.8)}'; ssh scc qstat", BLOCK),
        (f": '{'a' * int(limit * 0.45)}'; echo $(ssh scc qstat)", BLOCK),
    ]
    bad = []
    for command, want in cases:
        got, base = decide(HOOK, command), decide(BASELINE, command)
        if got != want or got < base and want != ALLOW:      # (1.3.1 under bash 3.2: past 24 KB, a text check)
            bad.append(f"{command[:50]!r}... ({len(command)} bytes): {NAMES[got]}, want {NAMES[want]} (1.3.1: {NAMES[base]})")
    assert not bad, "\n".join(bad)


@needs_bash
def test_the_relaxed_default_keeps_every_block_and_lets_everyday_commands_through():
    """Relaxed mode changes asks only: each block here stands, each everyday command passes, and
    an ask stays an ask or is let through."""
    bad = []
    for command, want in FOUND:
        if command in NOT_FOLLOWED:
            continue
        got, strict = decide(HOOK, command, strict=False), decide(HOOK, command)
        if (want == BLOCK and got != BLOCK) or got > strict:
            bad.append(f"{command!r}: {NAMES[got]} (strict: {NAMES[strict]}, listed: {NAMES[want]})")
    bad += [f"{c!r}: {NAMES[got]}" for c in EVERYDAY + list(INTENDED_LOOSER) if (got := decide(HOOK, c, strict=False)) != ALLOW]
    assert not bad, "\n".join(bad)
