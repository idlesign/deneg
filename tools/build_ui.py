import hashlib
import json
import platform
import shutil
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import TypedDict
from urllib.request import urlopen

class Asset(TypedDict):
    url: str
    sha256: str

class UiAssetBuilder:
    """Build and publish the interface assets from the pinned manifest."""

    def __init__(self, tools_dir: Path) -> None:
        self.tools_dir = tools_dir
        self.root_dir = tools_dir.parent
        self.cache_dir = tools_dir / ".cache" / "ui-assets"
        self.static_dir = self.root_dir / "src" / "deneg" / "static" / "deneg"

    @staticmethod
    def _get_platform_key() -> str:
        system = {"Linux": "linux", "Darwin": "macos"}.get(platform.system())
        architectures = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}
        architecture = architectures.get(platform.machine().lower())

        if system is None or architecture is None:
            raise SystemExit("The UI build requires Linux or macOS on x86-64 or ARM64.")

        return f"{system}-{architecture}"

    @staticmethod
    def _calculate_sha256(path: Path) -> str:

        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest()

    def _get_asset(self, filename: str, asset: Asset) -> Path:
        destination = self.cache_dir / filename
        expected_hash = asset["sha256"]

        if destination.is_file() and self._calculate_sha256(destination) == expected_hash:
            return destination

        with NamedTemporaryFile(dir=self.cache_dir, delete=False) as temp_file:
            temp_path = Path(temp_file.name)

            try:

                with urlopen(asset["url"], timeout=60) as source:
                    shutil.copyfileobj(source, temp_file)

                temp_file.close()

                if self._calculate_sha256(temp_path) != expected_hash:
                    raise SystemExit(f"SHA-256 mismatch for {filename}.")

                temp_path.replace(destination)

            finally:
                temp_path.unlink(missing_ok=True)

        return destination

    def build(self) -> None:
        """Compile the stylesheet and publish the local vendor assets."""
        system_key = self._get_platform_key()
        lock = json.loads((self.tools_dir / "ui-assets.lock.json").read_text(encoding="utf-8"))
        self.cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        compiler = self._get_asset(f"tailwindcss-{system_key}", lock["tailwindcss"]["binaries"][system_key])
        compiler.chmod(0o700)

        for filename, asset in lock["daisyui"]["plugins"].items():
            self._get_asset(filename, asset)

        scripts = [
            self._get_asset(f"{library}.min.js", lock[library]["script"])
            for library in ("htmx", "frappe-charts")
        ]
        frappe_css = self._get_asset("frappe-charts.min.css", lock["frappe-charts"]["stylesheet"])
        licenses = {
            library: self._get_asset(f"{library}-license.txt", lock[library]["license"])
            for library in ("tailwindcss", "daisyui", "htmx", "frappe-charts")
        }

        with TemporaryDirectory(dir=self.cache_dir) as temp_dir:
            css = Path(temp_dir) / "app.css"
            subprocess.run(
                [compiler, "-i", self.tools_dir / "ui.css", "-o", css, "--minify"],
                cwd=self.root_dir, check=True,
            )
            css.write_bytes(css.read_bytes().rstrip(b"\n") + b"\n")
            css.replace(self.static_dir / css.name)

        for script in scripts:
            shutil.copyfile(script, self.static_dir / script.name)

        (self.static_dir / frappe_css.name).write_bytes(frappe_css.read_bytes().rstrip(b"\n") + b"\n")

        license_dir = self.static_dir / "licenses"
        license_dir.mkdir(exist_ok=True)

        for library, path in licenses.items():
            shutil.copyfile(path, license_dir / f"{library}.txt")

if __name__ == "__main__":
    UiAssetBuilder(Path(__file__).resolve().parent).build()
