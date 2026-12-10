from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.urls import reverse

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client

    from deneg.core.models import Account, Book, Category, Currency, Operation, User

@pytest.fixture
def ledger_client(
    request_client: Callable[..., Client], user: User, book: Book, rub: Currency, url_categories: str,
) -> Client:
    client = request_client(user=user, enforce_csrf_checks=True)
    assert client.get(url_categories).status_code == 200
    return client

@pytest.fixture
def bank(book: Book, rub: Currency, user: User) -> Account:
    from deneg.core.services.ledger import ChartOfAccounts

    return ChartOfAccounts.save_account(book=book, name="Bank", currency=rub, users=[user])

@pytest.fixture
def reserve(book: Book, rub: Currency, user: User) -> Account:
    from deneg.core.services.ledger import ChartOfAccounts

    return ChartOfAccounts.save_account(book=book, name="Reserve", currency=rub, users=[user])

@pytest.fixture
def expense_category(book: Book) -> Category:
    from deneg.core.models import Category
    from deneg.core.services.ledger import ChartOfAccounts

    return ChartOfAccounts.save_category(book=book, name="Food", kind=Category.Kind.EXPENSE)

@pytest.fixture
def income_category(book: Book) -> Category:
    from deneg.core.models import Category
    from deneg.core.services.ledger import ChartOfAccounts

    return ChartOfAccounts.save_category(book=book, name="Contract work", kind=Category.Kind.INCOME)

@pytest.fixture
def url_operation_edit() -> Callable[[Operation], str]:
    return lambda operation: reverse("deneg:operation_edit", args=[operation.pk])

@pytest.fixture
def url_operation_delete() -> Callable[[Operation], str]:
    return lambda operation: reverse("deneg:operation_delete", args=[operation.pk])

@pytest.fixture
def url_operation_description() -> Callable[[Operation], str]:
    return lambda operation: reverse("deneg:operation_description", args=[operation.pk])

@pytest.fixture
def url_transfers() -> str:
    return reverse("deneg:transfers")

@pytest.fixture
def url_category_branch() -> Callable[..., str]:

    def branch(category: Category, **query: str | int) -> str:
        return reverse("deneg:category_branch", args=[category.pk], query=query)

    return branch

@pytest.fixture
def url_operation_suggestions() -> str:
    return reverse("deneg:operation_suggestions")
