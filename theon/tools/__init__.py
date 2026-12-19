"""Commands the worker gives its agents."""
import json
import shlex
from pathlib import Path

SCANTOOL = Path(__file__).with_name("scantool.py")


def install_scan(workdir: Path, python: str, skill: Path, *, pdf: str, text: str, zoom_dir: str,
                 assets: str | None = None, validate: str | None = None) -> str:
    """Write ./scan (and its settings) into workdir; return the allow-rule prefix "./scan".

    Paths in the settings are relative to workdir, where the agent runs.  The script and
    its settings are not part of any pull request: submit only adds the files it names.
    """
    settings = {"skill_scripts": str(Path(skill) / "scripts"), "pdf": pdf, "text": text,
                "zoom_dir": zoom_dir, "assets": assets, "validate": validate}
    (workdir / ".scan.json").write_text(json.dumps(settings, indent=2) + "\n")
    (workdir / Path(zoom_dir)).mkdir(parents=True, exist_ok=True)
    if assets:
        (workdir / Path(assets).parent).mkdir(parents=True, exist_ok=True)
    script = workdir / "scan"
    script.write_text("#!/bin/sh\n# The agent's command for the scan; see theon/tools/scantool.py.\n"
                      f"exec {shlex.quote(python)} {shlex.quote(str(SCANTOOL))} .scan.json \"$@\"\n")
    script.chmod(0o755)
    return "./scan"
