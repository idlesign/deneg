from datetime import date, datetime, timedelta, timezone
from gzip import compress
from io import BytesIO

import pytest
from django.core.exceptions import ValidationError

from deneg.core.imports import gnucash
from deneg.core.imports.gnucash import GnuCashParser

def test_read_xml_preserves_accounts_and_movements(gnucash_stream: BytesIO) -> None:
    book = GnuCashParser.read_gnucash_book(gnucash_stream)
    accounts = {account.name: account for account in book.accounts.values()}
    account_names = {key: account.name for key, account in book.accounts.items()}

    assert {name: account.kind for name, account in accounts.items()} == {
        "Root Account": "ROOT", "Cash": "CASH", "Bank": "BANK", "Reserve": "ASSET",
        "Food": "EXPENSE", "Lunch": "EXPENSE", "Salary": "INCOME", "Opening": "EQUITY",
    }
    assert not accounts["Root Account"].parent
    assert book.accounts[accounts["Lunch"].parent] == accounts["Food"]
    assert {account.currency_code for account in book.accounts.values() if account.kind != "ROOT"} == {"RUB"}
    assert {
        operation.description: {account_names[key]: amount for key, amount in operation.movements.items()}
        for operation in book.operations
    } == {
        "Lunch": {"Cash": -12, "Lunch": 12},
        "Refund": {"Cash": 2, "Lunch": -2},
        "Initial": {"Bank": 50, "Opening": -50},
        "Transfer": {"Bank": -10, "Reserve": 10},
        "Salary": {"Cash": 25, "Salary": -25},
        "Zero correction": {"Cash": 0},
        "Zero line": {"Bank": 0, "Lunch": 0},
        "": {"Cash": 0},
    }
    lunch = next(operation for operation in book.operations if operation.description == "Lunch")
    assert lunch.currency_code == "RUB"
    offset = timedelta(hours=7)
    assert lunch.posted_on == date(2025, 3, 1)
    assert lunch.entered_at == datetime(2025, 3, 2, 2, tzinfo=timezone(offset))
    assert lunch.entered_at.utcoffset() == offset

def test_reads_gzip_and_ignores_format_version_and_wrapper(gnucash_stream: BytesIO, gnucash_xml: bytes) -> None:
    changed = gnucash_xml.replace(b"version=\"2.0.0\"", b"version=\"9.0.0\"").replace(b"gnc-v2", b"gnucash")
    source = BytesIO(compress(changed))

    book = GnuCashParser.read_gnucash_book(source)

    assert book == GnuCashParser.read_gnucash_book(gnucash_stream)

def test_rejects_doctype(gnucash_xml: bytes) -> None:
    header, _separator, body = gnucash_xml.partition(b"\n")
    source = BytesIO(header + b"\n<!DOCTYPE gnc-v2>\n" + body)

    with pytest.raises(ValidationError, match="must not contain DTDs"):
        GnuCashParser.read_gnucash_book(source)

def test_rejects_truncated_gzip(gnucash_xml: bytes) -> None:
    source = BytesIO(compress(gnucash_xml)[:-1])

    with pytest.raises(ValidationError, match="Read a valid GnuCash XML or gzip file"):
        GnuCashParser.read_gnucash_book(source)

def test_limits_decoded_gzip_input(monkeypatch: pytest.MonkeyPatch, gnucash_xml: bytes) -> None:
    monkeypatch.setattr(gnucash, "_XML_LIMIT_MIB", 1)
    source = BytesIO(compress(gnucash_xml + b" " * 1024**2))

    with pytest.raises(ValidationError, match="exceeds the 1 MiB size limit"):
        GnuCashParser.read_gnucash_book(source)

@pytest.mark.parametrize(
    "old,new,limit,message",
    [
        pytest.param(b"<cmdty:id>RUB", b"<cmdty:id>STOCK", -1, "three-letter currency code", id="currency"),
        pytest.param(b"-1200/100", b"-1200/0", 1, "invalid fractional amount", id="fraction"),
        pytest.param(b"-1200/100", b"-1199/100", 1, "currency exchanges and commodity trades", id="quantity"),
        pytest.param(b"-1200/100", b"-1199/100", 2, "not balanced", id="balance"),
    ],
)
def test_rejects_invalid_amounts_and_currency(
    gnucash_xml: bytes, old: bytes, new: bytes, limit: int, message: str,
) -> None:
    source = BytesIO(gnucash_xml.replace(old, new, limit))

    with pytest.raises(ValidationError, match=message):
        GnuCashParser.read_gnucash_book(source)
