"""scc-kit: prepare, submit and track BU SCC batch jobs from WSL and VS Code.

The ``scc`` command (``scc_kit.cli``) is the entry point. ``Job`` (``scc_kit.jobgen``) builds
job scripts from Python functions or shell commands; see ``scc new --help``.
"""

__version__ = "1.1.1"
# Where `uv tool install` gets the kit (shown by `scc doctor`, the README and the extension's
# install prompt): this version's release tag on GitHub, over HTTPS, so an install or upgrade
# gets a tested release, never whatever is on the default branch.
REPO = "git+https://github.com/Keenan-Wood/scc-kit"
INSTALL_SOURCE = f"{REPO}@v{__version__}"


def __getattr__(name):            # lazy: `import scc_kit` stays cheap for the CLI
    if name in ("Job", "Stop"):
        from . import jobgen
        return getattr(jobgen, name)
    raise AttributeError(name)


__all__ = ["Job", "Stop", "__version__"]
