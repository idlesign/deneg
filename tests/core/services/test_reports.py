from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from deneg.core.models import Account, Book, Category, Currency, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal
from deneg.core.services.reports import LedgerReports, ReportComparison

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_djangoapp.fixtures.settings import SettingsProxy
    from time_machine import TimeMachineFixture

    from deneg.core.models import User

POSTED_ON = date(2024, 2, 29)

def test_empty_summary_uses_the_configured_currency(book: Book, rub: Currency, settings: SettingsProxy) -> None:
    euro = Currency.objects.create(code="EUR")
    settings.DEFAULT_CURRENCY = euro.code

    summary = LedgerReports.get_period_summary(book=book, end=POSTED_ON)

    assert [report.currency for report in summary.currencies] == [euro]

@pytest.fixture
def operation_recorder(book: Book, user: User) -> Callable[..., Operation]:
    return partial(Journal.create_operation, book=book, actor=user, description="Recorded", posted_on=POSTED_ON)

def _record_reversal(
    *, book: Book, user: User, account: Account, category: Category, amount_minor: int,
) -> None:
    Operation.objects.create(
        book=book,
        kind=category.kind,
        account=account,
        category=category,
        currency_id=account.currency_id,
        posted_on=POSTED_ON,
        description="Imported correction",
        amount_minor=amount_minor,
        created_by=user,
        is_reversed=True,
    )

def test_balance_totals_count_each_account_once_and_keep_currencies_separate(
    book: Book, rub: Currency, user: User, user_create: Callable[..., User], operation_recorder: Callable[..., Operation],
) -> None:
    partner = user_create()
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    wallet = ChartOfAccounts.save_account(book=book, name="Wallet", currency=rub, users=[user])
    reserve = ChartOfAccounts.save_account(book=book, name="Reserve", currency=rub, users=[user])
    shared = ChartOfAccounts.save_account(book=book, name="Shared", currency=rub, users=[user, partner])
    foreign = ChartOfAccounts.save_account(book=book, name="Foreign", currency=euros, users=[partner])
    operation_recorder(kind=Operation.Kind.OPENING, account=wallet, amount_minor=5000)
    operation_recorder(kind=Operation.Kind.OPENING, account=reserve, amount_minor=200)
    operation_recorder(kind=Operation.Kind.TRANSFER, account=wallet, target_account=shared, amount_minor=1000)
    operation_recorder(kind=Operation.Kind.TRANSFER, account=shared, target_account=wallet, amount_minor=100)
    operation_recorder(kind=Operation.Kind.TRANSFER, account=reserve, target_account=wallet, amount_minor=50)
    operation_recorder(kind=Operation.Kind.OPENING, account=foreign, amount_minor=90)
    other_book = Book.objects.create(name="Another book")
    other = ChartOfAccounts.save_account(book=other_book, name="Other wallet", currency=rub, users=[user])
    operation_recorder(book=other_book, kind=Operation.Kind.OPENING, account=other, amount_minor=10000)

    accounts = LedgerReports.get_accounts_with_balances(book=book)
    balances = {balance.currency.code: balance for balance in LedgerReports.summarize_balances(accounts)}

    assert {code: balance.total_minor for code, balance in balances.items()} == {"RUB": 5200, "EUR": 90}
    assert {(group.user_id, group.is_shared): group.amount_minor for group in balances["RUB"].groups} == {
        (user.pk, False): 4300,
        (None, True): 900,
    }
    assert [(group.user_id, group.is_shared, group.amount_minor) for group in balances["EUR"].groups] == [
        (partner.pk, False, 90),
    ]

def test_account_picker_balances_include_both_transfer_sides_and_exclude_unrelated_operations(
    book: Book, rub: Currency, user: User, operation_recorder: Callable[..., Operation],
) -> None:
    wallet = Account.objects.create(book=book, name="Wallet", currency=rub)
    reserve = Account.objects.create(book=book, name="Reserve", currency=rub)
    empty = Account.objects.create(book=book, name="Empty", currency=rub)
    food = Category.objects.create(book=book, name="Food", kind=Category.Kind.EXPENSE)
    other_book = Book.objects.create(name="Another book")
    other_account = Account.objects.create(book=other_book, name="Other account", currency=rub)
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    operation_recorder(kind=Operation.Kind.OPENING, account=wallet, amount_minor=400)
    operation_recorder(kind=Operation.Kind.OPENING, account=reserve, amount_minor=100)
    operation_recorder(kind=Operation.Kind.EXPENSE, account=wallet, category=food, amount_minor=120)
    _record_reversal(book=book, user=user, account=wallet, category=food, amount_minor=20)
    operation_recorder(kind=Operation.Kind.TRANSFER, account=wallet, target_account=reserve, amount_minor=100)
    Operation.objects.create(
        book=other_book, account=wallet, kind=Operation.Kind.OPENING,
        currency=rub, posted_on=POSTED_ON, created_by=user, amount_minor=900,
    )
    Operation.objects.create(
        book=book, account=wallet, target_account=reserve, kind=Operation.Kind.TRANSFER,
        currency=euros, posted_on=POSTED_ON, created_by=user, amount_minor=700,
    )
    Operation.objects.create(
        book=book, account=other_account, kind=Operation.Kind.OPENING,
        currency=rub, posted_on=POSTED_ON, created_by=user, amount_minor=800,
    )

    balances = LedgerReports.get_account_balances(book=book, account_ids=[wallet.pk, reserve.pk, empty.pk, other_account.pk])

    assert balances == {wallet.pk: 200, reserve.pk: 200, empty.pk: 0, other_account.pk: 0}

def test_balance_totals_hide_administrators_without_losing_account_balances(
    book: Book, rub: Currency, user: User, user_create: Callable[..., User], operation_recorder: Callable[..., Operation],
) -> None:
    administrator = user_create(superuser=True)
    wallet = ChartOfAccounts.save_account(book=book, name="Wallet", currency=rub, users=[user])
    reserve = Account.objects.create(book=book, name="Reserve", currency=rub)
    wallet.users.add(administrator)
    reserve.users.add(administrator)
    operation_recorder(kind=Operation.Kind.OPENING, account=wallet, amount_minor=400)
    operation_recorder(kind=Operation.Kind.OPENING, account=reserve, amount_minor=100)

    accounts = LedgerReports.get_accounts_with_balances(book=book)
    balance, = LedgerReports.summarize_balances(accounts)

    assert balance.total_minor == 500
    assert [(group.user_id, group.is_shared, group.amount_minor) for group in balance.groups] == [
        (user.pk, False, 400),
        (None, False, 100),
    ]

def test_summary_uses_signed_turnover_and_rolls_up_descendants(
    book: Book, rub: Currency, user: User, operation_recorder: Callable[..., Operation],
) -> None:
    wallet = ChartOfAccounts.save_account(book=book, name="Wallet", currency=rub, users=[user])
    reserve = ChartOfAccounts.save_account(book=book, name="Reserve", currency=rub, users=[user])
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    foreign = ChartOfAccounts.save_account(book=book, name="Foreign", currency=euros, users=[user])
    food = ChartOfAccounts.save_category(book=book, name="Food", kind=Category.Kind.EXPENSE)
    fruit = ChartOfAccounts.save_category(book=book, name="Fruit", kind=Category.Kind.EXPENSE, parent=food)
    unused = ChartOfAccounts.save_category(book=book, name="Unused", kind=Category.Kind.EXPENSE)
    salary = ChartOfAccounts.save_category(book=book, name="Salary", kind=Category.Kind.INCOME)
    operation_recorder(kind=Operation.Kind.OPENING, account=wallet, amount_minor=1000)
    operation_recorder(kind=Operation.Kind.TRANSFER, account=wallet, target_account=reserve, amount_minor=900)
    operation_recorder(kind=Operation.Kind.INCOME, account=wallet, category=salary, amount_minor=1500)
    operation_recorder(kind=Operation.Kind.INCOME, account=foreign, category=salary, amount_minor=500)
    operation_recorder(kind=Operation.Kind.EXPENSE, account=wallet, category=food, amount_minor=200)
    operation_recorder(kind=Operation.Kind.EXPENSE, account=wallet, category=fruit, amount_minor=100)
    _record_reversal(book=book, user=user, account=wallet, category=fruit, amount_minor=30)
    _record_reversal(book=book, user=user, account=wallet, category=salary, amount_minor=200)
    Operation.objects.create(
        book=book, kind=Operation.Kind.EXPENSE, currency=rub, posted_on=POSTED_ON, created_by=user, category=unused,
        account=wallet, description="Fully refunded", amount_minor=0, is_reversed=True,
    )

    summary = LedgerReports.get_period_summary(book=book, start=POSTED_ON, end=POSTED_ON)
    reports = {report.currency.code: report for report in summary.currencies}

    assert {
        code: (report.totals.income_minor, report.totals.expense_minor, report.totals.net_minor)
        for code, report in reports.items()
    } == {"EUR": (500, 0, 500), "RUB": (1300, 270, 1030)}
    assert [(row.path, row.depth, row.amount_minor, row.own_minor) for row in reports["RUB"].rows] == [
        (("Salary",), 0, 1300, 1300),
        (("Food",), 0, 270, 200),
        (("Food", "Fruit"), 1, 70, 70),
    ]
    assert reports["RUB"].tree[1].children == (reports["RUB"].rows[2],)
    assert reports["RUB"].previous_totals is None
    assert LedgerReports.get_accounts_with_balances(book=book).get(pk=wallet.pk).balance == 1130

def test_monthly_turnover_uses_five_calendar_years_around_the_start_date(
    book: Book, rub: Currency, user: User, operation_recorder: Callable[..., Operation],
) -> None:
    wallet = ChartOfAccounts.save_account(book=book, name="Wallet", currency=rub, users=[user])
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    foreign = ChartOfAccounts.save_account(book=book, name="Euro account", currency=euros, users=[user])
    house = ChartOfAccounts.save_category(book=book, name="House", kind=Category.Kind.EXPENSE)
    supplies = ChartOfAccounts.save_category(book=book, name="Supplies", kind=house.kind, parent=house)
    unrelated = ChartOfAccounts.save_category(book=book, name="Transport", kind=house.kind)
    rental = ChartOfAccounts.save_category(book=book, name="House rental", kind=Category.Kind.INCOME)

    for posted_on, category, amount_minor in (
        (date(2021, 12, 31), house, 1100),
        (date(2022, 1, 1), house, 101),
        (date(2024, 2, 1), house, 120),
        (POSTED_ON, supplies, 60),
        (POSTED_ON, unrelated, 3000),
        (POSTED_ON, rental, 50),
        (date(2025, 9, 10), house, 800),
        (date(2027, 1, 1), house, 1200),
    ):
        operation_recorder(
            kind=category.kind, account=wallet, category=category, posted_on=posted_on, amount_minor=amount_minor,
        )

    operation_recorder(
        kind=rental.kind, account=foreign, category=rental, posted_on=date(2026, 12, 31), amount_minor=321,
    )
    _record_reversal(book=book, user=user, account=wallet, category=supplies, amount_minor=30)
    _record_reversal(book=book, user=user, account=wallet, category=rental, amount_minor=50)

    summary = LedgerReports.get_period_summary(
        book=book, start=POSTED_ON, end=date(2025, 1, 1), category="HOUSE", amount_from=Decimal("20"),
        include_monthly=True,
    )
    euro_report, ruble_report = summary.currencies

    assert (euro_report.currency.code, ruble_report.currency.code) == ("EUR", "RUB")
    assert not ruble_report.rows and ruble_report.totals.expense_minor == 30
    assert {series.year: series.amounts_minor for series in ruble_report.monthly_expense} == {
        2022: (101,) + (None,) * 11,
        2024: (None, 150) + (None,) * 10,
        2025: (None,) * 8 + (800,) + (None,) * 3,
    }
    assert {series.year: series.amounts_minor for series in ruble_report.monthly_income} == {
        2024: (None, 0) + (None,) * 10,
    }
    assert {series.year: series.amounts_minor for series in euro_report.monthly_income} == {
        2026: (None,) * 11 + (321,),
    }
    assert not euro_report.monthly_expense

def test_default_period_is_inclusive_and_clamps_the_previous_year(
    book: Book, rub: Currency, user: User, operation_recorder: Callable[..., Operation], time_machine: TimeMachineFixture,
) -> None:
    account = ChartOfAccounts.save_account(book=book, name="Wallet", currency=rub, users=[user])
    food = ChartOfAccounts.save_category(book=book, name="Food", kind=Category.Kind.EXPENSE)
    previous_only = ChartOfAccounts.save_category(book=book, name="Fruit", kind=Category.Kind.EXPENSE, parent=food)
    time_machine.move_to(datetime(2024, 2, 28, 18, tzinfo=UTC), tick=False)

    for posted_on, category, amount_minor in [
        (date(2024, 1, 30), food, 900),
        (date(2024, 1, 31), food, 180),
        (date(2024, 2, 29), food, 80),
        (date(2024, 3, 1), food, 600),
        (date(2023, 1, 30), food, 900),
        (date(2023, 1, 31), food, 70),
        (date(2023, 2, 28), previous_only, 40),
        (date(2023, 3, 1), food, 600),
    ]:
        operation_recorder(
            kind=Operation.Kind.EXPENSE, account=account, category=category,
            posted_on=posted_on, amount_minor=amount_minor,
        )

    with timezone.override("Asia/Novosibirsk"):
        summary = LedgerReports.get_period_summary(book=book, comparison=ReportComparison.YEAR)

    assert (summary.start, summary.end) == (date(2024, 1, 31), date(2024, 2, 29))
    assert (summary.previous_start, summary.previous_end) == (date(2023, 1, 31), date(2023, 2, 28))
    report, = summary.currencies
    assert report.totals.expense_minor == 260
    assert report.previous_totals is not None
    assert report.previous_totals.expense_minor == 110
    assert [(row.path, row.amount_minor, row.previous_minor) for row in report.rows] == [
        (("Food",), 260, 110),
        (("Food", "Fruit"), 0, 40),
    ]

def test_month_comparison_uses_the_same_calendar_days_where_possible(book: Book) -> None:
    summary = LedgerReports.get_period_summary(
        book=book, start=date(2024, 3, 10), end=date(2024, 3, 31), comparison=ReportComparison.MONTH,
    )

    assert (summary.previous_start, summary.previous_end) == (date(2024, 2, 10), date(2024, 2, 29))

def test_summary_rejects_an_inverted_period(book: Book) -> None:

    with pytest.raises(ValidationError, match="The start date must not be after the end date"):
        LedgerReports.get_period_summary(book=book, start=date(2024, 3, 1), end=POSTED_ON)
