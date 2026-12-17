"""scc-kit: prepare, submit and track BU SCC batch jobs from WSL, Linux and VS Code.

The ``scc`` command (``scc_kit.cli``) is the entry point. ``Job`` (``scc_kit.jobgen``) builds
job scripts from Python functions or shell commands; see ``scc new --help``.
"""

__version__ = "1.3.2"
# Where `uv tool install` gets the kit (shown by `scc doctor`, the README and the extension's
# install prompt): this version's wheel, as attached to its GitHub release. That is a tested,
# attested file (gh attestation verify), never whatever is on the default branch, and installing
# it needs no git (a fresh Mac has none).
RELEASES = "https://github.com/Keenan-Wood/scc-kit/releases/download"
INSTALL_SOURCE = f"{RELEASES}/v{__version__}/scc_kit-{__version__}-py3-none-any.whl"


def __getattr__(name):            # lazy: `import scc_kit` stays cheap for the CLI
    if name in ("Job", "Stop"):
        from . import jobgen
        return getattr(jobgen, name)
    raise AttributeError(name)


__all__ = ["Job", "Stop", "__version__"]
