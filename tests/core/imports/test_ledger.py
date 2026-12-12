from __future__ import annotations

from copy import deepcopy
from datetime import UTC, date, datetime
from io import BytesIO
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from deneg.core.imports.gnucash import GnuCashBook, GnuCashParser
from deneg.core.imports.ledger import GnuCashImporter
from deneg.core.models import Book, Category, Currency, Operation, User
from deneg.core.services.ledger import ChartOfAccounts, Journal
from deneg.core.services.reports import LedgerReports

if TYPE_CHECKING:
    from time_machine import TimeMachineFixture

def test_import_preserves_source_data(book: Book, rub: Currency, user: User, gnucash_stream: BytesIO) -> None:

    summary = GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=gnucash_stream)

    assert (summary.account_count, summary.operation_count, summary.skipped_count) == (3, 7, 1)
    assert set(book.accounts.values_list("name", flat=True)) == {"Cash", "Bank", "Reserve"}
    assert book.accounts.filter(users=user).count() == 3
    assert book.categories.get(name="Lunch").parent.name == "Food"
    assert set(book.operations.values_list("created_by_id", flat=True)) == {user.pk}
    assert dict(LedgerReports.get_accounts_with_balances(book=book).values_list("name", "balance")) == {
        "Cash": 1500, "Bank": 4000, "Reserve": 1000,
    }

    purchase = book.operations.get(description="Lunch")
    assert purchase.posted_on == date(2025, 3, 1)
    assert purchase.created_at == purchase.updated_at == datetime(2025, 3, 1, 19, tzinfo=UTC)
    assert purchase.kind == Operation.Kind.EXPENSE
    assert (purchase.account.name, purchase.category.name, purchase.account_amount_minor) == ("Cash", "Lunch", -1200)

    refund = book.operations.get(description="Refund")
    assert refund.kind == Operation.Kind.EXPENSE and refund.is_reversed
    assert (refund.account.name, refund.category.name, refund.account_amount_minor) == ("Cash", "Lunch", 200)

    opening = book.operations.get(description="Initial")
    assert opening.kind == Operation.Kind.OPENING
    assert (opening.account.name, opening.account_amount_minor, opening.category, opening.target_account) == (
        "Bank", 5000, None, None,
    )

    transfer = book.operations.get(description="Transfer")
    assert (transfer.kind, transfer.account.name, transfer.target_account.name, transfer.amount_minor) == (
        Operation.Kind.TRANSFER, "Bank", "Reserve", 1000,
    )
    zero_refunds = book.operations.filter(amount_minor=0)
    assert set(zero_refunds.values_list("description", "kind", "is_reversed", "account__name", "category__name")) == {
        ("Zero line", Operation.Kind.EXPENSE, True, "Bank", "Lunch"),
        ("Zero correction", Operation.Kind.EXPENSE, True, "Cash", "Food"),
    }

@pytest.mark.parametrize(("posted", "entered", "calendar_date", "expected"), [
    pytest.param("2025-03-01 00:00:00 +0700", None, None, datetime(2025, 2, 28, 17, tzinfo=UTC), id="known-time"),
    pytest.param(
        "2025-03-01 01:00:00 +0700", "1970-01-01 03:00:00 +0300", None,
        datetime(2025, 2, 28, 18, tzinfo=UTC), id="unset-entered-timestamp",
    ),
    pytest.param("2025-03-01", None, None, datetime(2025, 2, 28, 19, 23, 41, tzinfo=UTC), id="date-only"),
    pytest.param(
        "2025-02-28 23:00:00 +0000", None, "2025-03-01",
        datetime(2025, 2, 28, 19, 23, 41, tzinfo=UTC), id="gnucash-gdate",
    ),
    pytest.param(
        "2025-03-01 01:00:00 +0700", "2025-03-02", None,
        datetime(2025, 3, 1, 19, 23, 41, tzinfo=UTC), id="entered-date-without-time",
    ),
])
def test_import_fills_in_missing_dates_and_times(
    book: Book, user: User, gnucash_xml: bytes, time_machine: TimeMachineFixture,
    posted: str, entered: str | None, calendar_date: str | None, expected: datetime,
) -> None:
    namespaces = {prefix: f"http://www.gnucash.org/XML/{prefix}" for prefix in ("gnc", "slot", "trn", "ts")}
    document = ElementTree.fromstring(gnucash_xml)
    transaction = document.find("gnc:book/gnc:transaction[trn:description='Lunch']", namespaces)
    transaction.find("trn:date-posted/ts:date", namespaces).text = posted
    entered_node = transaction.find("trn:date-entered", namespaces)

    if entered is None:
        transaction.remove(entered_node)

    else:
        entered_node.find("ts:date", namespaces).text = entered

    if calendar_date is not None:
        slots = ElementTree.SubElement(transaction, f"{{{namespaces['trn']}}}slots")
        slot = ElementTree.SubElement(slots, "slot")
        ElementTree.SubElement(slot, f"{{{namespaces['slot']}}}key").text = "date-posted"
        value = ElementTree.SubElement(slot, f"{{{namespaces['slot']}}}value", {"type": "gdate"})
        ElementTree.SubElement(value, "gdate").text = calendar_date

    time_machine.move_to(datetime(2026, 1, 16, 19, 23, 41, tzinfo=UTC), tick=False)

    with timezone.override("Asia/Novosibirsk"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=BytesIO(ElementTree.tostring(document)))

    operation = book.operations.get(description="Lunch")
    assert operation.posted_on == date(2025, 3, 1)
    assert operation.created_at == operation.updated_at == expected

def test_import_preserves_balances_in_multiple_currencies(book: Book, user: User, gnucash_xml: bytes) -> None:
    book_tag = "{http://www.gnucash.org/XML/gnc}book"
    currency_tag = "{http://www.gnucash.org/XML/cmdty}id"
    document = ElementTree.fromstring(gnucash_xml)
    foreign_book = deepcopy(document.find(book_tag))

    for element in foreign_book.iter():

        if element.tag == currency_tag:
            element.text = "EUR"

        elif element.get("type") == "guid":
            element.text = f"euro-{element.text}"

    document.find(book_tag).extend(foreign_book)

    summary = GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=BytesIO(ElementTree.tostring(document)))

    assert (summary.account_count, summary.operation_count) == (6, 14)
    accounts = LedgerReports.get_accounts_with_balances(book=book)
    for code in ("EUR", "RUB"):
        assert dict(accounts.filter(currency_id=code).values_list("name", "balance")) == {
            "Cash": 1500, "Bank": 4000, "Reserve": 1000,
        }
    assert set(book.operations.values_list("currency_id", "account__currency_id")) == {("EUR", "EUR"), ("RUB", "RUB")}

@pytest.mark.parametrize(("code", "fraction", "amount", "digits", "minor_amount"), [
    pytest.param("JPY", 1, b"5000/100", 0, 50, id="declared-fraction"),
    pytest.param("BHD", None, b"50001/1000", 3, 50001, id="inferred-fraction"),
])
def test_import_keeps_currency_precision(
    book: Book, user: User, gnucash_xml: bytes, code: str, fraction: int | None, amount: bytes, digits: int,
    minor_amount: int,
) -> None:
    contents = gnucash_xml.replace(b"RUB", code.encode()).replace(b"5000/100", amount)

    if fraction is not None:
        opening = b'<gnc:book version="2.0.0">'
        commodity = (
            f"<gnc:commodity><cmdty:space>ISO4217</cmdty:space><cmdty:id>{code}</cmdty:id>"
            f"<cmdty:fraction>{fraction}</cmdty:fraction></gnc:commodity>"
        ).encode()
        contents = contents.replace(opening, opening + commodity, 1)

    GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=BytesIO(contents))

    assert Currency.objects.get(pk=code).minor_digits == digits
    assert book.operations.get(description="Initial").amount_minor == minor_amount

def test_import_does_not_round_to_configured_currency_precision(book: Book, user: User, gnucash_xml: bytes) -> None:
    currency = Currency.objects.create(code="BHD", minor_digits=2)
    contents = gnucash_xml.replace(b"RUB", b"BHD").replace(b"5000/100", b"50001/1000")

    with pytest.raises(ValidationError, match="does not fit the precision of BHD"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=BytesIO(contents))

    currency.refresh_from_db()
    assert currency.minor_digits == 2
    assert book.is_empty()

def test_import_rejects_mismatched_currencies_without_creating_records(book: Book, user: User, gnucash_xml: bytes) -> None:
    contents = gnucash_xml.replace(b"RUB", b"EUR", 1)

    with pytest.raises(ValidationError, match="uses a different currency"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=BytesIO(contents))

    assert book.is_empty()
    assert not Currency.objects.filter(pk__in=["RUB", "EUR"]).exists()

def test_import_uses_the_first_monetary_account_when_a_zero_refund_has_none(
    book: Book, rub: Currency, user: User, gnucash_xml: bytes,
) -> None:
    namespaces = {prefix: f"http://www.gnucash.org/XML/{prefix}" for prefix in ("gnc", "trn")}
    document = ElementTree.fromstring(gnucash_xml)
    splits = document.find("gnc:book/gnc:transaction[trn:description='Zero line']/trn:splits", namespaces)
    splits.remove(splits[0])
    source = BytesIO(ElementTree.tostring(document))

    GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=source)

    refund = book.operations.get(description="Zero line")
    assert (refund.account.name, refund.category.name, refund.amount_minor) == ("Cash", "Lunch", 0)
    assert refund.is_editable

def test_edits_an_imported_zero_refund_with_known_sides(book: Book, rub: Currency, user: User, gnucash_stream: BytesIO) -> None:
    GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=gnucash_stream)
    refund = book.operations.get(description="Zero line")

    Journal.update_operation(
        book=book, operation=refund, kind=refund.kind, account=refund.account, category=refund.category,
        amount_minor=0, posted_on=date(2025, 4, 1), description="Refund confirmed",
    )

    refund.refresh_from_db()
    assert (refund.kind, refund.amount_minor, refund.is_reversed) == (Operation.Kind.EXPENSE, 0, True)
    assert (refund.description, refund.posted_on) == ("Refund confirmed", date(2025, 4, 1))

def test_import_matches_text_identifiers_even_when_accounts_have_the_same_name(
    book: Book, rub: Currency, user: User, gnucash_xml: bytes,
) -> None:
    changed = gnucash_xml.replace(b"<act:name>Reserve</act:name>", b"<act:name>Bank</act:name>", 1)
    source = BytesIO(changed.replace(b"00000000000000000000000000000004", b"savings-account"))

    summary = GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=source)

    assert summary.account_count == 3
    balances = LedgerReports.get_accounts_with_balances(book=book).filter(name="Bank")
    assert list(balances.order_by("balance").values_list("balance", flat=True)) == [1000, 4000]

def test_import_uses_net_sides_without_requiring_unused_details(
    book: Book, rub: Currency, user: User, gnucash_xml: bytes,
) -> None:
    namespaces = {prefix: f"http://www.gnucash.org/XML/{prefix}" for prefix in ("act", "gnc", "split", "trn")}
    document = ElementTree.fromstring(gnucash_xml)
    source_book = document.find("gnc:book", namespaces)
    splits = source_book.find("gnc:transaction/trn:splits", namespaces)
    first = splits[0]
    first.find("split:value", namespaces).text = "-600/100"
    first.find("split:quantity", namespaces).text = "-600/100"
    splits.append(deepcopy(first))
    zero_splits = source_book.find("gnc:transaction[trn:description=\"Zero line\"]/trn:splits", namespaces)
    extra_category = deepcopy(zero_splits[-1])
    extra_category.find("split:account", namespaces).text = source_book.findtext(
        "gnc:account[act:name=\"Salary\"]/act:id", namespaces=namespaces,
    )
    zero_splits.append(extra_category)
    expense_root = source_book.find("gnc:account[act:name='Food']", namespaces)
    source_book.remove(expense_root)
    source_book.append(expense_root)
    unused = ElementTree.SubElement(source_book, f"{{{namespaces["gnc"]}}}account")
    ElementTree.SubElement(unused, f"{{{namespaces["act"]}}}id").text = "unused-stock"
    ElementTree.SubElement(unused, f"{{{namespaces["act"]}}}type").text = "STOCK"
    source = BytesIO(ElementTree.tostring(document))

    summary = GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=source)

    purchase = book.operations.get(description="Lunch")
    assert (summary.account_count, summary.operation_count, purchase.amount_minor) == (3, 7, 1200)
    assert (purchase.account.name, purchase.category.name) == ("Cash", "Lunch")
    zero_refund = book.operations.get(description="Zero line")
    assert (zero_refund.amount_minor, zero_refund.account.name, zero_refund.category.name) == (0, "Bank", "Food")
    assert zero_refund.category.parent_id is None

@pytest.mark.parametrize(
    "available_kind, error",
    [
        pytest.param("EXPENSE", "no monetary account", id="no-account"),
        pytest.param("BANK", "no root expense category", id="no-category"),
    ],
)
def test_import_requires_an_available_fallback_for_each_zero_refund_side(
    book: Book, rub: Currency, user: User, gnucash_stream: BytesIO, monkeypatch: pytest.MonkeyPatch,
    available_kind: str, error: str,
) -> None:
    source = GnuCashParser.read_gnucash_book(gnucash_stream)
    source = GnuCashBook(
        accounts={key: account for key, account in source.accounts.items() if account.kind == available_kind},
        operations=[operation for operation in source.operations if operation.description == "Zero line"],
    )
    monkeypatch.setattr(GnuCashParser, "read_gnucash_book", lambda stream: source)

    with pytest.raises(ValidationError, match=error):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=gnucash_stream)

    assert not book.accounts.exists()
    assert not book.categories.exists()
    assert not book.operations.exists()

def test_import_rejects_book_with_a_category(book: Book, rub: Currency, user: User, gnucash_stream: BytesIO) -> None:
    category = ChartOfAccounts.save_category(book=book, name="Existing", kind=Category.Kind.EXPENSE)

    with pytest.raises(ValidationError, match="only available in an empty book"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=gnucash_stream)

    assert list(book.categories.all()) == [category]
    assert not book.accounts.exists()
    assert not book.operations.exists()

def test_import_checks_the_book_before_writing(
    book: Book, rub: Currency, user: User, gnucash_stream: BytesIO, monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_book = GnuCashParser.read_gnucash_book

    def read_and_add_category(stream: BytesIO) -> GnuCashBook:
        source = read_book(stream)
        ChartOfAccounts.save_category(book=book, name="Added while reading", kind=Category.Kind.EXPENSE)
        return source

    monkeypatch.setattr(GnuCashParser, "read_gnucash_book", read_and_add_category)

    with pytest.raises(ValidationError, match="only available in an empty book"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=gnucash_stream)

    assert list(book.categories.values_list("name", flat=True)) == ["Added while reading"]
    assert not book.accounts.exists()
    assert not book.operations.exists()

def test_balance_mismatch_rolls_back_whole_import(
    book: Book, rub: Currency, user: User, gnucash_stream: BytesIO, monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_operations = Operation.objects.bulk_create

    def write_altered_operations(operations: list[Operation], **options: Any) -> list[Operation]:
        operations[0].amount_minor += 1
        return write_operations(operations, **options)

    monkeypatch.setattr(Operation.objects, "bulk_create", write_altered_operations)

    with pytest.raises(ValidationError, match="balances do not match"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=gnucash_stream)

    assert not book.accounts.exists()
    assert not book.categories.exists()
    assert not book.operations.exists()
