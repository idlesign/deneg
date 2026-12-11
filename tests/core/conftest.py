from pathlib import Path

import pytest

@pytest.fixture
def gnucash_xml() -> bytes:
    return (Path(__file__).parent / "imports" / "datafixtures" / "gnucash.xml").read_bytes()
