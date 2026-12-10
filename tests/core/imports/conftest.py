from collections.abc import Callable
from pathlib import Path

import pytest

@pytest.fixture
def gnucash_path(datafix_dir: Path) -> Path:
    return datafix_dir / "gnucash.xml"

@pytest.fixture
def gnucash_xml(gnucash_path: Path) -> bytes:
    return gnucash_path.read_bytes()

@pytest.fixture
def gnucash_writer(tmp_path: Path) -> Callable[[bytes], Path]:

    def write(contents: bytes) -> Path:
        path = tmp_path / "source.gnucash"
        path.write_bytes(contents)
        return path

    return write
