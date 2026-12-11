from io import BytesIO

import pytest

@pytest.fixture
def gnucash_stream(gnucash_xml: bytes) -> BytesIO:
    return BytesIO(gnucash_xml)
