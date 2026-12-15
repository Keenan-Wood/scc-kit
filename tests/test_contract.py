"""The extension's scc command lines (vscode/src/extension.js) parse with the CLI's argparse
(review P-3): renaming a subcommand or flag on one side fails here, not in a user's window."""
import re
from pathlib import Path

import pytest

from scc_kit import cli

EXT = (Path(__file__).resolve().parent.parent / "vscode" / "src" / "extension.js").read_text(encoding="utf-8")
SAMPLE = {"d.file": "jobs/x.sh", "d.id": "123"}


def js_list(body):
    """A JavaScript array literal of strings and d.file/d.id -> Python strings."""
    out = []
    for item in re.findall(r"'[^']*'|\"[^\"]*\"|d\.\w+", body):
        out.append(SAMPLE[item] if item.startswith("d.") else item[1:-1])
    return out


def tasks():
    block = EXT[EXT.index("const TASKS = {"):EXT.index("\n};", EXT.index("const TASKS = {"))]
    found = {}
    for m in re.finditer(r"^\s*'?([\w-]+)'?: \{ label:(.*?)detail:", block, re.M | re.S):
        name, body = m.group(1), m.group(2)
        args = re.search(r"args: (?:d|\(\)) => \[(.*?)\]", body, re.S)
        wrap = re.search(r"wrap: \[(.*?)\]", body, re.S)
        found[name] = (js_list(args.group(1)), js_list(wrap.group(1)) if wrap else None)
    return found


def parses(argv):
    try:
        cli.make_parser().parse_known_args(argv)
    except SystemExit as e:
        if e.code == 0:                       # --version and --help exit 0: accepted
            return
        raise AssertionError(f"scc {' '.join(argv)}: argparse refused it ({e.code})") from None


def test_every_task_is_found():
    assert {"submit-check", "submit", "session", "queue", "fetch", "cancel", "status", "dashboard", "watch",
            "config", "doctor", "init", "new"} <= set(tasks())


@pytest.mark.parametrize("name", sorted(tasks()))
def test_task_command_lines_parse(name):
    args, wrap = tasks()[name]
    parses(args)
    if wrap is not None:
        flags = [w for w in wrap if w.startswith("--")]
        assert set(flags) <= {"--pause", "--nolog"}, flags
        parses(["task", *wrap, "--", *args])


@pytest.mark.parametrize("argv", [["--version"], ["config", "show", "--json"], ["config", "path", "--json"],
                                  ["watch", "--start"], ["keepalive"], ["extension", "install"]])
def test_background_command_lines_parse(argv):
    assert re.search(r"\[" + r",\s*".join(f"'{a}'" for a in argv) + r"\]", EXT), argv   # still used as written
    parses(argv)
