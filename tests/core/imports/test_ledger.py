from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, date, datetime
from gzip import compress
from io import StringIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from django.core.exceptions import ValidationError
from django.core.management.base import CommandError

from deneg.core.imports.gnucash import GnuCashBook, GnuCashParser
from deneg.core.imports.ledger import GnuCashImporter
from deneg.core.models import Account, Book, Category, Currency, Operation, User
from deneg.core.services.ledger import ChartOfAccounts, Journal
from deneg.core.services.reports import LedgerReports

def test_preview_is_read_only(book: Book, rub: Currency, gnucash_path: Path) -> None:
    preview = GnuCashImporter.inspect_gnucash_import(book=book, path=gnucash_path)

    assert preview.account_count == 3
    assert preview.operation_count == 7
    assert preview.skipped_count == 1
    assert {balance.name: balance.amount_minor for balance in preview.balances} == {
        "Cash": 1500, "Bank": 4000, "Reserve": 1000,
    }
    assert not book.accounts.exists()
    assert not book.categories.exists()
    assert not book.operations.exists()

def test_import_preserves_source_data(book: Book, rub: Currency, user: User, gnucash_path: Path) -> None:

    summary = GnuCashImporter.import_gnucash_book(book=book, actor=user, path=gnucash_path)

    assert (summary.account_count, summary.operation_count, summary.skipped_count) == (3, 7, 1)
    assert set(book.accounts.values_list("name", flat=True)) == {"Cash", "Bank", "Reserve"}
    assert book.accounts.filter(users=user).count() == 3
    assert book.categories.get(name="Lunch").parent.name == "Food"
    assert set(book.operations.values_list("created_by_id", flat=True)) == {user.pk}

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

def test_import_uses_the_first_monetary_account_when_a_zero_refund_has_none(
    book: Book, rub: Currency, user: User, gnucash_xml: bytes, gnucash_writer: Callable[[bytes], Path],
) -> None:
    namespaces = {prefix: f"http://www.gnucash.org/XML/{prefix}" for prefix in ("gnc", "trn")}
    document = ElementTree.fromstring(gnucash_xml)
    splits = document.find("gnc:book/gnc:transaction[trn:description='Zero line']/trn:splits", namespaces)
    splits.remove(splits[0])
    source = gnucash_writer(ElementTree.tostring(document))

    GnuCashImporter.import_gnucash_book(book=book, actor=user, path=source)

    refund = book.operations.get(description="Zero line")
    assert (refund.account.name, refund.category.name, refund.amount_minor) == ("Cash", "Lunch", 0)
    assert refund.is_editable

def test_edits_an_imported_zero_refund_with_known_sides(book: Book, rub: Currency, user: User, gnucash_path: Path) -> None:
    GnuCashImporter.import_gnucash_book(book=book, actor=user, path=gnucash_path)
    refund = book.operations.get(description="Zero line")

    Journal.update_operation(
        book=book, operation=refund, kind=refund.kind, account=refund.account, category=refund.category,
        amount_minor=0, posted_on=date(2025, 4, 1), description="Refund confirmed",
    )

    refund.refresh_from_db()
    assert (refund.kind, refund.amount_minor, refund.is_reversed) == (Operation.Kind.EXPENSE, 0, True)
    assert (refund.description, refund.posted_on) == ("Refund confirmed", date(2025, 4, 1))

def test_import_matches_text_identifiers_even_when_accounts_have_the_same_name(
    book: Book, rub: Currency, user: User, gnucash_xml: bytes, gnucash_writer: Callable[[bytes], Path],
) -> None:
    changed = gnucash_xml.replace(b"<act:name>Reserve</act:name>", b"<act:name>Bank</act:name>", 1)
    source = gnucash_writer(changed.replace(b"00000000000000000000000000000004", b"savings-account"))

    summary = GnuCashImporter.import_gnucash_book(book=book, actor=user, path=source)

    assert summary.account_count == 3
    balances = LedgerReports.get_accounts_with_balances(book=book).filter(name="Bank")
    assert list(balances.order_by("balance").values_list("balance", flat=True)) == [1000, 4000]

def test_import_uses_net_sides_without_requiring_unused_details(
    book: Book, rub: Currency, user: User, gnucash_xml: bytes, gnucash_writer: Callable[[bytes], Path],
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
    source = gnucash_writer(ElementTree.tostring(document))

    summary = GnuCashImporter.import_gnucash_book(book=book, actor=user, path=source)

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
    book: Book, rub: Currency, user: User, gnucash_path: Path, monkeypatch: pytest.MonkeyPatch,
    available_kind: str, error: str,
) -> None:
    source = GnuCashParser.read_gnucash_book(gnucash_path)
    source = GnuCashBook(
        accounts={key: account for key, account in source.accounts.items() if account.kind == available_kind},
        operations=[operation for operation in source.operations if operation.description == "Zero line"],
    )
    monkeypatch.setattr(GnuCashParser, "read_gnucash_book", lambda path: source)

    with pytest.raises(ValidationError, match=error):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, path=gnucash_path)

    assert not book.accounts.exists()
    assert not book.categories.exists()
    assert not book.operations.exists()

def test_import_rejects_book_with_a_category(book: Book, rub: Currency, user: User, gnucash_path: Path) -> None:
    category = ChartOfAccounts.save_category(book=book, name="Existing", kind=Category.Kind.EXPENSE)

    with pytest.raises(ValidationError, match="only available in an empty book"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, path=gnucash_path)

    assert list(book.categories.all()) == [category]
    assert not book.accounts.exists()
    assert not book.operations.exists()

def test_import_checks_the_book_before_writing(
    book: Book, rub: Currency, user: User, gnucash_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_book = GnuCashParser.read_gnucash_book

    def read_and_add_category(path: Path) -> GnuCashBook:
        source = read_book(path)
        ChartOfAccounts.save_category(book=book, name="Added while reading", kind=Category.Kind.EXPENSE)
        return source

    monkeypatch.setattr(GnuCashParser, "read_gnucash_book", read_and_add_category)

    with pytest.raises(ValidationError, match="only available in an empty book"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, path=gnucash_path)

    assert list(book.categories.values_list("name", flat=True)) == ["Added while reading"]
    assert not book.accounts.exists()
    assert not book.operations.exists()

def test_balance_mismatch_rolls_back_whole_import(
    book: Book, rub: Currency, user: User, gnucash_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_operations = Operation.objects.bulk_create

    def write_altered_operations(operations: list[Operation], **options: Any) -> list[Operation]:
        operations[0].amount_minor += 1
        return write_operations(operations, **options)

    monkeypatch.setattr(Operation.objects, "bulk_create", write_altered_operations)

    with pytest.raises(ValidationError, match="balances do not match"):
        GnuCashImporter.import_gnucash_book(book=book, actor=user, path=gnucash_path)

    assert not book.accounts.exists()
    assert not book.categories.exists()
    assert not book.operations.exists()

def test_command_previews_then_imports_into_an_empty_book(
    command_run: Callable[..., str | None], book: Book, rub: Currency, user: User,
    gnucash_xml: bytes, gnucash_writer: Callable[[bytes], Path],
) -> None:
    source = gnucash_writer(compress(gnucash_xml))
    preview = StringIO()
    imported = StringIO()

    args = [f"{source}", "--user", user.username]
    command_run("import_gnucash", args=args, options={"stdout": preview})

    assert "Preview only; use --confirm to import. Accounts: 3; operations: 7; skipped: 1." in preview.getvalue()
    assert not book.operations.exists()

    command_run("import_gnucash", args=[*args, "--confirm"], options={"stdout": imported})

    assert "Imported. Accounts: 3; operations: 7; skipped: 1." in imported.getvalue()
    assert book.operations.count() == 7

    with pytest.raises(CommandError, match="only available in an empty book"):
        command_run("import_gnucash", args=[*args, "--confirm"])

    assert book.operations.count() == 7

@pytest.mark.parametrize(
    "names,message", [
        pytest.param((), "Run deneg-bootstrap first", id="no-book"),
        pytest.param(("First book", "Second book"), "Import requires exactly one book", id="two-books"),
    ],
)
def test_command_refuses_to_import_without_exactly_one_book(
    command_run: Callable[..., str | None], book: Book, rub: Currency, user: User,
    gnucash_path: Path, names: tuple[str, ...], message: str,
) -> None:
    book.delete()
    Book.objects.bulk_create([Book(name=name) for name in names])

    with pytest.raises(CommandError, match=message):
        command_run("import_gnucash", args=[f"{gnucash_path}", "--user", user.username, "--confirm"])

    assert not Account.objects.exists()
    assert not Category.objects.exists()
    assert not Operation.objects.exists()
