from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from deneg.core.models import Account, Book, Category, Currency, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal
from deneg.core.services.queries import LedgerQueries

if TYPE_CHECKING:
    from collections.abc import Callable

    from deneg.core.models import User

_DAY = date(2026, 12, 9)

@pytest.fixture
def category(book: Book) -> Category:
    return ChartOfAccounts.save_category(book=book, name="Транспорт", kind=Category.Kind.EXPENSE)

@pytest.fixture
def expense_recorder(book: Book, user: User, account: Account, category: Category) -> Callable[..., Operation]:

    def record(
        amount_minor: int = 1000,
        *,
        description: str = "Синий БИЛЕТ   На поезд",
        posted_on: date = _DAY,
        destination: Category = category,
    ) -> Operation:
        return Journal.create_operation(
            book=book, actor=user, account=account, category=destination, kind=Operation.Kind.EXPENSE,
            posted_on=posted_on, description=description, amount_minor=amount_minor,
        )

    return record

def test_get_book_does_not_choose_one_of_multiple_books(book: Book) -> None:
    assert LedgerQueries.get_book() == book
    Book.objects.create(name="Another book")

    with pytest.raises(Book.MultipleObjectsReturned, match="more than one Book"):
        LedgerQueries.get_book()

def test_search_uses_cyrillic_substring_and_inclusive_amount_and_date_ranges(
    book: Book, expense_recorder: Callable[..., Operation],
) -> None:
    start = _DAY - timedelta(days=1)
    exact = expense_recorder(posted_on=start)
    lower = expense_recorder(999, posted_on=start)
    upper = expense_recorder(1001)
    expense_recorder(998)
    expense_recorder(1002)
    expense_recorder(posted_on=start - timedelta(days=1))
    expense_recorder(posted_on=_DAY + timedelta(days=1))
    expense_recorder(description="Трамвай")
    filters = {"book": book, "description": "  бИлЕт\tна  ", "amount": Decimal("10"), "start": start, "end": _DAY}

    exact_result = list(LedgerQueries.find_operations(**filters))
    tolerant_result = list(LedgerQueries.find_operations(tolerance=Decimal("0.01"), **filters))

    assert exact_result == [exact]
    assert tolerant_result == [upper, lower, exact]

def test_amount_filter_with_bounds_beyond_storage_range(book: Book, expense_recorder: Callable[..., Operation]) -> None:
    operation = expense_recorder()
    large_amount = Decimal("1e30")

    assert list(LedgerQueries.find_operations(book=book, amount=large_amount)) == []
    assert list(LedgerQueries.find_operations(book=book, amount=Decimal("10"), tolerance=large_amount)) == [operation]

def test_branch_includes_its_own_operations_and_all_descendants(
    book: Book, category: Category, expense_recorder: Callable[..., Operation],
) -> None:
    child = ChartOfAccounts.save_category(book=book, name="ЖД", kind=category.kind, parent=category)
    grandchild = ChartOfAccounts.save_category(book=book, name="Билеты", kind=category.kind, parent=child)
    other = ChartOfAccounts.save_category(book=book, name="Продукты", kind=category.kind)
    root_entry = expense_recorder()
    child_entry = expense_recorder(destination=child)
    leaf_entry = expense_recorder(destination=grandchild)
    expense_recorder(destination=other)
    operations = LedgerQueries.find_operations(book=book, category=category)

    with CaptureQueriesContext(connection) as queries:
        rows = LedgerQueries.describe_operations(operations)
        paths_and_amounts = [
            (row.operation, row.category_path, row.signed_amount_minor, row.account.name, row.operation.currency.code)
            for row in rows
        ]

    assert paths_and_amounts == [
        (leaf_entry, "Транспорт / ЖД / Билеты", -1000, "Cash", "RUB"),
        (child_entry, "Транспорт / ЖД", -1000, "Cash", "RUB"),
        (root_entry, "Транспорт", -1000, "Cash", "RUB"),
    ]
    assert len(queries) <= 3
    tree = LedgerQueries.get_category_tree(book=book)
    assert [(node.category, node.depth, node.path) for node in tree.nodes.values()] == [
        (other, 0, "Продукты"),
        (category, 0, "Транспорт"),
        (child, 1, "Транспорт / ЖД"),
        (grandchild, 2, "Транспорт / ЖД / Билеты"),
    ]

def test_category_branch_does_not_follow_a_category_in_another_book(
    book: Book, expense_recorder: Callable[..., Operation],
) -> None:
    foreign_book = Book.objects.create(name="Another book")
    foreign_category = ChartOfAccounts.save_category(book=foreign_book, name="Транспорт", kind=Category.Kind.EXPENSE)
    expense_recorder()

    operations = LedgerQueries.find_operations(book=book, category=foreign_category)

    assert not operations.exists()

def test_described_transfer_keeps_source_destination_and_signed_amount(
    book: Book, account: Account, rub: Currency, user: User,
) -> None:
    target = ChartOfAccounts.save_account(book=book, name="Target", currency=rub, users=[user])
    transfer = Journal.create_operation(
        book=book, actor=user, account=account, target_account=target, kind=Operation.Kind.TRANSFER,
        posted_on=_DAY, description="Savings", amount_minor=400,
    )

    row, = LedgerQueries.describe_operations(LedgerQueries.find_operations(book=book))

    assert row.operation == transfer
    assert (row.account, row.target_account, row.signed_amount_minor) == (account, target, -400)
    assert (row.category, row.category_path) == (None, "")

def test_operation_summary_counts_transfers_but_only_totals_them_by_account(
    book: Book, account: Account, rub: Currency, user: User, expense_recorder: Callable[..., Operation],
) -> None:
    income = ChartOfAccounts.save_category(book=book, name="Income", kind=Category.Kind.INCOME)
    expense_recorder(1200)
    Journal.create_operation(
        book=book, actor=user, account=account, category=income, kind=Operation.Kind.INCOME,
        posted_on=_DAY, description="Settlement", amount_minor=1200,
    )
    yen = Currency.objects.create(code="JPY", minor_digits=0)
    source = ChartOfAccounts.save_account(book=book, name="Source", currency=yen, users=[])
    destination = ChartOfAccounts.save_account(book=book, name="Destination", currency=yen, users=[])
    Journal.create_operation(
        book=book, actor=user, account=source, target_account=destination, kind=Operation.Kind.TRANSFER,
        posted_on=_DAY, description="Savings", amount_minor=400,
    )

    summary = LedgerQueries.summarize_operations(LedgerQueries.find_operations(book=book))
    incoming = LedgerQueries.summarize_operations(
        LedgerQueries.find_operations(book=book, account=destination), account=destination,
    )

    assert (summary.count, summary.totals) == (3, ((rub, 0),))
    assert (incoming.count, incoming.totals) == (1, ((yen, 400),))

def test_finds_zero_refund_under_its_category(
    book: Book, account: Account, category: Category, rub: Currency, user: User,
) -> None:
    refund = Operation.objects.create(
        book=book, kind=Operation.Kind.EXPENSE, currency=rub, account=account, category=category, posted_on=_DAY,
        amount_minor=0, is_reversed=True, description="Fully refunded", created_by=user,
    )

    row, = LedgerQueries.describe_operations(LedgerQueries.find_operations(book=book, category=category, amount=Decimal("0")))

    assert row.operation == refund
    assert (row.account, row.category_path, row.target_account) == (account, category.name, None)
    assert row.signed_amount_minor == 0
