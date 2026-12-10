from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import pytest
from django.db import IntegrityError, transaction

from deneg.core.models import Account, Category, Operation

if TYPE_CHECKING:
    from deneg.core.models import Book, Currency, User

@pytest.mark.parametrize(
    "kind,amount_minor,has_account,has_category,target_side,constraint",
    [
        pytest.param(None, 0, True, True, None, r"\bkind\b", id="zero-without-kind"),
        pytest.param(5, 0, True, False, None, "core_operation_sides", id="unknown-kind-at-zero"),
        pytest.param(Operation.Kind.EXPENSE, 1, True, False, None, "core_operation_sides", id="expense-without-category"),
        pytest.param(Operation.Kind.EXPENSE, 0, True, False, None, "core_operation_sides", id="zero-expense-without-category"),
        pytest.param(Operation.Kind.INCOME, 1, False, True, None, "core_operation_sides", id="income-without-account"),
        pytest.param(Operation.Kind.TRANSFER, 1, True, False, None, "core_operation_sides", id="no-transfer-destination"),
        pytest.param(Operation.Kind.TRANSFER, 1, True, True, "other", "core_operation_sides", id="categorized-transfer"),
        pytest.param(Operation.Kind.TRANSFER, 1, True, False, "same", "core_distinct_operation_accounts", id="self-transfer"),
        pytest.param(Operation.Kind.OPENING, 1, True, True, None, "core_operation_sides", id="categorized-opening"),
    ],
)
def test_database_rejects_invalid_operation_sides(
    book: Book, rub: Currency, user: User, kind: int | None, amount_minor: int, has_account: bool, has_category: bool,
    target_side: str | None, constraint: str,
) -> None:
    account = Account.objects.create(book=book, currency=rub, name="Wallet")
    target = Account.objects.create(book=book, currency=rub, name="Savings")
    category = Category.objects.create(book=book, kind=Category.Kind.EXPENSE, name="Food")
    destinations = {None: None, "same": account, "other": target}

    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        Operation.objects.create(
            book=book, currency=rub, created_by=user, posted_on=date(2026, 12, 9),
            kind=kind, amount_minor=amount_minor, description="Example",
            account=account if has_account else None, category=category if has_category else None,
            target_account=destinations[target_side],
        )
