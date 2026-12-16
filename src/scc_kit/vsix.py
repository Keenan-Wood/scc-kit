"""The VS Code extension (SCC Jobs): package it as a .vsix and install it with the `code` CLI.

The wheel carries a prebuilt scc_kit/data/scc-jobs.vsix (made by hatch_build.py from vscode/);
a source checkout builds it from vscode/ on demand. The extension's version is always the
package's. Standard library only; no Node or vsce. `build()` has no package imports, so the
build hook can load this file on its own.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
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


def _host_path(p: Path, code: list[str]) -> str:
    if in_wsl() and _via_cmd(code):
        return subprocess.run(["wslpath", "-w", str(p)], capture_output=True, text=True, check=True).stdout.strip()
    return str(p)


def _run_code(code: list[str], args: list[str]) -> subprocess.CompletedProcess:
    cwd = "/mnt/c" if _via_cmd(code) and os.path.isdir("/mnt/c") else None   # cmd.exe dislikes UNC cwd
    return subprocess.run(code + args, capture_output=True, text=True, cwd=cwd, encoding="utf-8", errors="replace")


def installed_version(code: list[str]) -> str | None:
    r = _run_code(code, ["--list-extensions", "--show-versions"])
    for line in r.stdout.splitlines():
        name, _, ver = line.strip().partition("@")
        if name.lower() == EXT_ID:
            return ver
    return None


def install(code: list[str]) -> tuple[bool, str]:
    from . import __version__
    v = vsix_file()
    if v is None:
        return False, "this installation has no extension package (scc-jobs.vsix)"
    r = _run_code(code, ["--install-extension", _host_path(v, code), "--force"])
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0 or "Failed" in out:
        return False, out
    return True, f"SCC Jobs {__version__} installed in VS Code. Reload open windows (Developer: Reload Window)."


def status() -> tuple[str, str | None]:
    """('ok' | 'outdated' | 'missing' | 'no-code', installed version)."""
    from . import __version__
    code = code_cmd()
    if not code:
        return "no-code", None
    v = installed_version(code)
    return ("ok" if v == __version__ else "outdated" if v else "missing"), v


def offer(mode: str = "ask") -> None:
    """After `scc init`: keep the extension current; ask before a first install."""
    if mode == "no":
        return
    state, ver = status()
    tag = "VS Code extension (SCC Jobs):"
    if state == "ok":
        print(f"{tag} up to date ({ver}).")
        return
    if state == "no-code":
        print(f"{tag} VS Code's `code` command wasn't found; install it later with: scc extension install")
        return
    if state == "missing" and mode == "ask":
        print(f"{tag} not installed. It shows jobs in the status bar and runs these commands from VS Code.")
        if not sys.stdin.isatty() or input("Install it now? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
            print("  Skipped. Later: scc extension install")
            return
    code = code_cmd()
    if code is None:
        return
    ok, msg = install(code)
    print(f"{tag} {msg if ok else 'NOT installed: ' + msg}")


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
        return {"ok": 0, "missing": 1, "outdated": 3, "no-code": 2}[state]
    if state == "no-code":
        print("✗ VS Code's `code` command wasn't found. In VS Code: Extensions view > ... > Install from VSIX, "
              f"and pick {vsix_file()}", file=sys.stderr)
        return 2
    code = code_cmd()
    if code is None:
        return 2
    ok, msg = install(code)
    print(("✓ " if ok else "✗ ") + msg)
    return 0 if ok else 1
