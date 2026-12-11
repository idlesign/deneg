from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import pytest
from django.db import connection
from django.test.html import Element, parse_html
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from deneg.core.models import Category, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal

from .support import Markup, follow_hx_location

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpResponse
    from django.test import Client
    from time_machine import TimeMachineFixture

    from deneg.core.models import Account, Book, User

_DAY = date(2025, 6, 11)

def _operation_rows(response: HttpResponse) -> list[Element]:
    tbody = next(Markup.iter_elements(parse_html(response.content.decode()), "tbody"))
    return list(Markup.iter_elements(tbody, "tr"))

@pytest.fixture
def url_category_edit() -> Callable[[Category], str]:
    return lambda category: reverse("deneg:category_edit", args=[category.pk])

@pytest.fixture
def url_category_create() -> str:
    return reverse("deneg:category_create")

@pytest.fixture
def lunch(book: Book, expense_category: Category) -> Category:
    return ChartOfAccounts.save_category(book=book, name="Lunch", kind=expense_category.kind, parent=expense_category)

@pytest.fixture
def expense_recorder(book: Book, user: User, bank: Account) -> Callable[[Category, str], Operation]:

    def record(category: Category, description: str) -> Operation:
        return Journal.create_operation(
            book=book, actor=user, account=bank, category=category, kind=Operation.Kind.EXPENSE,
            posted_on=_DAY, description=description, amount_minor=3456,
        )

    return record

def test_branch_includes_descendants_and_can_be_filtered_in_place(
    ledger_client: Client, url_categories: str, url_category_branch: Callable[..., str],
    book: Book, expense_category: Category, lunch: Category,
    expense_recorder: Callable[[Category, str], Operation],
) -> None:
    delivery = ChartOfAccounts.save_category(book=book, name="Delivery", kind=lunch.kind, parent=lunch)
    transport = ChartOfAccounts.save_category(book=book, name="Transport", kind=lunch.kind)
    selected_rows = {
        "Market purchase": "Food",
        "Cafe bill": "Food / Lunch",
        "Home meal": "Food / Lunch / Delivery",
    }
    expense_recorder(expense_category, "Market purchase")
    expense_recorder(lunch, "Cafe bill")
    expense_recorder(delivery, "Home meal")
    expense_recorder(transport, "Taxi fare")
    branch_url = url_category_branch(expense_category)
    index = ledger_client.get(url_categories)

    with CaptureQueriesContext(connection) as queries:
        branch = ledger_client.get(branch_url)

    category_source = f"FROM {connection.ops.quote_name(Category._meta.db_table)}"
    category_reads = sum(category_source in query["sql"] for query in queries)
    filtered = ledger_client.get(branch_url, {"description": "meal"})

    assert index.status_code == branch.status_code == 200
    assert category_reads == 1
    assert f"href=\"{branch_url}\"".encode() in index.content
    assert len(_operation_rows(index)) == 4
    assert b"Taxi fare" not in branch.content
    rows = _operation_rows(branch)
    assert len(rows) == len(selected_rows)
    index_table = next(Markup.iter_elements(parse_html(index.content.decode()), "thead"))
    branch_page = parse_html(branch.content.decode())
    branch_table = next(Markup.iter_elements(branch_page, "thead"))
    assert "Category" in index_table and "Category" not in branch_table
    navigation = next(Markup.iter_elements(branch_page, "nav"))
    operations_link = next(link for link in Markup.iter_elements(navigation, "a") if "Operations" in link)
    menu_attributes = dict(operations_link.attributes)
    assert menu_attributes["href"] == url_categories and "bg-accent" in menu_attributes["class"]

    for description, path in selected_rows.items():
        row = next(row for row in rows if description in row)
        assert (path in row) == (path != expense_category.name)

    assert filtered.status_code == 200
    filtered_row, = _operation_rows(filtered)
    assert "Home meal" in filtered_row

def test_tree_marks_only_categories_linked_to_the_current_user(
    ledger_client: Client, url_category_branch: Callable[..., str], book: Book, expense_category: Category, lunch: Category,
    user: User, user_create: Callable[..., User],
) -> None:
    expense_category.user = user
    expense_category.save(update_fields=["user"])
    other = ChartOfAccounts.save_category(
        book=book, name="Delivery", kind=expense_category.kind, parent=expense_category, user=user_create(),
    )

    response = ledger_client.get(url_category_branch(expense_category))

    assert response.status_code == 200
    page = parse_html(response.content.decode())
    heading = Markup.get_by_id(page, "h2", "branch-heading")
    assert Markup.get_text(heading).strip() == "Food ★"
    tree = Markup.get_by_id(page, "nav", "category-tree")
    links = {dict(link.attributes)["href"]: Markup.get_text(link).strip() for link in Markup.iter_elements(tree, "a")}
    assert [links[url_category_branch(category)] for category in (expense_category, lunch, other)] == [
        "Food ★", "Lunch", "Delivery",
    ]

def test_subcategory_form_opens_and_saves_in_a_dialog(
    ledger_client: Client, book: Book, expense_category: Category, url_category_create: str,
    url_category_branch: Callable[..., str], user: User, user_create: Callable[..., User],
) -> None:
    expense_category.user = user
    expense_category.save(update_fields=["user"])
    partner = user_create()
    headers = {"HX-Request": "true", "HX-Target": "action-dialog-content"}
    branch = ledger_client.get(url_category_branch(expense_category))
    tree = parse_html(branch.content.decode())
    add_link, = [
        node for node in Markup.iter_elements(tree, "a") if dict(node.attributes).get("title") == "Add subcategory"
    ]
    endpoint = dict(add_link.attributes)["href"]

    form = ledger_client.get(endpoint, headers=headers)
    saved = ledger_client.post(endpoint, {
        "csrfmiddlewaretoken": ledger_client.cookies["csrftoken"].value,
        "name": "New branch", "kind": expense_category.kind, "parent": expense_category.pk,
        "user": partner.pk,
        "accepts_operations": "on",
    }, headers=headers)

    assert endpoint == f"{url_category_create}?parent={expense_category.pk}"
    assert dict(add_link.attributes)["hx-target"] == "#action-dialog-content"
    assert b"id=\"dialog-heading\"" in form.content and b"<main " not in form.content
    assert b"data-filter-select" in form.content
    form_page = parse_html(form.content.decode())
    parent = Markup.get_by_id(form_page, "select", "id_parent")
    assert "Food ★" in parent
    acceptance = Markup.get_by_id(form_page, "input", "id_accepts_operations")
    assert dict(acceptance.attributes)["type"] == "checkbox" and "checked" in dict(acceptance.attributes)
    created = book.categories.get(name="New branch")
    assert created.parent == expense_category
    assert created.user_id == partner.pk
    assert created.accepts_operations
    assert saved.headers["HX-Redirect"] == url_category_branch(created)

def test_category_changes_keep_the_amount_and_assignments(
    ledger_client: Client, expense_category: Category, lunch: Category, expense_recorder: Callable[[Category, str], Operation],
    url_category_edit: Callable[[Category], str], url_category_branch: Callable[..., str], user: User,
) -> None:
    lunch.user = user
    lunch.save(update_fields=["user"])
    operation = expense_recorder(lunch, "Lunch receipt")
    before = (operation.account_id, operation.category_id, operation.amount_minor)
    body = {
        "csrfmiddlewaretoken": ledger_client.cookies["csrftoken"].value,
        "name": "Meals away",
        "parent": expense_category.pk,
        "user": "",
    }
    edit_url = url_category_edit(lunch)

    form = ledger_client.get(edit_url)
    response = ledger_client.post(edit_url, body, follow=True)

    assert form.status_code == 200
    users = Markup.get_by_id(parse_html(form.content.decode()), "select", "id_user")
    assert [
        attrs["value"] for option in Markup.iter_elements(users, "option") if "selected" in (attrs := dict(option.attributes))
    ] == [f"{user.pk}"]
    assert response.status_code == 200
    assert response.redirect_chain == [(url_category_branch(lunch), 302)]
    lunch.refresh_from_db()
    operation.refresh_from_db()
    assert lunch.name == "Meals away"
    assert lunch.parent_id == expense_category.pk
    assert lunch.user_id is None
    assert not lunch.accepts_operations
    assert (operation.account_id, operation.category_id, operation.amount_minor) == before
    row, = _operation_rows(response)
    assert "Lunch receipt" in row
    heading = Markup.get_by_id(parse_html(response.content.decode()), "h2", "branch-heading")
    assert "Food / Meals away" in heading

@pytest.mark.parametrize("inline", (False, True), ids=("ordinary", "inline"))
def test_operation_edit_returns_to_the_same_page_of_the_category(
    ledger_client: Client, bank: Account, lunch: Category, expense_recorder: Callable[[Category, str], Operation],
    url_category_branch: Callable[..., str], url_operation_edit: Callable[[Operation], str],
    time_machine: TimeMachineFixture, inline: bool,
) -> None:
    time_machine.move_to(datetime(2026, 1, 16, 8, tzinfo=UTC), tick=False)
    oldest = expense_recorder(lunch, "Original bill")

    for number in range(20):
        expense_recorder(lunch, f"Later bill {number:02}")

    branch_url = url_category_branch(lunch)
    return_to = url_category_branch(lunch, page=2)
    edit_url = url_operation_edit(oldest)
    return_query = urlencode({"return_to": return_to})
    edit_link = f"{edit_url}?{return_query}"
    first_page = ledger_client.get(branch_url)
    second_page = ledger_client.get(return_to)

    assert first_page.status_code == second_page.status_code == 200
    assert len(_operation_rows(first_page)) == 20
    row, = _operation_rows(second_page)
    total = next(Markup.iter_elements(parse_html(second_page.content.decode()), "tfoot"))
    assert "On this page" in total and "-34.56" in total
    assert "All matching operations" in total and "-725.76" in total
    assert "Total" not in total
    assert b"21 operations" not in second_page.content
    assert "Original bill" in row
    assert dict(Markup.get_operation_date_link(row).attributes)["href"] == edit_link
    assert f"href=\"{return_to}\"".encode() in first_page.content

    headers = {
        "HX-Request": "true", "HX-Target": "operation-panel", "HX-Current-URL": f"http://testserver{return_to}",
    } if inline else {}
    response = ledger_client.post(edit_url, {
        "csrfmiddlewaretoken": ledger_client.cookies["csrftoken"].value,
        "description": "Corrected bill", "amount": "34.56",
        "account": bank.pk, "category": lunch.pk, "posted_on": _DAY.isoformat(), "return_to": return_to,
    }, headers=headers, follow=not inline)

    if inline:
        response = follow_hx_location(ledger_client, response)
        assert response.headers["HX-Replace-Url"] == return_to

    else:
        assert response.redirect_chain == [(return_to, 302)]

    assert response.status_code == 200
    row, = _operation_rows(response)
    assert "Corrected bill" in row

def test_category_link_opens_the_page_that_contains_the_anchored_operation(
    ledger_client: Client, url_categories: str, url_category_branch: Callable[..., str],
    lunch: Category, expense_recorder: Callable[[Category, str], Operation],
) -> None:
    anchor = expense_recorder(lunch, "Old ticket")
    expense_recorder(lunch, "New ticket")
    expense_recorder(lunch, "Unrelated operation")
    filters = {"description": "ticket", "page_size": "1"}
    listing = ledger_client.get(url_categories, {**filters, "page": 2})
    row, = _operation_rows(listing)
    link = next(node for node in Markup.iter_elements(row, "a") if Markup.get_text(node).strip() == "Food / Lunch")
    expected = url_category_branch(lunch, **filters, operation=anchor.pk)

    assert dict(link.attributes)["href"] == f"{expected}#operation-{anchor.pk}"
    assert "title" not in dict(link.attributes)
    branch = ledger_client.get(expected)
    located, = _operation_rows(branch)
    assert dict(located.attributes)["id"] == f"operation-{anchor.pk}"
    assert "Old ticket" in located
    account_link = next(node for node in Markup.iter_elements(located, "a") if Markup.get_text(node).strip() == "Bank ★")
    assert dict(account_link.attributes)["href"] == url_category_branch(lunch, **filters, account=anchor.account_id)
    assert branch.content.index(b"aria-label=\"Previous\"") < branch.content.index(b"id=\"jump-page\"")
    results = Markup.get_by_id(parse_html(branch.content.decode()), "div", "category-results")
    pagination, = Markup.iter_elements(results, "nav")
    attributes = dict(pagination.attributes)
    assert (attributes["hx-target"], attributes["hx-swap"]) == ("#category-results", "outerHTML")
    jump_form, = Markup.iter_elements(pagination, "form")
    jump_input = dict(Markup.get_by_id(jump_form, "input", "jump-page").attributes)
    assert (jump_input["value"], jump_input["aria-label"], jump_input["aria-current"]) == ("2", "Page", "page")
    inputs = (dict(field.attributes) for field in Markup.iter_elements(jump_form, "input"))
    assert {field["name"]: field["value"] for field in inputs if field.get("type") == "hidden"} == filters

def test_category_edit_rejects_reparenting_to_its_descendant(
    ledger_client: Client, expense_category: Category, lunch: Category, url_category_edit: Callable[[Category], str],
) -> None:

    response = ledger_client.post(url_category_edit(expense_category), {
        "csrfmiddlewaretoken": ledger_client.cookies["csrftoken"].value,
        "name": "Attempted rename", "parent": lunch.pk,
    })

    assert response.status_code == 200
    assert b"A category cannot be its own ancestor." in response.content
    expense_category.refresh_from_db()
    assert (expense_category.name, expense_category.parent_id) == ("Food", None)
