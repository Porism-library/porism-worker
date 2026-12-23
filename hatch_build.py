"""Gives the package its version when it is built (see theon/version.py)."""
import runpy
from pathlib import Path

from hatchling.metadata.plugin.interface import MetadataHookInterface


class VersionHook(MetadataHookInterface):
    def update(self, metadata: dict) -> None:
        version = runpy.run_path(str(Path(self.root) / "theon" / "version.py"))
        metadata["version"] = version["from_git"](Path(self.root)) or version["UNKNOWN"]
