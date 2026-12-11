from json import load
from pathlib import Path
from platform import python_version
from urllib.request import Request, urlopen

from packaging.specifiers import SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename
from packaging.version import Version

from ... import VERSION

def find_pypi_update() -> str | None:
    """Find a newer stable deneg wheel compatible with the running Python."""
    request = Request("https://pypi.org/simple/deneg/", headers={"Accept": "application/vnd.pypi.simple.v1+json"})

    with urlopen(request, timeout=5) as response:
        index = load(response)

    if not isinstance(index, dict) or not isinstance(files := index.get("files"), list):
        raise ValueError("Invalid PyPI response.")

    installed = latest = Version(VERSION)
    interpreter = python_version()
    tags = set(sys_tags())

    for file in files:

        if not isinstance(file, dict) or file.get("yanked"):
            continue

        filename = file.get("filename")
        requires_python = file.get("requires-python") or ""

        if not isinstance(filename, str) or not filename.endswith(".whl") or not isinstance(requires_python, str):
            continue

        try:
            name, version, _, wheel_tags = parse_wheel_filename(filename)
            compatible = interpreter in SpecifierSet(requires_python)

        except ValueError:
            continue

        if name == "deneg" and version > latest and not version.is_prerelease and compatible and tags & wheel_tags:
            latest = version

    return f"{latest}" if latest > installed else None

class SystemUpdate:
    """Send only a fixed update signal to the systemd installer."""

    def __init__(self, root: Path) -> None:
        self.request_file = root / "state" / "update.request"
        self.result_file = root / "config" / "update-result"

    def is_pending(self) -> bool:
        """Check whether systemd is expected to process an update."""
        return self.request_file.exists()

    def get_result(self) -> str:
        """Read the result of the last update, if any."""

        try:
            return self.result_file.read_text(encoding="utf-8").strip()

        except OSError:
            return ""

    def request_update(self) -> None:
        """Queue one update even if more than one request arrives."""

        try:
            self.request_file.touch(mode=0o600, exist_ok=False)

        except FileExistsError:
            pass
