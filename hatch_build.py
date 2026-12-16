"""Hatch build hook: package the VS Code extension (vscode/) into the wheel as
scc_kit/data/scc-jobs.vsix, with the package's version, so installing or upgrading the
kit always brings the matching extension (`scc extension install`)."""
import importlib.util
import re
import tempfile
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        root = Path(self.root)
        src = root / "vscode"
        if not (src / "package.json").is_file():
            return                                  # building from an sdist without the source
        spec = importlib.util.spec_from_file_location("_scc_vsix", root / "src" / "scc_kit" / "vsix.py")
        vsix = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(vsix)
        init = (root / "src" / "scc_kit" / "__init__.py").read_text(encoding="utf-8")
        ver = re.search(r'^__version__ = "([^"]+)"', init, re.M).group(1)
        # a temporary folder that lives until the wheel is built (finalize removes it)
        self._vsix_dir = tempfile.TemporaryDirectory(prefix="scc-vsix-")
        out = Path(self._vsix_dir.name) / "scc-jobs.vsix"
        vsix.build(src, out, ver)
        build_data["force_include"][str(out)] = "scc_kit/data/scc-jobs.vsix"

    def finalize(self, version, build_data, artifact_path):
        d = getattr(self, "_vsix_dir", None)
        if d is not None:
            d.cleanup()
            self._vsix_dir = None
