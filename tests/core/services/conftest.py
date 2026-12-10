from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from deneg.core.models import Account, Book, Currency, User

@pytest.fixture
def account(book: Book, rub: Currency, user: User) -> Account:
    from deneg.core.services.ledger import ChartOfAccounts

    return ChartOfAccounts.save_account(book=book, name="Cash", currency=rub, users=[user])
