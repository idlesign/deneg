from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from json import loads
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from django.test.html import parse_html
from django.utils.formats import date_format

from deneg.core.forms.operations import TRANSFER_CHOICE, OperationOrder
from deneg.core.models import Currency, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal

from .support import Markup, follow_hx_location, get_csrf_fields

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpResponse
    from django.test import Client
    from pytest_djangoapp.fixtures.db import Queries
    from time_machine import TimeMachineFixture

    from deneg.core.models import Account, Book, Category, User

_HTMX = {"HX-Request": "true"}
_EDITOR = {**_HTMX, "HX-Target": "operation-panel"}
_POSTED_ON = date(2025, 6, 11)

def _input_values(response: HttpResponse) -> dict[str, str]:
    page = parse_html(response.content.decode())
    attributes = (dict(node.attributes) for node in Markup.iter_elements(page, "input"))
    return {attrs["name"]: attrs.get("value", "") for attrs in attributes if attrs.get("name")}

def _descriptions(response: HttpResponse) -> set[str]:
    page = parse_html(response.content.decode())
    table = next(Markup.iter_elements(page, "tbody"))
    return {
        " ".join(Markup.get_operation_description(row).split())
        for row in Markup.iter_elements(table, "tr")
    }

@pytest.fixture
def expense_factory(book: Book, user: User, bank: Account, expense_category: Category) -> Callable[..., Operation]:

    def record_expense(description: str, amount_minor: int = 1250, posted_on: date = _POSTED_ON) -> Operation:
        return Journal.create_operation(
            book=book, actor=user, account=bank, category=expense_category, kind=Operation.Kind.EXPENSE,
            posted_on=posted_on, description=description, amount_minor=amount_minor,
        )

    return record_expense

@pytest.mark.parametrize(
    ("tolerance", "matched", "total"),
    [
        pytest.param(None, {"exact"}, "-10", id="exact"),
        pytest.param("0,01", {"exact", "low", "high"}, "-30", id="inclusive-range"),
    ],
)
def test_categories_filter_description_amount_and_period(
    ledger_client: Client, url_categories: str, expense_factory: Callable[..., Operation],
    db_queries: Queries, tolerance: str | None, matched: set[str], total: str,
) -> None:
    start = _POSTED_ON - timedelta(days=1)
    end = _POSTED_ON + timedelta(days=1)
    candidates = {
        "exact": expense_factory("At the Weekly   Market today", 1000),
        "low": expense_factory("Weekly Market low boundary", 999, start),
        "high": expense_factory("Weekly Market high boundary", 1001, end),
    }
    expense_factory("Weekly Market below range", 998, start)
    expense_factory("Weekly Market above range", 1002, end)
    expense_factory("Weekly Market before period", 1000, start - timedelta(days=1))
    expense_factory("Weekly Market after period", 1000, end + timedelta(days=1))
    expense_factory("Other description", 1000)
    query = {"description": "weekly market", "amount": "10,00", "start": start.isoformat(), "end": end.isoformat()}

    if tolerance is not None:
        query["tolerance"] = tolerance

    with db_queries.scope(expect=13):
        complete = ledger_client.get(url_categories, query)

    with db_queries.scope(expect=9):
        fragment = ledger_client.get(url_categories, query, headers=_HTMX)

    assert complete.status_code == fragment.status_code == 200
    descriptions = {" ".join(candidates[key].description.split()) for key in matched}
    assert _descriptions(complete) == _descriptions(fragment) == descriptions
    assert _input_values(complete)["tolerance"] == (tolerance or "0")
    assert b"id=\"category-tree\"" in complete.content and b"<footer" in complete.content
    assert b"id=\"category-tree\"" not in fragment.content and b"<footer" not in fragment.content
    assert b"id=\"category-results\"" in fragment.content and b"id=\"filter_description\"" not in fragment.content
    assert fragment.headers["HX-Replace-Url"] == f"{url_categories}?{urlencode(query)}"
    footer = next(Markup.iter_elements(parse_html(fragment.content.decode()), "tfoot"))
    assert Markup.get_text(footer).strip() == total

@pytest.mark.parametrize(("description", "language", "labels", "expected_total"), [
    pytest.param("", "ru", ["На странице", "На всех страницах"], "-5", id="empty-filter"),
    pytest.param("ticket", "en", ["On this page", "On all pages"], "-30", id="active-filter"),
])
def test_journal_excludes_transfers_from_page_and_list_totals_without_an_account(
    ledger_client: Client, url_categories: str, expense_factory: Callable[..., Operation],
    book: Book, user: User, bank: Account, reserve: Account, income_category: Category,
    description: str, language: str, labels: list[str], expected_total: str,
) -> None:
    Journal.create_operation(
        book=book, actor=user, account=bank, category=income_category, kind=Operation.Kind.INCOME,
        posted_on=_POSTED_ON, description="Settlement", amount_minor=2500,
    )
    expense_factory("Train ticket", 1000)
    expense_factory("Bus ticket", 2000)
    Journal.create_operation(
        book=book, actor=user, account=bank, target_account=reserve, kind=Operation.Kind.TRANSFER,
        posted_on=_POSTED_ON, description="Transfer for ticket", amount_minor=7000,
    )

    response = ledger_client.get(url_categories, {
        "description": description, "amount": "", "tolerance": "0", "sort": OperationOrder.ADDED, "page_size": 2,
    }, headers={**_HTMX, "Accept-Language": language})

    assert response.status_code == 200
    assert _descriptions(response) == {"Bus ticket", "Transfer for ticket"}
    footer = next(Markup.iter_elements(parse_html(response.content.decode()), "tfoot"))
    assert Markup.get_text(footer).strip() == f"{labels[0]}-20{labels[1]}{expected_total}"

def test_amount_filter_uses_per_currency_precision(
    ledger_client: Client, url_categories: str, book: Book, user: User, expense_category: Category,
    expense_factory: Callable[..., Operation],
) -> None:
    ruble_entry = expense_factory("Rubles", 10000)
    yen = Currency.objects.create(code="JPY", minor_digits=0)
    account = ChartOfAccounts.save_account(book=book, name="Yen account", currency=yen, users=[user])

    for description, amount_minor in (("Yen", 100), ("One more yen", 101), ("Ten thousand yen", 10000)):
        Journal.create_operation(
            book=book, actor=user, account=account, category=expense_category, kind=Operation.Kind.EXPENSE,
            posted_on=_POSTED_ON, description=description, amount_minor=amount_minor,
        )

    exact = ledger_client.get(url_categories, {"amount": "100"})
    tolerant = ledger_client.get(url_categories, {"amount": "100", "tolerance": "1"})
    selected = ledger_client.get(url_categories, {"amount": "100", "account": account.pk})

    assert _descriptions(exact) == {ruble_entry.description, "Yen"}
    assert _descriptions(tolerant) == {ruble_entry.description, "Yen", "One more yen"}
    assert _descriptions(selected) == {"Yen"}

def test_journal_sorts_by_operation_date_with_an_id_tie_breaker(
    ledger_client: Client, url_categories: str, expense_factory: Callable[..., Operation], time_machine: TimeMachineFixture,
) -> None:
    clock = datetime(2025, 6, 12, 12, tzinfo=UTC)
    time_machine.move_to(clock + timedelta(days=1), tick=False)
    lower_id = expense_factory("Later creation, same operation date")
    time_machine.move_to(clock, tick=False)
    higher_id = expense_factory("Earlier creation, same operation date")
    time_machine.move_to(clock + timedelta(days=2), tick=False)
    backdated = expense_factory("Last added, earlier operation date", posted_on=_POSTED_ON - timedelta(days=1))

    for query, order, expected in (
        ({}, OperationOrder.ADDED, (backdated, lower_id, higher_id)),
        ({"sort": OperationOrder.POSTED}, OperationOrder.POSTED, (higher_id, lower_id, backdated)),
    ):
        response = ledger_client.get(url_categories, query)

        assert response.status_code == 200
        page = parse_html(response.content.decode())
        table = next(Markup.iter_elements(page, "tbody"))
        assert [dict(row.attributes)["id"] for row in Markup.iter_elements(table, "tr")] == [
            f"operation-{operation.pk}" for operation in expected
        ]
        sort = Markup.get_by_id(page, "select", "filter_sort")
        options = (dict(option.attributes) for option in Markup.iter_elements(sort, "option"))
        selected, = (option for option in options if "selected" in option)
        assert selected["value"] == order

def test_category_anchor_finds_the_page_in_operation_date_order(
    ledger_client: Client, url_category_branch: Callable[..., str], expense_category: Category,
    expense_factory: Callable[..., Operation], db_queries: Queries,
) -> None:
    earlier_date = _POSTED_ON - timedelta(days=1)
    expense_factory("Later operation date")
    expense_factory("Smaller ID on the same operation date", posted_on=earlier_date)
    backdated = expense_factory("Newly added with an earlier date", posted_on=earlier_date)
    expense_factory("Larger ID on the same operation date", posted_on=earlier_date)

    with db_queries.scope(expect=15):
        response = ledger_client.get(url_category_branch(expense_category), {
            "sort": OperationOrder.POSTED, "page_size": 1, "operation": backdated.pk,
        })

    assert response.status_code == 200
    assert _descriptions(response) == {backdated.description}
    jump = Markup.get_by_id(parse_html(response.content.decode()), "input", "jump-page")
    assert dict(jump.attributes)["value"] == "3"

def test_date_link_opens_the_editor_and_keeps_the_filters(
    ledger_client: Client, url_categories: str, url_operation_edit: Callable[[Operation], str],
    expense_factory: Callable[..., Operation], bank: Account, expense_category: Category, db_queries: Queries,
) -> None:
    selected = expense_factory("Train ticket")
    unselected = expense_factory("Grocery bill")
    filters = {"description": "ticket", "amount": "12.50", "start": _POSTED_ON.isoformat()}
    filtered_url = f"{url_categories}?{urlencode(filters)}"
    filtered = ledger_client.get(filtered_url)
    page = parse_html(filtered.content.decode())
    navigation = next(Markup.iter_elements(page, "nav"))
    menu_link = next(node for node in Markup.iter_elements(navigation, "a") if "Operations" in node)
    menu_url = dict(menu_link.attributes)["href"]
    tbody = next(Markup.iter_elements(page, "tbody"))
    row, = Markup.iter_elements(tbody, "tr")
    date_link = Markup.get_operation_date_link(row)
    editor_url = dict(date_link.attributes)["href"]
    displayed_date = date_format(selected.posted_on, "SHORT_DATE_FORMAT")

    assert _descriptions(filtered) == {selected.description}
    assert menu_url == url_categories
    assert "title" not in dict(row.attributes)
    assert Markup.get_text(date_link).strip() == displayed_date
    assert dict(date_link.attributes)["aria-label"] == f"Edit operation: {displayed_date}"
    assert urlsplit(editor_url).path == url_operation_edit(selected)
    assert parse_qs(urlsplit(editor_url).query) == {"return_to": [filtered_url]}

    with db_queries.scope(expect=7):
        editor = ledger_client.get(editor_url, headers=_EDITOR)

    with db_queries.scope(expect=13):
        edited = ledger_client.post(url_operation_edit(selected), {
            **get_csrf_fields(ledger_client), "account": bank.pk,
            "category": expense_category.pk, "amount": "12.50", "posted_on": selected.posted_on.isoformat(),
            "description": "Corrected train ticket", "return_to": _input_values(editor)["return_to"],
        }, headers={**_EDITOR, "HX-Current-URL": f"http://testserver{url_categories}?description=grocery"})

    assert b"id=\"operation-panel\"" in editor.content and b"<main " not in editor.content
    assert b"hx-target=\"#operation-panel\"" in editor.content and b"Delete operation" in editor.content
    assert edited.status_code == 200
    assert "HX-Redirect" not in edited.headers
    assert loads(edited.headers["HX-Location"]) == {
        "path": filtered_url, "target": "#operation-dock", "swap": "innerHTML", "push": "false",
    }

    with db_queries.scope(expect=13):
        returned = follow_hx_location(ledger_client, edited)

    assert returned.headers["HX-Replace-Url"] == filtered_url
    assert b"<main " not in returned.content
    assert _descriptions(returned) == {"Corrected train ticket"}
    fragments = parse_html(returned.content.decode())
    panel = Markup.get_by_id(fragments, "section", "operation-panel")
    filter_panel = Markup.get_by_id(fragments, "details", "operation-filters")
    toasts = Markup.get_by_id(fragments, "div", "status-toasts")
    assert dict(panel.attributes)["data-operation-mode"] == "add"
    assert dict(filter_panel.attributes)["hx-swap-oob"] == "true"
    assert {
        attrs["name"]: attrs["value"]
        for field in Markup.iter_elements(filter_panel, "input")
        if (attrs := dict(field.attributes)).get("name") in filters
    } == filters
    assert "Operation updated." in toasts
    assert dict(toasts.attributes)["hx-swap-oob"] == "beforeend"
    reopened = ledger_client.get(menu_url)
    assert _descriptions(reopened) == {"Corrected train ticket", unselected.description}
    assert b"Operation updated." not in reopened.content

def test_transfer_list_accepts_transfers_and_filters_by_either_account(
    ledger_client: Client, url_transfers: str, bank: Account, reserve: Account,
    expense_factory: Callable[..., Operation], db_queries: Queries,
) -> None:
    expense_factory("Ordinary expense")

    with db_queries.scope(expect=19):
        response = ledger_client.post(url_transfers, {
            **get_csrf_fields(ledger_client), "category": TRANSFER_CHOICE, "account": bank.pk, "target_account": reserve.pk,
            "amount": "50", "posted_on": _POSTED_ON.isoformat(), "description": "Between accounts",
        }, headers=_HTMX)

    assert response.status_code == 200 and _descriptions(response) == {"Between accounts"}
    page = parse_html(response.content.decode())
    assert not list(Markup.iter_elements(page, "tfoot"))

    for picker_id in ("id_account", "id_target_account"):
        picker = Markup.get_by_id(page, "select", picker_id)
        assert {
            value: Markup.get_text(option) for option in Markup.iter_elements(picker, "option")
            if (value := dict(option.attributes)["value"])
        } == {f"{bank.pk}": "Bank ★ · -62.50\u00a0RUB", f"{reserve.pk}": "Reserve ★ · 50\u00a0RUB"}

    row, = Markup.iter_elements(next(Markup.iter_elements(page, "tbody")), "tr")
    description_cell = list(Markup.iter_elements(row, "td"))[1]
    outgoing_link, incoming_link = Markup.iter_elements(description_cell, "a")
    assert (Markup.get_text(outgoing_link), Markup.get_text(incoming_link)) == ("Bank ★", "Reserve ★")
    outgoing = ledger_client.get(dict(outgoing_link.attributes)["href"])
    incoming = ledger_client.get(dict(incoming_link.attributes)["href"])

    assert _descriptions(outgoing) == _descriptions(incoming) == {"Between accounts"}
    outgoing_total = next(Markup.iter_elements(parse_html(outgoing.content.decode()), "tfoot"))
    incoming_total = next(Markup.iter_elements(parse_html(incoming.content.decode()), "tfoot"))
    assert Markup.get_text(outgoing_total).strip() == "-50"
    assert Markup.get_text(incoming_total).strip() == "50"

def test_journal_shows_account_names_below_descriptions_and_marks_linked_accounts(
    ledger_client: Client, url_categories: str, expense_factory: Callable[..., Operation],
    book: Book, user_create: Callable[..., User], bank: Account,
) -> None:
    partner = user_create()
    other = ChartOfAccounts.save_account(book=book, name="Other account", currency=bank.currency, users=[partner])
    expense = expense_factory("Train ticket")
    outgoing = Journal.create_operation(
        book=book, actor=partner, account=bank, target_account=other, kind=Operation.Kind.TRANSFER,
        posted_on=_POSTED_ON, description="Outgoing transfer", amount_minor=5000,
    )
    incoming = Journal.create_operation(
        book=book, actor=partner, account=other, target_account=bank, kind=Operation.Kind.TRANSFER,
        posted_on=_POSTED_ON, description="Incoming transfer", amount_minor=5000,
    )

    start = _POSTED_ON.isoformat()
    response = ledger_client.get(url_categories, {"start": start, "page": 2})

    assert response.status_code == 200
    page = parse_html(response.content.decode())
    linked = (bank, "Bank ★")
    unrelated = (other, "Other account")

    for operation, accounts in ((expense, (linked,)), (outgoing, (linked, unrelated)), (incoming, (unrelated, linked))):
        row = Markup.get_by_id(page, "tr", f"operation-{operation.pk}")
        description_cell = list(Markup.iter_elements(row, "td"))[1]
        account_line = next(Markup.iter_elements(description_cell, "div"))
        separator = "".join(part for part in account_line.children if isinstance(part, str)).strip()
        assert separator == ("→" if len(accounts) == 2 else "")

        for (account, label), link in zip(accounts, Markup.iter_elements(account_line, "a"), strict=True):
            target = urlsplit(dict(link.attributes)["href"])
            assert Markup.get_text(link).strip() == label
            assert target.path == url_categories
            assert parse_qs(target.query) == {"start": [start], "account": [str(account.pk)]}

def test_inline_edit_changes_only_the_description_and_updates_the_search(
    ledger_client: Client, url_categories: str, expense_factory: Callable[..., Operation],
    url_operation_description: Callable[[Operation], str], db_queries: Queries,
) -> None:
    operation = expense_factory("Original label")
    endpoint = url_operation_description(operation)
    previous = (operation.account_id, operation.category_id, operation.amount_minor, operation.posted_on, operation.created_at)

    blocked = ledger_client.post(endpoint, {"description": "Missing CSRF"})

    with db_queries.scope(expect=9):
        saved = ledger_client.post(endpoint, {**get_csrf_fields(ledger_client), "description": "Revised label"})

    operation.refresh_from_db()

    assert blocked.status_code == 403 and saved.status_code == 204
    assert operation.description == "Revised label" and operation.description_key == "revised label"
    unchanged = (operation.account_id, operation.category_id, operation.amount_minor, operation.posted_on, operation.created_at)
    assert unchanged == previous
    assert operation.updated_at > operation.created_at
    assert _descriptions(ledger_client.get(url_categories, {"description": "revised"})) == {"Revised label"}

def test_blank_description_stays_blank_and_the_row_has_no_action_buttons(
    ledger_client: Client, url_categories: str, expense_factory: Callable[..., Operation],
    url_operation_edit: Callable[[Operation], str],
) -> None:
    operation = expense_factory("")
    response = ledger_client.get(url_categories)

    assert _descriptions(response) == {""}
    page = parse_html(response.content.decode())
    table = next(Markup.iter_elements(page, "tbody"))
    row, = Markup.iter_elements(table, "tr")
    assert urlsplit(dict(Markup.get_operation_date_link(row).attributes)["href"]).path == url_operation_edit(operation)
    assert all("btn" not in dict(link.attributes).get("class", "") for link in Markup.iter_elements(row, "a"))
    assert "Account" not in next(Markup.iter_elements(page, "thead"))
