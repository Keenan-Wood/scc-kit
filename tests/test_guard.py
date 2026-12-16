"""The Claude Code guard hook (templates/scc-guard.sh): blocks commands that reach the SCC,
however they're spelled, and lets everything else through (review S-1)."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / "src" / "scc_kit" / "data" / "templates" / "scc-guard.sh"
# By full path: on Windows, a bare "bash" finds System32's WSL launcher before Git Bash on PATH.
BASH = shutil.which("bash")
needs_bash = pytest.mark.skipif(not BASH, reason="needs bash")


def guard(command, tool="Bash"):
    payload = json.dumps({"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": tool,
                          "tool_input": {"command": command, "description": "ssh rsync scc submit"}})
    return subprocess.run([BASH, str(HOOK)], input=payload, capture_output=True, text=True, encoding="utf-8")


BLOCKED = [
    "ssh scc qstat",
    "ssh -O check scc",
    "/usr/bin/ssh scc true",
    "scp a scc:/projectnb/x",
    "rsync -az ./ scc:/projectnb/lab/x/",
    "qsub jobs/x.sh",
    "qdel 123",
    "scc submit jobs/x.sh",
    "scc submit jobs/x.sh --yes",
    "~/.local/bin/scc submit jobs/x.sh",
    "$HOME/.local/bin/scc queue",
    "scc config --user set host x",
    "scc config set project otherlab",
    "scc config edit",
    "scc cancel 123 --yes",
    "scc fetch",
    "scc session",
    "scc watch --start",
    "scc cluster",
    "scc task submit jobs/x.sh",
    "scc init --yes",
    "uv run scc submit jobs/x.sh",
    "uv run --with foo scc fetch",
    "uvx scc-kit submit jobs/x.sh",
    "uvx --from scc-kit scc queue",
    "uv tool run --from scc-kit scc fetch",
    "python3 -m scc_kit submit jobs/x.sh",
    "python3.12 -I -m scc_kit queue",
    "python -Im scc_kit cancel 1",
    "python3 -m scc_kit.jobs watch",
    "python3 -m scc_kit.jobs mark-fetched --ids 1",
    "wsl.exe -e ssh scc",
    "wsl.exe -d Ubuntu -e bash -lc 'scc submit jobs/x.sh --yes'",
    "wsl -- scc queue",
    "bash -c 'ssh scc qstat'",
    "bash -lc \"cd /x && scc submit jobs/x.sh\"",
    "sh -c 'true; qsub x.sh'",
    "eval 'ssh scc'",
    "cd x && ssh scc",
    "true; scc fetch",
    "ls | xargs -I{} ssh {}",
    r"find . -name x -exec scp {} scc:/x \;",
    "timeout 30 ssh scc true",
    "env -i PATH=/usr/bin ssh scc",
    "nohup scc watch &",
    "FOO=1 scc submit x",
    "GIT_SSH_COMMAND='ssh -i k' git push",
    "git -c core.sshCommand='ssh -i k' fetch",
    "echo $(ssh scc qstat)",
    "echo \"$(scc queue)\"",
    "x=`ssh scc hostname`",
    "bash /home/me/.local/share/uv/tools/scc-kit/lib/python3.12/site-packages/scc_kit/data/engine/scc-submit --yes x",
    "sudo -u me ssh scc",
    "(cd x; rsync -a . scc:/y)",
]

ALLOWED = [
    "scc status",
    "scc preview jobs/x.sh",
    "scc new jobs/x.py",
    "scc config",
    "scc config show",
    "scc config path",
    "scc doctor",
    "scc pool status --units jobs/x.units",
    "scc dashboard",
    "python3 -m scc_kit.jobs status",
    "python3 -m pytest -q tests/test_guard.py",
    "grep -E 'ssh|rsync|qsub' src/scc_kit/*.py",
    "grep -rn \"scc submit\" README.md",
    "git commit -m 'fix ssh; scc submit wording'",
    "echo 'run: scc submit jobs/x.sh'",
    "cat ~/.ssh/config",
    "command -v rsync",
    "which ssh",
    "man ssh",
    "ls -la ~/.ssh",
    "wsl.exe -e bash -lc 'cd /x && PYTHONPATH=src python -m pytest -q'",
    "wsl.exe -e scc status",
    "uv run pytest",
    "node vscode/test/model.test.js",
    "sed -n 's/ssh/SSH/p' notes.txt",
    "rg 'qdel' src",
    "bash scripts/build.sh",
    "bash -n src/scc_kit/data/engine/scc-submit",              # a syntax check runs nothing
    # a $(...) inside double quotes ends at its own ')'; what follows is an argument
    "sed -n \"$(grep -n 'ntasks=1' src/scc_kit/data/engine/scc-lib.sh | cut -d: -f1),+75p\" src/scc_kit/data/engine/scc-lib.sh",
    "echo \"$(date) `hostname`\" ssh-notes.txt",
    # brace expansion is part of a word, not a command group
    "shellcheck -x src/scc_kit/data/engine/scc-{submit,preview,task,env} src/scc_kit/data/engine/scc-lib.sh",
    "{ echo a; echo b; } > out.txt",
    "cd \"\" ; ls src/",                                       # empty words and folders
    "wsl.exe -e bash -lc 'cd \"$(wslpath \"$0\")\" && python -m pytest -q' \"$(pwd -W)\"",
    "printf '%s\\n' 'a|ssh'",
    # here-documents are data (Claude writes files and commit messages this way)
    "python - <<'EOF'\nprint('wsl.exe -e ssh; `scc submit`')\nssh scc\nEOF",
    "cat > notes.md <<EOF\nrun scc fetch | qsub x\nEOF\nls",
    "git commit -q -F - <<'MSG'\nGuard: block ssh, qsub and scc submit\nMSG",
    "git commit -m \"$(cat <<'EOF'\nssh and rsync wording\nEOF\n)\"",
    "cat <<-EOF\n\tssh scc\n\tEOF",
]

BLOCKED += [
    "cat > x <<'EOF'\nssh in the body is data\nEOF\nssh scc",          # but a command after it is not
    "python - <<EOF && scc fetch\nprint(1)\nEOF",
    "echo \"$(cat x; ssh scc qstat) done\"",                    # inside the substitution: still checked
    "echo \"a $(echo \"$(scc queue)\")\"",
    "{ echo a; ssh scc qstat; }",                                # a command group is still checked
    "true && { scc fetch; }",
    # review C2-1: a line continuation is not a word
    "scc \\\n  submit jobs/x.sh",
    "~/.local/bin/scc \\\n  submit jobs/x.sh",
    "uv run \\\n  scc submit jobs/x.sh",
    "wsl.exe -d Ubuntu -e bash -lc \\\n  'cd ~/proj && scc fetch'",
    "python3 -m scc_kit \\\n  queue",
    "timeout 60 \\\n  ssh scc qstat",
    "echo \"a\\\nb\" && ssh scc",
    # review C2-2: a comment (with an apostrophe, or a <<) is skipped, not read as a quote
    "# Let's check the queue\nwsl scc queue",
    "# it's ready\nuv run scc submit jobs/x.sh",
    "cd ~/proj # the user's project\nbash -lc 'scc fetch'",
    "# Let's look at the queue\nssh scc qstat -u $USER",
    "# see <<EOF\nssh scc qstat",
    # review C2-3: uv's own options, and uv run -m
    "uv --directory ~/proj run scc submit jobs/x.sh",
    "uv --project ~/proj run scc queue",
    "uv -q run scc fetch",
    "uv run -m scc_kit submit jobs/x.sh",
    "uv run --module scc_kit fetch",
    "uv run --module=scc_kit fetch",
    # review C2-4: wrapper options with values, shells fed a here-document, arithmetic
    "env -u DISPLAY ssh scc qstat",
    "env -C /tmp scc submit jobs/x.sh",
    "env -S 'ssh scc qstat'",
    "stdbuf -o 0 ssh scc qstat",
    "bash -O extglob -c 'ssh scc qstat'",
    "bash -c -- 'scc fetch'",
    "bash <<'EOF'\nssh scc qstat\nEOF",
    "sh -s <<'EOF'\ncd x\nscc submit jobs/x.sh\nEOF",
    "(( m = 1 << 3 ))\nssh scc qstat",
    "echo $(( 1 << 2 ))\nssh scc qstat",
    "function f { ssh scc qstat; }; f",
    "coproc ssh scc qstat",
    # review C2-12: these change setup or settings
    "scc extension install",
]

# Commands the guard can't follow: it asks the user (JSON "ask"), and doesn't let them through
ASK = [
    "tmux new -d 'scc fetch'",
    "screen -dm ssh scc",
    "powershell.exe -Command \"wsl scc fetch\"",               # not sh syntax: the tripwire
    "powershell -EncodedCommand ZQBjAGgAbwA=",
    "$(which scc) submit jobs/x.sh",                             # names made at run time
    "\"$(command -v scc)\" fetch",
    "a=ss; ${a}h scc",
    "$'ssh' scc",
    "\"$PY\" -m scc_kit submit jobs/x.sh",
    "wsl.exe -e bash \"$(wslpath -a x/make-project.sh)\" p u",     # a script named at run time
    "\"$(command -v ~/.local/bin/scc)\" fetch",                  # a / inside the substitution
    "bash \"$(ls ~/.local/share/x/engine/scc-sub*)\" jobs/x.sh",
    "${SCC:-/usr/bin/scc} fetch",
    "\"`which /x/scc`\" fetch",
    "{ssh,scc} qstat",                                           # brace expansion: ssh scc qstat
    "~/.local/bin/sc? fetch",                                    # globs
    "/usr/bin/ss? scc qstat",
    "bash ~/.local/share/x/engine/scc-sub* jobs/x.sh",
    "bash <<< 'ssh scc qstat'",
    "echo 'unterminated",                                        # bash would refuse it: misread
    "make deploy ssh",                                           # tripwire: an unquoted argument
]
BLOCKED.append("parallel ssh {} qstat ::: scc")
BLOCKED += [
    # 1.2.0: command strings these programs run are parsed (review C2-4)
    "watch -n 30 'ssh scc qstat'",
    "watch ssh scc qstat",
    "flock /tmp/l ssh scc qstat",
    "flock /tmp/l -c 'scc fetch'",
    "script -qc 'ssh scc qstat' /dev/null",
    "cmd.exe /c ssh scc qstat",
    "cmd /C wsl scc queue",
    ">/dev/null ssh scc qstat",                                   # a redirection's target is a file
    "2>&1 scc fetch",
    "tee >(ssh scc qstat) < x",                                   # process substitution: a command
    "git config core.sshCommand 'ssh -i k'",                     # C2-18: config keys still count
]
ALLOWED += [
    "python3 -m scc_kit.jobs cancel --id 5 --check",             # C2-18: read-only
    "git log --grep=sshCommand",
    "git commit -m 'document GIT_SSH_COMMAND'",
    "cat < src/scc_kit/data/engine/scc-submit",                   # a redirection's target is data
    "wc -l < ssh",
    "ls > ssh.txt 2>&1",
]

ALLOWED += [
    "git commit -F - <<'EOF'\nfix ssh and qsub handling; scc submit wording\nEOF",
    "git commit -m \"Guard: ssh, qsub\" -m \"scc submit wording\"",
    "# a comment about ssh and scc submit\nls",
    "# Let's list the files\nls -la",
    "ls \\\n  -la",
    "echo $(( 1 << 3 ))",
    "(( n = 1 << 3 )); echo $n",
    "watch -n 5 nvidia-smi",
    "tmux new -d 'python train.py'",
    "shellcheck -S warning -x src/scc_kit/data/engine/scc-submit",   # an engine script as data
    "pytest -k 'qsub and ssh'",
    "uv run --group dev python -m pytest -q",
    "MSYS_NO_PATHCONV=1 wsl.exe -e bash -lc 'cd \"$(wslpath \"$0\")\" && UV_PROJECT_ENVIRONMENT=/tmp/v "
    "~/.local/bin/uv run -q --group dev python -m pytest -q' \"$(pwd -W)\"",
    "python - <<'EOF'\nimport subprocess\nsubprocess.run(['ls'])\nEOF",
    "x=$(date); echo \"$x\"",
    "\"$(git rev-parse --show-toplevel)/scripts/lint.sh\" -q",     # only the folder is made at run time
    "\"${HOME}/bin/tool\" --help",
    "[ -d x ] && ls x/*.sh",                                     # the test commands; globs as data
    "[[ $f == *.sh ]] && echo \"$f\"",
    "f() { ls; }; { echo a; } > out.txt",
    # the extension's integration test runs without a prompt (CLAUDE.md's checks)
    "node vscode/test/run-local.js",
    "node vscode/test/run-local.js \"$TMP/it1\"",
    "node vscode/test/run-local.js C:/Users/me/AppData/Local/Temp/it1 && echo done",
    "xvfb-run -a node vscode/test/run-ci.js",
    "MSYS_NO_PATHCONV=1 wsl.exe --cd \"$(pwd -W)\" -e bash vscode/test/make-project.sh \"$W/proj\" \"$W/udd\"",
]


def decision(r):
    """'ask' when the hook asked Claude Code to ask the user, else ''."""
    try:
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
    except (ValueError, KeyError, TypeError):
        return ""


@needs_bash
@pytest.mark.parametrize("command", BLOCKED)
def test_blocks(command):
    r = guard(command)
    assert r.returncode == 2 and "SCC kit guard" in r.stderr, (command, r.returncode, r.stdout, r.stderr)
    assert ".claude/skills/scc-jobs/SKILL.md" in r.stderr and ".claude/scc.md" not in r.stderr


@needs_bash
@pytest.mark.parametrize("command", ASK)
def test_asks_when_it_cant_tell(command):
    r = guard(command)
    assert r.returncode == 0 and decision(r) == "ask", (command, r.returncode, r.stdout, r.stderr)


@needs_bash
@pytest.mark.parametrize("command", ALLOWED)
def test_allows(command):
    r = guard(command)
    assert r.returncode == 0 and decision(r) == "", (command, r.stdout, r.stderr)


@needs_bash
def test_setup_commands_get_their_own_reason():
    """C2-12: init, extension and config set change setup or settings; they don't contact the SCC."""
    assert "changes this project's or the user's setup" in guard("scc init --yes").stderr
    assert "changes this project's or the user's settings" in guard("scc config set host x").stderr
    assert "contacts the SCC" in guard("scc fetch").stderr


@needs_bash
def test_other_tools_pass_and_unreadable_input_is_blocked():
    """C2-6: a Bash call the guard can't read is blocked (fail closed), not waved through."""
    assert guard("ssh scc", tool="Read").returncode == 0
    for bad in ("not json", '{"tool_name": "Bash", "tool_input": {}}', '{"tool_name": "Bash", "tool_input": {"command": "ssh'):
        r = subprocess.run([BASH, str(HOOK)], input=bad, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 2 and "couldn't be read" in r.stderr, bad


@needs_bash
def test_a_large_command_is_checked_in_time():
    """C2-5: a heredoc of tens of KB took a minute (and a timed-out hook lets the command run)."""
    import time
    body = "a line about ssh, qsub and scc submit, written to a file\n" * 1200      # ~67 KB
    t0 = time.time()
    r = guard(f"cat > notes.md <<'EOF'\n{body}EOF\nssh scc qstat")
    took = time.time() - t0
    assert r.returncode in (0, 2) and took < 10, f"over the limit (tripwire only): {took:.1f} s"
    assert r.returncode == 2 or decision(r) == "ask"            # the ssh after it is never let through
    r = guard(f"cat > notes.md <<'EOF'\n{body[:20000]}EOF\nls")  # under the limit (24 KB on bash 3.2)
    assert r.returncode == 0 and decision(r) == "", r.stdout     # parsed: the body is data


@needs_bash
def test_the_repos_dev_guard_never_prompts_and_lets_nothing_through(tmp_path):
    """.claude/hooks/dev-guard.sh (this repository's hook while developing the kit): the guard's
    blocks stand, and what it would ask about is blocked too (PowerShell commands included)."""
    root = HOOK.parents[4]
    dev = root / ".claude" / "hooks" / "dev-guard.sh"

    def run(command=None, tool="Bash", raw=None, project=root):
        payload = raw if raw is not None else json.dumps({"tool_name": tool, "tool_input": {"command": command}})
        return subprocess.run([BASH, str(dev)], input=payload, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)})
    for command in BLOCKED[:20] + ["wsl.exe -e uv run scc submit jobs/x.sh"]:
        r = run(command)
        assert r.returncode == 2 and "SCC kit guard" in r.stderr and r.stdout == "", (command, r.returncode, r.stderr)
    for command in ASK:
        r = run(command)
        assert r.returncode == 2 and "where the guard would ask" in r.stderr and r.stdout == "", (command, r.stderr)
        assert '\\"' not in r.stderr, r.stderr                        # the reason's JSON escapes undone
    for command in ALLOWED[:20]:
        r = run(command)
        assert r.returncode == 0 and r.stdout == r.stderr == "", (command, r.stdout, r.stderr)
    assert run("ssh scc qstat", tool="PowerShell").returncode == 2
    assert run("Get-ChildItem", tool="PowerShell").returncode == 0
    assert run(raw="not json").returncode == 2
    other = tmp_path / "repo"                                         # a copy, so the switch is its own
    (other / HOOK.relative_to(root)).parent.mkdir(parents=True)
    shutil.copy(HOOK, other / HOOK.relative_to(root))
    (other / ".claude").mkdir()
    r = run("$(which scc) submit jobs/x.sh", project=other)
    assert r.returncode == 2 and "would ask" in r.stderr
    (other / ".claude" / "full-guard").touch()                        # the switch to the full guard
    r = run("$(which scc) submit jobs/x.sh", project=other)
    assert r.returncode == 0 and '"ask"' in r.stdout, r.stdout         # its prompt, as in users' projects
    r = run("$(which scc) submit jobs/x.sh", project=tmp_path / "none")
    assert r.returncode == 2 and "guard failed" in r.stderr, r.stderr  # no guard there: stopped


AWKS = sorted({p for p in map(shutil.which, ("awk", "mawk", "gawk", "nawk", "original-awk")) if p})


@pytest.mark.skipif(not AWKS, reason="needs awk")
@pytest.mark.parametrize("awk", AWKS)
def test_the_awk_unescaping_matches_the_bash_one(awk, tmp_path):
    """Under bash 3.2 the guard undoes the JSON escapes with awk (bash 3.2's ${s//a/b} is
    quadratic); the result must be the bash replacements', escape for escape."""
    import random
    import re
    prog = tmp_path / "unescape.awk"                     # a file: no command-line quoting on Windows
    prog.write_text(re.search(r"LC_ALL=C awk '\n([^']*)'", HOOK.read_text(encoding="utf-8")).group(1))

    def bash_way(s):                                    # the ${s//a/b} chain, in Python
        s = s.replace("\\\\", "\x01")
        for a, b in (("\\n", "\n"), ("\\t", "\t"), ("\\r", "\r"), ('\\"', '"'), ("\\/", "/"),
                     ("\\b", " "), ("\\f", " ")):
            s = s.replace(a, b)
        return re.sub(r"\\u[0-9a-fA-F]{4}", " ", s).replace("\x01", "\\")
    rnd = random.Random(7)
    alphabet = ['\\', '"', "/", "n", "t", "u", "0", "0", "7", "e", "f", "b", "a", " ", "\n", "\t", "\x01", "\x07", "é"]
    bodies = [r'echo \"a\\\\\" ; ssh \/x\u0007\t\b\f\r\n end', r"\\\\n \\\\u0041 \x41 \' \u00zz"]
    for _ in range(200):
        text = "".join(rnd.choice(alphabet) for _ in range(rnd.randrange(1, 40)))
        bodies.append(json.dumps(text, ensure_ascii=rnd.random() < 0.5)[1:-1])
    for body in bodies:
        r = subprocess.run([awk, "-f", str(prog)], input=body.encode(), capture_output=True, env={**os.environ, "LC_ALL": "C"})
        assert r.returncode == 0 and r.stdout.decode("utf-8", "surrogateescape") == bash_way(body), body


@needs_bash
def test_a_long_command_full_of_escapes_is_checked_in_time():
    """A heredoc writing JSON: an escape every few bytes (a quadratic unescaping took minutes)."""
    import time
    data = json.dumps([{"name": f"run {i}", "path": f"C:\\data\\{i}", "note": 'a "quoted" word'} for i in range(1500)])
    cmd = f"cat > runs.json <<'EOF'\n{data}\nEOF\nssh scc qstat"
    assert len(json.dumps(cmd)) > 120_000
    t0 = time.time()
    r = guard(cmd)
    took = time.time() - t0
    assert r.returncode == 2 or decision(r) == "ask"            # the ssh after it is never let through
    assert took < 10, f"{len(cmd)} bytes took {took:.1f} s"


@needs_bash
def test_json_escapes_are_read_as_the_command_has_them():
    """The command's JSON escapes are undone as Claude Code made them (bash 4+: a chain of
    whole-string replacements; bash 3.2: the same in awk): cases where a wrong reading would
    change the answer."""
    def raw(body):
        payload = '{"tool_name": "Bash", "tool_input": {"command": "' + body + '"}}'
        return subprocess.run([BASH, str(HOOK)], input=payload, capture_output=True, text=True, encoding="utf-8")
    assert raw(r"\/usr\/bin\/ssh scc qstat").returncode == 2                  # \/ is /
    assert raw(r'echo \"a\\\\\" ; ssh scc qstat').returncode == 2             # echo "a\\" ; ssh ...
    r = raw(r'echo \"ssh scc\\\" still quoted\"')                             # echo "ssh scc\" still quoted"
    assert r.returncode == 0 and decision(r) == "", r.stdout
    r = raw(r"ls\u0007\t-la\r\nls \\\\x")                                     # controls, tab, CR, newline, \\
    assert r.returncode == 0 and decision(r) == "", r.stdout


@needs_bash
def test_a_command_at_the_parse_limit_is_checked_in_time():
    """M-11: the longest command the guard parses in full (less under bash 3.2, macOS's
    /bin/bash, which parses slower) takes well under the hook's 30 s timeout."""
    import time
    major = int(subprocess.run([BASH, "-c", "echo ${BASH_VERSINFO[0]}"], capture_output=True, text=True).stdout)
    limit = 24576 if major < 4 else 65536
    head, tail = "cat > notes.md <<'EOF'\n", "\nEOF\nls"
    body = ("a line about ssh, qsub and scc submit, written to a file\n" * 2000)[: limit - len(head) - len(tail)]
    cmd = head + body + tail
    assert len(cmd) == limit
    t0 = time.time()
    r = guard(cmd)
    took = time.time() - t0
    assert r.returncode == 0 and decision(r) == "", r.stdout     # parsed: the body is data
    assert took < 10, f"{len(cmd)} bytes took {took:.1f} s under bash {major}"


@needs_bash
def test_powershell_commands_get_the_tripwire():
    """C2-8: the PowerShell tool is outside the Bash rules; the guard checks its text."""
    r = guard("wsl scc fetch", tool="PowerShell")
    assert r.returncode == 0 and decision(r) == "ask", r.stdout
    r = guard("Get-ChildItem jobs", tool="PowerShell")
    assert r.returncode == 0 and decision(r) == "", r.stdout
