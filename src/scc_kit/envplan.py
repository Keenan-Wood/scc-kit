"""Where the project's SCC Python env gets built: the login node or a build job.

BU's login nodes are for light work (a process is stopped after 15 min of CPU time).
Installing prebuilt wheels is light (downloads and file copies); compiling a source
distribution is not. So `scc submit` installs wheels-only envs on the login node and
compiles in a short batch job that the submitted job waits for (`-hold_jid`).

This module predicts that choice from uv.lock alone, without contacting the SCC, for the
preview and the confirmation screen. The login node has the last word: it installs with
`uv sync --no-build`, and anything that would still need building goes to the build job.

    python -m scc_kit.envplan [ROOT]     # prints: login|job<TAB>summary
"""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

# Build backends that compile (Rust, C/C++ via CMake or Meson): the project itself then
# needs the build job. Pure-Python backends (hatchling, setuptools, flit, pdm, poetry,
# uv_build) build the project's own package in moments.
COMPILING_BACKENDS = ("maturin", "scikit_build_core", "mesonpy", "py_build_cmake", "enscons",
                      "setuptools_rust")
# The SCC's login and compute nodes run glibc 2.28 (AlmaLinux 8), x86_64.
MAX_GLIBC = (2, 28)
LEGACY_MANYLINUX = {"manylinux1": (2, 5), "manylinux2010": (2, 12), "manylinux2014": (2, 17)}


def wheel_fits_scc(filename: str) -> bool:
    """A wheel the SCC can install: pure Python, or manylinux x86_64 within glibc 2.28."""
    m = re.match(r".+-([^-]+)\.whl$", filename)
    if not m:
        return False
    for plat in m.group(1).split("."):
        if plat == "any":
            return True
        legacy = re.fullmatch(r"(manylinux1|manylinux2010|manylinux2014)_x86_64", plat)
        if legacy:
            return True
        tagged = re.fullmatch(r"manylinux_(\d+)_(\d+)_x86_64", plat)
        if tagged and (int(tagged.group(1)), int(tagged.group(2))) <= MAX_GLIBC:
            return True
    return False


def wheel_fits_python(filename: str, py: tuple[int, int] | None) -> bool:
    """A wheel the env's Python can use (py: (3, 12)); any wheel when py isn't known.
    Tags: py3/py2.py3 (any 3.x), pyXY (XY or later), cpXY with abi3 (XY or later), cpXY
    otherwise (exactly XY; free-threaded 't' builds don't fit a regular Python)."""
    if py is None:
        return True
    m = re.match(r".+-([^-]+)-([^-]+)-[^-]+\.whl$", filename)
    if not m:
        return False
    abis = m.group(2).split(".")
    for tag in m.group(1).split("."):
        t = re.fullmatch(r"(py|cp)(\d)(\d*)", tag)
        if not t or int(t.group(2)) != py[0]:
            continue
        minor = int(t.group(3)) if t.group(3) else None
        if t.group(1) == "py" and (minor is None or minor <= py[1]):
            return True
        if t.group(1) == "cp" and minor is not None:
            if "abi3" in abis and minor <= py[1]:
                return True
            if minor == py[1] and any(a in ("none", f"cp{py[0]}{minor}") for a in abis):
                return True
    return False


def python_version(root: Path) -> tuple[int, int] | None:
    """The env's Python from .python-version (as uv reads it), or None if it isn't pinned."""
    try:
        first = (root / ".python-version").read_text(encoding="utf-8").split()[0]
    except (OSError, IndexError):
        return None
    m = re.search(r"(\d+)\.(\d+)", first)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _wheel_name(w: dict) -> str:
    return w.get("filename") or (w.get("url") or w.get("path") or "").rsplit("/", 1)[-1]


def _is_project(pkg: dict) -> bool:
    src = pkg.get("source", {})
    return any(k in src for k in ("editable", "virtual")) or src.get("directory") == "."


def needs_compiling(lock: dict, py: tuple[int, int] | None = None) -> list[str]:
    """Packages of the env (without dev groups) that have no wheel the SCC can use (for the
    env's Python py, when it is pinned)."""
    packages = lock.get("package", [])
    by_name: dict[str, list[dict]] = {}
    for p in packages:
        by_name.setdefault(p["name"], []).append(p)
    todo = [p["name"] for p in packages if _is_project(p)]
    seen: set[str] = set()
    out: list[str] = []
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for p in by_name.get(name, []):
            todo += [d["name"] for d in p.get("dependencies", [])]
            if _is_project(p):
                continue
            src = p.get("source", {})
            if "git" in src or "path" in src or "directory" in src:
                out.append(name)                 # built from source by definition
            elif not any(wheel_fits_scc(_wheel_name(w)) and wheel_fits_python(_wheel_name(w), py)
                         for w in p.get("wheels", [])):
                out.append(name)
    return sorted(set(out))


def project_backend(root: Path) -> str:
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return ""
    return str(data.get("build-system", {}).get("build-backend", ""))


def plan(root: Path) -> tuple[str, str]:
    """('login' | 'job', a one-line summary). ('', '') without a uv.lock."""
    try:
        lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    except OSError:
        return "", ""
    except tomllib.TOMLDecodeError as e:
        return "login", f"uv.lock couldn't be read ({e}); the login node decides at submit"
    compile_ = needs_compiling(lock, python_version(root))
    backend = project_backend(root)
    if backend.split(".")[0] in COMPILING_BACKENDS:
        compile_ = [f"this project ({backend})"] + compile_
    if compile_:
        shown = ", ".join(compile_[:4]) + (f" and {len(compile_) - 4} more" if len(compile_) > 4 else "")
        return "job", f"needs compiling ({shown}): built by a build job that this job waits for"
    return "login", "prebuilt packages only: installed on the login node at submit"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    kind, summary = plan(Path(args[0] if args else "."))
    if kind:
        print(f"{kind}\t{summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
