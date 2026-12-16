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
    """As cli.main reads it: config's flags first, `task NAME -- SUBCOMMAND ...` split at --,
    and nothing left over: an unknown or renamed flag fails (review X2-9)."""
    argv = cli.config_flags_first(list(argv))
    rest = None
    if argv[:1] == ["task"] and "--" in argv:
        rest, argv = argv[argv.index("--") + 1:], argv[:argv.index("--")]
    try:
        cli.make_parser().parse_args(argv)
    except SystemExit as e:
        if e.code == 0:                       # --version and --help exit 0: accepted
            return
        raise AssertionError(f"scc {' '.join(argv)}: argparse refused it ({e.code})") from None
    if rest is not None:
        parses(rest)


@pytest.mark.parametrize("argv", [["submit", "--precheckX", "jobs/x.sh"], ["cancel", "123", "--yess"],
                                  ["config", "show", "--jsn"], ["watch", "--strt"], ["dashboard", "--opn"],
                                  ["task", "t", "--", "submit", "--yess", "jobs/x.sh"]])
def test_a_renamed_flag_fails_here(argv):
    with pytest.raises(AssertionError):
        parses(argv)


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


def test_the_json_the_extension_reads(tmp_path, monkeypatch, capsys):
    """X2-9: the keys of `scc config path --json` and the version line the extension reads."""
    monkeypatch.setenv("SCC_USER_CONFIG", str(tmp_path / "user.toml"))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["config", "path", "--json"]) == 0
    import json
    out = json.loads(capsys.readouterr().out)
    assert {"user", "project", "project_table", "user_win", "project_win"} <= set(out)
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code in (0, None)
    assert re.search(r"scc-kit (\S+)", capsys.readouterr().out)
    # the extension reads these keys of .scc/submit-check.json (written by scc-submit --precheck)
    assert all(k in EXT for k in ("check.script", "check.points", "check.warnings", "check.to"))


def test_install_lines_name_this_version():
    """X2-17: the README and walkthrough install lines name the current release's wheel, which
    is also INSTALL_SOURCE (no git needed)."""
    from scc_kit import INSTALL_SOURCE, __version__
    root = Path(__file__).resolve().parent.parent
    wheel = f"releases/download/v{__version__}/scc_kit-{__version__}-py3-none-any.whl"
    assert INSTALL_SOURCE.endswith(wheel)
    files = [root / "README.md", *sorted((root / "vscode" / "walkthrough").glob("install*.md"))]
    assert len(files) >= 3
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert wheel in text, f
        # every install of the kit, in a command line or in prose, names this release's wheel or
        # a placeholder: a leftover `uv tool install git+…@v1.2.0` fails here
        sources = [s for s in re.findall(r"uv tool install (?:--\S+ )*([^\s`)]+)", text)
                   if "scc-kit" in s or "scc_kit" in s]
        assert sources, f
        stale = [s for s in sources if not (wheel in s or "vX.Y.Z/scc_kit-X.Y.Z" in s or "<version>" in s)]
        assert not stale, (f, stale)
    ext = (root / "vscode" / "src" / "extension.js").read_text(encoding="utf-8")
    assert "releases/download/v${v}/scc_kit-${v}-py3-none-any.whl" in ext     # the extension's default


def test_the_extension_knows_the_shared_gpu_queues():
    """model.js counts your GPU share from the same queues as jobs.py (scc_info.SHARED_GPU_QUEUES)."""
    from scc_kit.scc_info import SHARED_GPU_QUEUES
    model = (Path(__file__).resolve().parent.parent / "vscode" / "src" / "model.js").read_text(encoding="utf-8")
    m = re.search(r"const SHARED_GPU_QUEUES = \[([^\]]*)\]", model)
    assert m and re.findall(r"'([^']+)'", m.group(1)) == SHARED_GPU_QUEUES
