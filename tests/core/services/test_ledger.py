from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

import pytest
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError

from deneg.core.models import Account, Book, Category, Currency, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal

if TYPE_CHECKING:
    from collections.abc import Callable

    from time_machine import TimeMachineFixture

    from deneg.core.models import User

POSTED_ON = date(2026, 12, 8)

@pytest.fixture
def expense(book: Book) -> Category:
    return ChartOfAccounts.save_category(book=book, name="Food", kind=Category.Kind.EXPENSE)

@pytest.fixture
def expense_operation(book: Book, account: Account, expense: Category, user: User) -> Operation:
    return Journal.create_operation(
        book=book, actor=user, kind=Operation.Kind.EXPENSE, posted_on=POSTED_ON,
        description="Lunch", amount_minor=215, account=account, category=expense,
    )

@pytest.mark.parametrize(
    ("kind", "money_movement"),
    [
        pytest.param(Operation.Kind.INCOME, 215, id="income"),
        pytest.param(Operation.Kind.EXPENSE, -215, id="expense"),
        pytest.param(Operation.Kind.TRANSFER, -215, id="transfer"),
        pytest.param(Operation.Kind.OPENING, 215, id="opening"),
    ],
)
def test_operation_stores_the_correct_sides_and_sign(
    book: Book, account: Account, expense: Category, rub: Currency, user: User,
    kind: int, money_movement: int,
) -> None:
    income = ChartOfAccounts.save_category(book=book, name="Salary", kind=Category.Kind.INCOME)
    target = ChartOfAccounts.save_account(book=book, name="Savings", currency=rub, users=[user])
    fields = {
        Operation.Kind.INCOME: {"category": income},
        Operation.Kind.EXPENSE: {"category": expense},
        Operation.Kind.TRANSFER: {"target_account": target},
        Operation.Kind.OPENING: {},
    }
    operation = Journal.create_operation(
        book=book, actor=user, kind=kind, posted_on=POSTED_ON, description="Example", amount_minor=215,
        account=account, **fields[kind],
    )

    operation.refresh_from_db()
    assert (operation.amount_minor, operation.account_amount_minor) == (215, money_movement)
    assert operation.account == account
    assert operation.category == fields[kind].get("category")
    assert operation.target_account == fields[kind].get("target_account")
    assert book.accounts.count() == 2

def test_failed_zero_edit_keeps_amount_and_sides(book: Book, account: Account, expense_operation: Operation) -> None:
    original_assignments = (expense_operation.account_id, expense_operation.target_account_id, expense_operation.category_id)

    with pytest.raises(ValidationError, match="Keep the existing accounts and category for a zero amount"):
        Journal.update_operation(
            book=book, operation=expense_operation, kind=Operation.Kind.OPENING, posted_on=POSTED_ON,
            description="Changed description", amount_minor=0, account=account,
        )

    expense_operation.refresh_from_db()
    assert expense_operation.kind == Operation.Kind.EXPENSE
    assert expense_operation.description == "Lunch"
    assert expense_operation.amount_minor == 215
    assignments = (expense_operation.account_id, expense_operation.target_account_id, expense_operation.category_id)
    assert assignments == original_assignments

def test_account_can_be_created_without_users(book: Book, rub: Currency) -> None:

    account = ChartOfAccounts.save_account(book=book, name="Unlinked cash", currency=rub, users=[])

    assert book.accounts.get() == account
    assert not account.users.exists()

def test_account_rejects_a_user_that_has_not_been_saved(book: Book, rub: Currency, user_model: type[User]) -> None:

    with pytest.raises(ValidationError, match="Choose existing users"):
        ChartOfAccounts.save_account(book=book, name="Cash", currency=rub, users=[user_model(username="missing")])

    assert not book.accounts.exists()

def test_operation_rejects_amount_in_previous_currency(
    book: Book, account: Account, user: User, expense: Category,
) -> None:
    yen = Currency.objects.create(code="JPY", minor_digits=0)
    current = ChartOfAccounts.save_account(book=book, account=account, name=account.name, currency=yen, users=[user])

    with pytest.raises(ValidationError, match="The account currency has changed"):
        Journal.create_operation(
            book=book, actor=user, account=account, kind=Operation.Kind.EXPENSE, category=expense, posted_on=POSTED_ON,
            description="Lunch", amount_minor=215,
        )

    assert current.currency == yen
    assert not book.operations.exists()

def test_operation_rejects_amount_in_previous_currency_precision(
    book: Book, account: Account, user: User, rub: Currency, expense: Category,
) -> None:
    Currency.objects.get(pk=rub.pk).set_minor_digits(3)

    with pytest.raises(ValidationError, match="The currency precision has changed"):
        Journal.create_operation(
            book=book, actor=user, account=account, kind=Operation.Kind.EXPENSE, category=expense, posted_on=POSTED_ON,
            description="Lunch", amount_minor=215,
        )

    assert not book.operations.exists()

def test_category_cannot_be_its_own_ancestor(book: Book, expense: Category) -> None:
    child = ChartOfAccounts.save_category(book=book, name="Fruit", kind=expense.kind, parent=expense)

    with pytest.raises(ValidationError, match="A category cannot be its own ancestor"):
        ChartOfAccounts.save_category(book=book, name=expense.name, kind=expense.kind, parent=child, category=expense)

    expense.refresh_from_db()
    assert expense.parent_id is None

def test_operation_cannot_use_another_books_category(
    book: Book, account: Account, user: User,
) -> None:
    other_book = Book.objects.create(name="Another book")
    category = ChartOfAccounts.save_category(book=other_book, name="Food", kind=Category.Kind.EXPENSE)

    with pytest.raises(ValidationError, match="The category is not in this book"):
        Journal.create_operation(
            book=book, actor=user, kind=Operation.Kind.EXPENSE, posted_on=POSTED_ON, description="Example",
            amount_minor=215, account=account, category=category,
        )

    assert not book.operations.exists()

def test_expense_requires_an_expense_category(book: Book, account: Account, user: User) -> None:
    income = ChartOfAccounts.save_category(book=book, name="Salary", kind=Category.Kind.INCOME)

    with pytest.raises(ValidationError, match="The category must match the kind of operation"):
        Journal.create_operation(
            book=book, actor=user, kind=Operation.Kind.EXPENSE, posted_on=POSTED_ON, description="Example",
            amount_minor=215, account=account, category=income,
        )

    assert not book.operations.exists()

@pytest.mark.parametrize(
    ("destination", "message"),
    [
        pytest.param("source", "Choose distinct accounts for the transfer", id="same-account"),
        pytest.param("foreign-currency", "Transfer accounts must have the same currency", id="cross-currency"),
    ],
)
def test_rejects_invalid_transfer(
    book: Book, account: Account, user: User, destination: str, message: str,
) -> None:
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    foreign = ChartOfAccounts.save_account(book=book, name="EUR", currency=euros, users=[user])
    targets = {"source": account, "foreign-currency": foreign}

    with pytest.raises(ValidationError, match=message):
        Journal.create_operation(
            book=book, actor=user, kind=Operation.Kind.TRANSFER, posted_on=POSTED_ON, description="Example",
            amount_minor=215, account=account, target_account=targets[destination],
        )

    assert not book.operations.exists()

def test_currency_change_checks_accounts_used_as_transfer_targets(
    book: Book, account: Account, rub: Currency, user: User,
) -> None:
    target = ChartOfAccounts.save_account(book=book, name="Savings", currency=rub, users=[user])
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    Journal.create_operation(
        book=book, actor=user, account=account, target_account=target, kind=Operation.Kind.TRANSFER,
        posted_on=POSTED_ON, description="Savings transfer", amount_minor=215,
    )

    with pytest.raises(ValidationError, match="The currency cannot change once an account has operations"):
        ChartOfAccounts.save_account(book=book, account=target, name=target.name, currency=euros, users=[user])

    target.refresh_from_db()
    assert target.currency == rub

@pytest.mark.parametrize(
    "amount_minor,message",
    [
        pytest.param(True, "Enter a whole amount", id="boolean"),
        pytest.param(-1, "greater than or equal to 0", id="negative"),
        pytest.param(1 << 63, "less than or equal to", id="overflow"),
    ],
)
def test_rejects_invalid_amount_before_recording(
    book: Book, account: Account, expense: Category, user: User, amount_minor: int, message: str,
) -> None:

    with pytest.raises(ValidationError, match=message):
        Journal.create_operation(
            book=book, actor=user, kind=Operation.Kind.EXPENSE, posted_on=POSTED_ON, description="Example",
            amount_minor=amount_minor, account=account, category=expense,
        )

    assert not book.operations.exists()

def test_author_cannot_create_or_convert_an_operation_without_kind(
    book: Book, account: Account, user: User, expense_operation: Operation,
) -> None:
    details = {
        "book": book, "account": account, "kind": None, "posted_on": POSTED_ON, "description": "No kind", "amount_minor": 0,
    }

    with pytest.raises(ValidationError, match="Choose a supported kind of operation"):
        Journal.create_operation(actor=user, **details)

    with pytest.raises(ValidationError, match="Choose a supported kind of operation"):
        Journal.update_operation(operation=expense_operation, **details)

    assert list(book.operations.values_list("kind", "amount_minor")) == [(Operation.Kind.EXPENSE, 215)]

def test_zero_edit_retains_author_and_account_links(
    book: Book, account: Account, expense: Category, user_create: Callable[..., User], time_machine: TimeMachineFixture,
) -> None:
    actor = user_create()
    created = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
    updated = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
    time_machine.move_to(created, tick=False)
    operation = Journal.create_operation(
        book=book, actor=actor, kind=Operation.Kind.EXPENSE, posted_on=POSTED_ON, description="Lunch",
        amount_minor=215, account=account, category=expense,
    )
    time_machine.move_to(updated, tick=False)

    edited = Journal.update_operation(
        book=book, operation=operation, kind=operation.kind, posted_on=POSTED_ON, description="Fully refunded",
        amount_minor=0, account=account, category=expense,
    )

    assert not account.users.filter(pk=actor.pk).exists()
    assert edited.created_by_id == actor.pk
    assert edited.created_at == created
    assert edited.updated_at == updated
    assert edited.posted_on == POSTED_ON
    assert edited.kind == Operation.Kind.EXPENSE
    assert edited.amount_minor == 0
    assert (edited.account, edited.category, edited.target_account, edited.account_amount_minor) == (
        account, expense, None, 0,
    )

def test_referenced_account_cannot_be_deleted(account: Account, expense_operation: Operation) -> None:

    with pytest.raises(ProtectedError, match="protected foreign keys"):
        account.delete()

    expense_operation.refresh_from_db()
    assert expense_operation.account == account

def test_delete_removes_whole_operation(book: Book, expense_operation: Operation) -> None:
    operation_id = expense_operation.pk

    Journal.delete_operation(book=book, operation=expense_operation)

    assert not book.operations.filter(pk=operation_id).exists()

@pytest.fixture
def reversed_expense(book: Book, account: Account, expense: Category, user: User) -> Operation:
    return Operation.objects.create(
        book=book, kind=Operation.Kind.EXPENSE, currency_id=account.currency_id,
        account=account, category=expense, posted_on=POSTED_ON,
        description="Imported correction", amount_minor=170, created_by=user, is_reversed=True,
    )

def test_correcting_an_assignment_keeps_the_amount_sign_and_author(
    book: Book, user: User, rub: Currency, reversed_expense: Operation, time_machine: TimeMachineFixture,
) -> None:
    card = ChartOfAccounts.save_account(book=book, name="Card", currency=rub, users=[user])
    travel = ChartOfAccounts.save_category(book=book, name="Travel", kind=Category.Kind.EXPENSE)
    time_machine.move_to(datetime(2027, 1, 16, tzinfo=UTC), tick=False)

    edited = Journal.update_operation(
        book=book, operation=reversed_expense, account=card, category=travel, kind=reversed_expense.kind,
        posted_on=reversed_expense.posted_on, description=reversed_expense.description,
        amount_minor=reversed_expense.amount_minor,
    )

    reversed_expense.refresh_from_db()
    assert edited.pk == reversed_expense.pk
    assert (reversed_expense.account, reversed_expense.category) == (card, travel)
    assert reversed_expense.amount_minor == 170 and reversed_expense.is_reversed
    assert reversed_expense.created_by == user and reversed_expense.posted_on == POSTED_ON
    assert reversed_expense.updated_at > reversed_expense.created_at

def test_edit_rejects_an_incompatible_currency_before_reassigning_the_category(
    book: Book, user: User, expense_operation: Operation, expense: Category,
) -> None:
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    foreign = ChartOfAccounts.save_account(book=book, name="Foreign cash", currency=euros, users=[user])
    travel = ChartOfAccounts.save_category(book=book, name="Travel", kind=Category.Kind.EXPENSE)

    with pytest.raises(ValidationError, match="The currency of an existing operation cannot change"):
        Journal.update_operation(
            book=book, operation=expense_operation, account=foreign, category=travel, kind=expense_operation.kind,
            posted_on=expense_operation.posted_on, description=expense_operation.description,
            amount_minor=expense_operation.amount_minor,
        )

    expense_operation.refresh_from_db()
    assert expense_operation.category == expense and expense_operation.account != foreign
