from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import pytest
from django.urls import NoReverseMatch, reverse

from deneg.core.models import Book, Category, Currency, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal

if TYPE_CHECKING:
    from pytest_djangoapp.fixtures.admin import AdminClient

@pytest.fixture
def category_branch(book: Book) -> tuple[Category, Category]:
    root = ChartOfAccounts.save_category(book=book, name="Food", kind=Category.Kind.EXPENSE)
    child = ChartOfAccounts.save_category(book=book, name="Groceries", kind=Category.Kind.EXPENSE, parent=root)
    return root, child

def test_admin_lists_only_the_current_level(
    admin_client: AdminClient, category_branch: tuple[Category, Category],
) -> None:
    admin_client.configure(app=Category._meta.app_label, model=Category)
    root, child = category_branch

    roots_page = admin_client.call_listing(follow=False)
    children_page = admin_client.call_listing(follow=False, query_params={"pid": root.pk})

    assert roots_page.status_code == children_page.status_code == 200
    assert f"href=\"?pid={root.pk}\"".encode() in roots_page.content
    assert child.name.encode() not in roots_page.content
    assert child.name.encode() in children_page.content

def test_admin_refuses_to_pick_one_of_multiple_books(
    admin_client: AdminClient, book: Book,
) -> None:
    admin_client.configure(app=Category._meta.app_label, model=Category)
    Book.objects.create(name="Other book")

    list_page = admin_client.call_listing(follow=False)
    add_page = admin_client.client.get(admin_client.url_add)

    assert list_page.status_code == add_page.status_code == 404

def test_admin_rejects_an_invalid_parent(admin_client: AdminClient, book: Book) -> None:
    admin_client.configure(app=Category._meta.app_label, model=Category)

    invalid_page = admin_client.call_listing(follow=False, query_params={"pid": "not-a-number"})

    assert invalid_page.status_code == 404

def test_admin_creates_and_renames_categories(
    admin_client: AdminClient, category_branch: tuple[Category, Category],
) -> None:
    admin_client.configure(app=Category._meta.app_label, model=Category)
    root, child = category_branch
    administrator = admin_client.client.user

    added = admin_client.call_add({
        "name": "Dining", "kind": Category.Kind.EXPENSE, "parent": root.pk, "user": administrator.pk, "accepts_operations": "on",
    }, follow=False)
    changed = admin_client.call_change(root, data={"name": "Meals", "parent": ""}, follow=False)

    assert added.status_code == changed.status_code == 302
    dining = Category.objects.get(book_id=root.book_id, parent=root, name="Dining", kind=Category.Kind.EXPENSE)
    assert dining.accepts_operations
    assert dining.user_id == administrator.pk
    root.refresh_from_db()
    child.refresh_from_db()
    assert root.name == "Meals"
    assert not root.accepts_operations
    assert child.parent_id == root.pk

def test_admin_rejects_an_invalid_category_kind(admin_client: AdminClient, book: Book) -> None:
    admin_client.configure(app=Category._meta.app_label, model=Category)

    response = admin_client.call_add(
        {"name": "Unexpected category", "kind": "invalid"}, follow=False, headers={"Accept-Language": "en"},
    )

    assert response.status_code == 200
    assert b"Select a valid choice" in response.content
    assert not book.categories.exists()

def test_admin_rejects_a_cycle_without_saving_changes(
    admin_client: AdminClient, category_branch: tuple[Category, Category],
) -> None:
    admin_client.configure(app=Category._meta.app_label, model=Category)
    root, child = category_branch
    original_name = root.name

    response = admin_client.call_change(
        root, data={"name": "Changed name", "parent": child.pk}, follow=False, headers={"Accept-Language": "en"},
    )

    assert response.status_code == 200
    assert b"A category cannot be its own ancestor." in response.content
    root.refresh_from_db()
    assert root.name == original_name
    assert root.parent_id is None

@pytest.fixture
def url_admin_category_delete(category_branch: tuple[Category, Category]) -> str:
    return reverse("admin:core_category_delete", args=[category_branch[1].pk])

def test_admin_cannot_delete_a_posted_category(
    admin_client: AdminClient, category_branch: tuple[Category, Category], rub: Currency, url_admin_category_delete: str,
) -> None:
    admin_client.configure(app=Category._meta.app_label, model=Category)
    administrator = admin_client.client.user
    root, child = category_branch
    account = ChartOfAccounts.save_account(book=root.book, name="Cash", currency=rub, users=[administrator])
    operation = Journal.create_operation(
        book=root.book, actor=administrator, kind=Operation.Kind.EXPENSE, posted_on=date(2026, 12, 9),
        description="Milk", amount_minor=200, account=account, category=child,
    )

    response = admin_client.client.post(url_admin_category_delete, {"post": "yes"})

    assert response.status_code == 403
    assert Category.objects.filter(pk=child.pk).exists()
    operation.refresh_from_db()
    assert operation.category == child

def test_operations_have_no_admin_routes() -> None:

    with pytest.raises(NoReverseMatch, match="core_operation_changelist"):
        reverse("admin:core_operation_changelist")
