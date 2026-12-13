from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

import pytest

from deneg.core.models import Account, Book, Category, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal
from deneg.core.services.suggestions import OperationSuggestions

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_djangoapp.fixtures.db import Queries
    from time_machine import TimeMachineFixture

    from deneg.core.models import Currency, User

_DAY = date(2026, 12, 9)

@pytest.fixture
def accounts(
    book: Book, rub: Currency, user: User, user_create: Callable[..., User],
) -> tuple[Account, Account]:
    linked = ChartOfAccounts.save_account(book=book, name="Яндекс", currency=rub, users=[user])
    unlinked = ChartOfAccounts.save_account(book=book, name="Альфа", currency=rub, users=[user_create()])
    return linked, unlinked

@pytest.fixture
def categories(book: Book) -> tuple[Category, Category]:
    transport = ChartOfAccounts.save_category(book=book, name="Поездки", kind=Category.Kind.EXPENSE)
    food = ChartOfAccounts.save_category(book=book, name="Продукты", kind=Category.Kind.EXPENSE)
    return transport, food

@pytest.fixture
def expense_recorder(book: Book, user: User) -> Callable[[Account, Category, str], Operation]:

    def record(account: Account, category: Category, description: str) -> Operation:
        return Journal.create_operation(
            book=book, actor=user, kind=Operation.Kind.EXPENSE, posted_on=_DAY, description=description,
            amount_minor=375, account=account, category=category,
        )

    return record

def test_suggests_exact_description_before_fuzzy_from_linked_account(
    book: Book, user: User, accounts: tuple[Account, Account], categories: tuple[Category, Category],
    expense_recorder: Callable[[Account, Category, str], Operation],
) -> None:
    linked, unlinked = accounts
    transport, food = categories
    expense_recorder(unlinked, transport, "Синий  БИЛЕТ")
    expense_recorder(linked, food, "Билет на выставку")

    suggestion = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="синий билет",
    )

    chosen, = suggestion
    assert (chosen.account, chosen.category, chosen.examples[0].description) == (unlinked, transport, "Синий  БИЛЕТ")

def test_fuzzy_suggestion_uses_word_overlap_not_substrings(
    book: Book, user: User, accounts: tuple[Account, Account], categories: tuple[Category, Category],
    expense_recorder: Callable[[Account, Category, str], Operation],
) -> None:
    linked, unlinked = accounts
    transport, food = categories
    expense_recorder(unlinked, transport, "Синий билет")
    expense_recorder(linked, food, "Билет")
    expense_recorder(linked, food, "Билетница")

    better_overlap = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="Новый синий билет",
    )
    substring_only = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="Летница",
    )

    chosen, = better_overlap
    assert (chosen.account, chosen.category, chosen.examples[0].description) == (unlinked, transport, "Синий билет")
    assert substring_only == ()

def test_repeated_history_offers_several_distinct_categories_without_an_isolated_match(
    book: Book, user: User, accounts: tuple[Account, Account], categories: tuple[Category, Category],
    expense_recorder: Callable[[Account, Category, str], Operation], time_machine: TimeMachineFixture,
) -> None:
    time_machine.move_to(datetime(2026, 12, 9, 12, tzinfo=UTC), tick=False)
    linked, _ = accounts
    transport, home = categories
    another_home = ChartOfAccounts.save_category(book=book, name="Другая квартира", kind=Category.Kind.EXPENSE)
    expense_recorder(linked, transport, "Холодная сварка")
    expense_recorder(linked, home, "Коммунальные платежи холодная вода декабрь")
    expense_recorder(linked, home, "Коммунальные платежи холодная вода январь")
    expense_recorder(linked, home, "Коммунальные платежи холодная вода февраль")
    expense_recorder(linked, home, "Коммунальные платежи холодная вода март")
    expense_recorder(linked, home, "Коммунальные  платежи холодная вода МАРТ")
    expense_recorder(linked, another_home, "Новая квартира холодная вода январь")
    expense_recorder(linked, another_home, "Новая квартира холодная вода февраль")

    suggestion = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="холодная",
    )

    assert [(item.account, item.category, tuple(op.description for op in item.examples)) for item in suggestion] == [
        (linked, home, (
            "Коммунальные  платежи холодная вода МАРТ",
            "Коммунальные платежи холодная вода февраль",
            "Коммунальные платежи холодная вода январь",
        )),
        (linked, another_home, (
            "Новая квартира холодная вода февраль", "Новая квартира холодная вода январь",
        )),
    ]

def test_ambiguous_partial_description_offers_both_categories(
    book: Book, user: User, accounts: tuple[Account, Account], categories: tuple[Category, Category],
    expense_recorder: Callable[[Account, Category, str], Operation],
) -> None:
    linked, _ = accounts
    transport, food = categories
    expense_recorder(linked, transport, "Оплата проезда")
    expense_recorder(linked, food, "Оплата заказа")

    suggestion = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="опла", account=linked,
    )

    assert {item.category for item in suggestion} == {transport, food}
    assert all(item.account == linked for item in suggestion)

def test_suggestions_use_archived_history_but_skip_categories_that_do_not_accept_operations(
    book: Book, user: User, accounts: tuple[Account, Account], categories: tuple[Category, Category],
    expense_recorder: Callable[[Account, Category, str], Operation], db_queries: Queries,
) -> None:
    available, archived = accounts
    transport, closed = categories
    reusable = expense_recorder(available, transport, "Оплата проезда")
    historical = expense_recorder(archived, transport, "Проезд")
    expense_recorder(available, closed, "Проезд")
    archived.status = Account.Status.ARCHIVED
    archived.save(update_fields=["status"])
    closed.accepts_operations = False
    closed.save(update_fields=["accepts_operations"])

    suggestions = OperationSuggestions.get_operation_suggestions(book=book, user=user, description="проез")

    chosen, = suggestions
    assert (chosen.account, chosen.category, chosen.examples) == (available, transport, (historical, reusable))

    with db_queries.scope(expect=0):
        details = [
            (example.account.is_active, example.currency_id, example.currency.minor_digits, example.amount_minor)
            for example in chosen.examples
        ]

    assert details == [(False, "RUB", 2, 375), (True, "RUB", 2, 375)]
    assert list(OperationSuggestions.get_operation_accounts(book=book, user=user)) == [available]

def test_linked_account_wins_ties_unless_user_selected_another(
    book: Book, user: User, accounts: tuple[Account, Account], categories: tuple[Category, Category],
    expense_recorder: Callable[[Account, Category, str], Operation],
) -> None:
    linked, unlinked = accounts
    transport, food = categories
    expense_recorder(linked, transport, "Билет")
    expense_recorder(unlinked, food, "Билет")
    expense_recorder(unlinked, food, "Билет")

    automatic = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="Билет",
    )
    selected = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="Билет", account=unlinked,
    )

    assert list(OperationSuggestions.get_operation_accounts(book=book, user=user)) == [linked, unlinked]
    assert [(item.account, item.category) for item in automatic] == [(linked, transport), (unlinked, food)]
    assert [(item.account, item.category) for item in selected] == [(unlinked, food), (unlinked, transport)]

def test_frequent_category_wins_before_recency_and_latest_breaks_ties(
    book: Book, user: User, accounts: tuple[Account, Account], categories: tuple[Category, Category],
    expense_recorder: Callable[[Account, Category, str], Operation],
) -> None:
    linked, _ = accounts
    transport, food = categories
    expense_recorder(linked, transport, "Самокат")
    expense_recorder(linked, transport, "Самокат")
    expense_recorder(linked, food, "Самокат")
    expense_recorder(linked, transport, "Перекус")
    expense_recorder(linked, food, "Перекус")

    frequent = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="Самокат",
    )
    latest = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="Перекус",
    )

    assert frequent[0].category == transport
    assert latest[0].category == food

def test_transfer_suggestions_keep_both_source_accounts(
    book: Book, user: User, accounts: tuple[Account, Account],
) -> None:
    linked, unlinked = accounts
    description = "Перевод между счетами"
    outgoing = Journal.create_operation(
        book=book, actor=user, account=linked, target_account=unlinked, amount_minor=100,
        description=description, posted_on=_DAY, kind=Operation.Kind.TRANSFER,
    )
    incoming = Journal.create_operation(
        book=book, actor=user, account=unlinked, target_account=linked, amount_minor=200,
        description=description, posted_on=_DAY, kind=Operation.Kind.TRANSFER,
    )

    suggestions = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, description=description, kind=Operation.Kind.TRANSFER,
    )

    assert [(item.account, item.category, item.examples) for item in suggestions] == [
        (linked, None, (outgoing,)), (unlinked, None, (incoming,)),
    ]

def test_no_category_suggestion_from_other_kind_or_book(
    book: Book, rub: Currency, user: User, accounts: tuple[Account, Account],
) -> None:
    linked, _ = accounts
    foreign_book = Book.objects.create(name="Other")
    foreign_account = ChartOfAccounts.save_account(book=foreign_book, name="Another card", currency=rub, users=[user])
    foreign_category = ChartOfAccounts.save_category(book=foreign_book, name="Проезд", kind=Category.Kind.EXPENSE)
    income = ChartOfAccounts.save_category(book=book, name="Компенсация", kind=Category.Kind.INCOME)
    Journal.create_operation(
        book=foreign_book, actor=user, account=foreign_account, category=foreign_category,
        amount_minor=100, description="Служебный билет", posted_on=_DAY, kind=Operation.Kind.EXPENSE,
    )
    Journal.create_operation(
        book=book, actor=user, account=linked, category=income, amount_minor=100, description="Служебный билет",
        posted_on=_DAY, kind=Operation.Kind.INCOME,
    )

    suggestion = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="Служебный билет", account=linked,
    )
    blank = OperationSuggestions.get_operation_suggestions(
        book=book, user=user, kind=Operation.Kind.EXPENSE, description="  ", account=linked,
    )

    assert suggestion == blank == ()
