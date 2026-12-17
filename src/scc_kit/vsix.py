"""The VS Code extension (SCC Jobs): package it as a .vsix and install it with the `code` CLI.

The wheel carries a prebuilt scc_kit/data/scc-jobs.vsix (made by hatch_build.py from vscode/);
a source checkout builds it from vscode/ on demand. The extension's version is always the
package's. Standard library only; no Node or vsce. `build()` has no package imports, so the
build hook can load this file on its own.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

HERE = Path(__file__).resolve().parent
PACKAGED = HERE / "data" / "scc-jobs.vsix"
SOURCE = HERE.parent.parent / "vscode"          # in a source checkout: <repo>/vscode
EXT_ID = "local.scc-status"
INCLUDE = ("package.json", "README.md", "src", "walkthrough")
CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension=".json" ContentType="application/json"/>
  <Default Extension=".js" ContentType="application/javascript"/>
  <Default Extension=".md" ContentType="text/markdown"/>
  <Default Extension=".txt" ContentType="text/plain"/>
  <Default Extension=".vsixmanifest" ContentType="text/xml"/>
</Types>
"""


def _manifest(pkg: dict, license: bool = False) -> str:
    a = lambda s: quoteattr(str(s))           # noqa: E731
    lic = ('\n    <Asset Type="Microsoft.VisualStudio.Services.Content.License" Path="extension/LICENSE.txt" Addressable="true"/>'
           if license else "")
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id={a(pkg["name"])} Version={a(pkg["version"])} Publisher={a(pkg["publisher"])}/>
    <DisplayName>{escape(pkg["displayName"])}</DisplayName>
    <Description xml:space="preserve">{escape(pkg["description"])}</Description>
    <Categories>{escape(",".join(pkg.get("categories", [])))}</Categories>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value={a(pkg["engines"]["vscode"])}/>
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value={a(",".join(pkg.get("extensionKind", [])))}/>
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code"/>
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true"/>{lic}
  </Assets>
</PackageManifest>
"""


def build(src: Path, out: Path, version: str) -> Path:
    """Zip the extension in `src` into the .vsix file `out`, with package.json's version set."""
    pkg = json.loads((src / "package.json").read_text(encoding="utf-8"))
    pkg["version"] = version
    lic = src.parent / "LICENSE"                    # the repository's license, next to vscode/
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("extension.vsixmanifest", _manifest(pkg, lic.is_file()))
        if lic.is_file():
            z.write(lic, "extension/LICENSE.txt")
        z.writestr("extension/package.json", json.dumps(pkg, indent=2) + "\n")
        for name in INCLUDE[1:]:
            p = src / name
            files = [p] if p.is_file() else sorted(q for q in p.rglob("*") if q.is_file()) if p.is_dir() else []
            for f in files:
                z.write(f, "extension/" + f.relative_to(src).as_posix())
    return out


def vsix_file() -> Path | None:
    """The .vsix of this version: packaged, or built from a source checkout into the user's
    cache (one file per version, rebuilt each time, instead of a new temp folder per call)."""
    if PACKAGED.is_file():
        return PACKAGED
    if (SOURCE / "package.json").is_file():
        from . import __version__
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "scc-kit"
        return build(SOURCE, cache / f"scc-status-{__version__}.vsix", __version__)
    return None


# ---------------------------------------------------------------- VS Code CLI
def in_wsl() -> bool:
    from ._common import in_wsl as common  # (imported here: hatch_build.py loads build() alone)
    return common()


# macOS: VS Code's own `code`, on PATH only after "Shell Command: Install 'code' command in PATH"
MAC_CODE = ("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
            "~/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code")


def code_cmd(system: str | None = None) -> list[str] | None:
    """The VS Code CLI as an argument list, or None. In WSL: Windows VS Code (through cmd.exe),
    which also serves folders opened through WSL. On macOS, VS Code's own when PATH has none."""
    if os.environ.get("SCC_CODE"):
        cmd = shlex.split(os.environ["SCC_CODE"])
        exe = shutil.which(cmd[0])
        return [exe] + cmd[1:] if exe else None
    if in_wsl():
        return ["cmd.exe", "/d", "/c", "code"] if shutil.which("cmd.exe") else None
    c = shutil.which("code")
    if c:
        return [c]
    if (system or sys.platform) == "darwin":
        for place in MAC_CODE:
            place = os.path.expanduser(place)
            if os.access(place, os.X_OK):
                return [place]
    return None


def _via_cmd(code: list[str]) -> bool:
    return os.path.basename(code[0]).lower() == "cmd.exe"


def _cmd_cwd(code: list[str]) -> str | None:
    return "/mnt/c" if _via_cmd(code) and os.path.isdir("/mnt/c") else None   # cmd.exe dislikes a UNC cwd


def _run_code(code: list[str], args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(code + args, capture_output=True, text=True, cwd=_cmd_cwd(code), encoding="utf-8",
                          errors="replace")


def windows_env(name: str) -> str | None:
    """From WSL: a Windows environment variable (TEMP, APPDATA), or None. cmd.exe /u writes it in
    UTF-16: without it, a pipe gets the console's code page, and C:\\Users\\Jörg breaks."""
    # (cmd.exe by its path where Windows' folders aren't on PATH: appendWindowsPath = false)
    cmd = "cmd.exe" if shutil.which("cmd.exe") or not os.path.isfile("/mnt/c/Windows/System32/cmd.exe") \
        else "/mnt/c/Windows/System32/cmd.exe"
    try:
        r = subprocess.run([cmd, "/d", "/u", "/c", f"echo %{name}%"], capture_output=True,
                           cwd=_cmd_cwd(["cmd.exe"]), timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    raw = r.stdout
    text = (raw.decode("utf-16-le", "replace") if b"\x00" in raw else raw.decode("utf-8", "replace")).strip()
    if r.returncode != 0 or not text or f"%{name}%".lower() in text.lower():
        return None
    return text


def _windows_copy(v: Path, code: list[str]) -> tuple[Path, str]:
    """From WSL: the vsix copied into a private folder in Windows' %TEMP%, as (that folder, the
    copy's C:\\ path). Windows VS Code's `code` refuses a \\\\wsl.localhost\\... path
    (ERR_UNC_HOST_NOT_ALLOWED) unless NODE_UNC_HOST_ALLOWLIST lets it, which a plain WSL terminal
    doesn't; setting that would loosen a VS Code security check, so the file goes to Windows."""
    temp = windows_env("TEMP")
    if temp is None:
        raise OSError("Windows' %TEMP% folder couldn't be found through cmd.exe")
    unix = subprocess.run(["wslpath", "-u", temp], capture_output=True, text=True, check=True,
                          timeout=20).stdout.strip()
    folder = Path(tempfile.mkdtemp(prefix="scc-kit-vsix.", dir=unix))
    try:
        copy = folder / v.name
        shutil.copy(v, copy)
        win = subprocess.run(["wslpath", "-w", str(copy)], capture_output=True, text=True, check=True,
                             timeout=20).stdout.strip()
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder, win


def by_hand() -> str:
    """How to install the extension without the `code` command."""
    out = "/mnt/c/Users/YOU/Downloads" if in_wsl() else "~/Downloads"
    return (f"To install it by hand: scc extension build --out {out}, then in VS Code: Extensions view > "
            "... > Install from VSIX..., pick that file, and Developer: Reload Window.")


def _error_line(out: str) -> str:
    """The line of the `code` command's output that says what went wrong."""
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    hits = [x for x in lines if "error" in x.lower() or "failed" in x.lower()]
    return hits[0] if hits else lines[-1] if lines else "(no output)"


def installed_version(code: list[str]) -> str | None:
    r = _run_code(code, ["--list-extensions", "--show-versions"])
    for line in r.stdout.splitlines():
        name, _, ver = line.strip().partition("@")
        if name.lower() == EXT_ID:
            return ver
    return None


def install(code: list[str]) -> tuple[bool, str]:
    """Install this version's extension with VS Code's `code` command, and check that VS Code
    then lists it: (installed, a message; on failure the command's error and the manual route)."""
    from . import __version__
    v = vsix_file()
    if v is None:
        return False, "this installation has no extension package (scc-jobs.vsix)"
    folder = None
    try:
        arg = str(v)
        if in_wsl() and _via_cmd(code):
            try:
                folder, arg = _windows_copy(v, code)
            except (OSError, subprocess.SubprocessError) as e:
                return False, f"couldn't copy the extension to a Windows folder for VS Code ({e}). {by_hand()}"
        r = _run_code(code, ["--install-extension", arg, "--force"])
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0 or "Failed" in out:
        return False, f"VS Code's code command failed: {_error_line(out)}. {by_hand()}"
    got = installed_version(code)
    if got != __version__:
        return False, (f"VS Code's code command reported success, but VS Code lists SCC Jobs {got or 'as not installed'}, "
                       f"not {__version__} ({_error_line(out)}). {by_hand()}")
    return True, f"SCC Jobs {__version__} installed in VS Code. Reload open windows (Developer: Reload Window)."


# ---------------------------------------------------------------- the user's keybindings.json
OLD_KEYBINDINGS_FIX = (
    "They stopped working when the project moved to this kit, and they override the extension's Ctrl+Alt+S: "
    "remove them (Preferences: Open Keyboard Shortcuts (JSON); the kit never edits that file). For the other "
    "commands, bind scc.openSession, scc.refresh, scc.status, scc.watch, scc.fetch, scc.cancelJob or "
    "scc.openDashboard instead.")


def keybindings_path() -> Path | None:
    """The user's VS Code keybindings.json (SCC_VSCODE_KEYBINDINGS overrides it, for tests), or None.
    From WSL it is Windows VS Code's, under %APPDATA%."""
    if os.environ.get("SCC_VSCODE_KEYBINDINGS"):
        return Path(os.environ["SCC_VSCODE_KEYBINDINGS"])
    if in_wsl():
        appdata = windows_env("APPDATA")
        if appdata is None:
            return None
        try:
            base = subprocess.run(["wslpath", "-u", appdata], capture_output=True, text=True, check=True,
                                  timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
        return Path(base) / "Code" / "User" / "keybindings.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Code" / "User" / "keybindings.json"
    if os.name == "nt":
        return Path(os.environ["APPDATA"]) / "Code" / "User" / "keybindings.json" if os.environ.get("APPDATA") else None
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Code" / "User" / "keybindings.json"


def jsonc(text: str) -> object | None:
    """VS Code's JSON (comments, trailing commas), parsed; None if it isn't valid even so."""
    from .init import strip_jsonc
    try:
        return json.loads(strip_jsonc(text))
    except ValueError:
        return None


def old_task_keybindings(path: Path | None = None) -> list[tuple[str, str]]:
    """(key, task) of the user's VS Code keybindings that run the old kit's tasks (init.OLD_TASKS)."""
    from .init import OLD_TASKS
    path = keybindings_path() if path is None else path
    if path is None:
        return []
    try:
        data = jsonc(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        return []
    found = []
    for b in data if isinstance(data, list) else []:
        if not isinstance(b, dict) or b.get("command") != "workbench.action.tasks.runTask":
            continue
        args = b.get("args")
        task = args.get("task") if isinstance(args, dict) else args
        if isinstance(task, str) and task in OLD_TASKS:
            found.append((str(b.get("key", "?")), task))
    return found


def describe_old_keybindings(found: list[tuple[str, str]]) -> str:
    return "your VS Code keybindings.json runs the old kit's tasks: " + ", ".join(f'{k} "{t}"' for k, t in found)


def _ver(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def status() -> tuple[str, str | None]:
    """('ok' | 'outdated' | 'newer' | 'missing' | 'no-code', installed version). A newer one
    (another WSL distribution's kit, say) is never downgraded on its own."""
    from . import __version__
    code = code_cmd()
    if not code:
        return "no-code", None
    v = installed_version(code)
    if v is None:
        return "missing", None
    if v == __version__:
        return "ok", v
    return ("newer" if _ver(v) > _ver(__version__) else "outdated"), v


def offer(mode: str = "ask") -> str | None:
    """After `scc init`: keep the extension current; ask before a first install. Returns what
    went wrong, for `scc init` to print last (where it isn't missed), or None."""
    if mode == "no":
        return None
    state, ver = status()
    tag = "VS Code extension (SCC Jobs):"
    if state == "ok":
        print(f"{tag} up to date ({ver}).")
        return None
    if state == "newer":
        from . import __version__
        print(f"{tag} {ver}, newer than this kit ({__version__}): left as it is (README, Upgrading).")
        return None
    if state == "no-code":
        print(f"{tag} VS Code's `code` command wasn't found; install it later with: scc extension install")
        return None
    if state == "missing" and mode == "ask":
        print(f"{tag} not installed. It shows jobs in the status bar and runs these commands from VS Code.")
        if not sys.stdin.isatty() or input("Install it now? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
            print("  Skipped. Later: scc extension install")
            return None
    code = code_cmd()
    if code is None:
        return None
    ok, msg = install(code)
    if ok:
        print(f"{tag} {msg}")
        return None
    old = f" (VS Code still has {ver}, which may lack the kit's commands)" if state == "outdated" else ""
    return f"the VS Code extension wasn't installed{old}: {msg}"


def run(a) -> int:
    from . import __version__
    if a.action == "build":
        out = Path(a.out or ".") / f"scc-status-{__version__}.vsix"
        if not (SOURCE / "package.json").is_file():
            if PACKAGED.is_file():
                shutil.copy(PACKAGED, out)
                print(out)
                return 0
            print("✗ no extension source (vscode/) or package here", file=sys.stderr)
            return 1
        print(build(SOURCE, out, __version__))
        return 0
    state, ver = status()
    if a.action == "check":
        print(f"{EXT_ID}: installed {ver or 'no'}; scc-kit is {__version__}")
        return {"ok": 0, "missing": 1, "outdated": 3, "newer": 3, "no-code": 2}[state]
    if state == "no-code":
        print(f"✗ VS Code's `code` command wasn't found. {by_hand()}", file=sys.stderr)
        return 2
    code = code_cmd()
    if code is None:
        return 2
    ok, msg = install(code)
    print(("✓ " if ok else "✗ ") + msg)
    return 0 if ok else 1
