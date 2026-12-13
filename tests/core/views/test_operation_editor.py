from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from json import loads
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test.html import Element, parse_html

from deneg.core.forms.operations import TRANSFER_CHOICE, OperationOrder
from deneg.core.models import Account, Category, Currency, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal
from deneg.core.services.reports import LedgerReports

from .support import Markup, follow_hx_location, get_csrf_fields

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client
    from pytest_djangoapp.fixtures.db import Queries
    from time_machine import TimeMachineFixture

    from deneg.core.models import Book, User

_HTMX = {"HX-Request": "true"}
_DIALOG = {**_HTMX, "HX-Target": "action-dialog-content"}
_EDITOR = {**_HTMX, "HX-Target": "operation-panel"}
_DEFAULTS_COOKIE = "deneg_operation_defaults"
_POSTED_ON = date(2025, 6, 11)
_NOW = datetime(2026, 1, 16, 19, tzinfo=UTC)
_TODAY = "2026-01-17"

def _form_values(panel: Element) -> dict[str, str]:
    values = {}

    for node in Markup.iter_elements(panel, "input"):
        attrs = dict(node.attributes)
        name = attrs.get("name")

        if name and attrs.get("type") != "hidden":
            values[name] = attrs.get("value", "")

    for node in Markup.iter_elements(panel, "select"):
        options = [dict(option.attributes) for option in Markup.iter_elements(node, "option")]
        selected = next((option for option in options if "selected" in option), options[0])
        values[dict(node.attributes)["name"]] = selected.get("value", "")

    return values

def _copy_button(panel: Element) -> Element:
    buttons = Markup.iter_elements(panel, "button")
    return next(button for button in buttons if dict(button.attributes).get("name") == "copy_operation")

@pytest.fixture
def expense_data(bank: Account, expense_category: Category) -> dict[str, str]:
    return {
        "account": f"{bank.pk}",
        "category": f"{expense_category.pk}",
        "posted_on": _POSTED_ON.isoformat(),
        "amount": "25.30",
        "description": "A morning receipt",
    }

@pytest.fixture
def recorded_expense(book: Book, user: User, bank: Account, expense_category: Category) -> Operation:
    return Journal.create_operation(
        book=book, actor=user, account=bank, category=expense_category, kind=Operation.Kind.EXPENSE,
        posted_on=_POSTED_ON, description="A grocery receipt", amount_minor=2530,
    )

def test_account_pickers_show_balances_and_prioritize_links_to_the_current_user(
    ledger_client: Client, url_categories: str, user_create: Callable[..., User], book: Book, user: User,
    rub: Currency, bank: Account,
) -> None:
    partner = user_create()
    yen = Currency.objects.create(code="JPY", minor_digits=0)
    shared = ChartOfAccounts.save_account(book=book, name="Assets", currency=yen, users=[user, partner])
    other = ChartOfAccounts.save_account(book=book, name="Other account", currency=rub, users=[partner])
    unlinked = ChartOfAccounts.save_account(book=book, name="Cash", currency=rub, users=[])
    archived = ChartOfAccounts.save_account(
        book=book, name="Archive", currency=rub, users=[user], status=Account.Status.ARCHIVED,
    )
    Journal.create_operation(
        book=book, actor=user, account=shared, kind=Operation.Kind.OPENING, posted_on=_POSTED_ON,
        amount_minor=1500, description="Opening amount",
    )

    response = ledger_client.get(url_categories, headers={"Accept-Language": "en"})

    assert response.status_code == 200
    page = parse_html(response.content.decode())
    fields = {
        attrs["id"]: [
            (value, Markup.get_text(option)) for option in Markup.iter_elements(field, "option")
            if (value := dict(option.attributes)["value"])
        ]
        for field in Markup.iter_elements(page, "select")
        if (attrs := dict(field.attributes)).get("name") in {"account", "target_account"}
    }
    active = [
        (f"{shared.pk}", "Assets ★ · 1,500\u00a0JPY"), (f"{bank.pk}", "Bank ★ · 0\u00a0RUB"),
        (f"{unlinked.pk}", "Cash · 0\u00a0RUB"), (f"{other.pk}", "Other account · 0\u00a0RUB"),
    ]
    assert fields == {
        "id_account": active,
        "id_target_account": active,
        "filter_account": [
            (f"{archived.pk}", "Archive ★ · RUB"), (f"{shared.pk}", "Assets ★ · JPY"), (f"{bank.pk}", "Bank ★ · RUB"),
            (f"{unlinked.pk}", "Cash · RUB"), (f"{other.pk}", "Other account · RUB"),
        ],
    }

def test_suggests_account_when_current_choice_is_a_default(
    ledger_client: Client, url_operation_suggestions: str, bank: Account, reserve: Account,
    expense_category: Category, recorded_expense: Operation,
) -> None:
    payload = {
        **get_csrf_fields(ledger_client), "description": recorded_expense.description,
        "account": f"{reserve.pk}",
    }

    automatic = ledger_client.post(url_operation_suggestions, {**payload, "manual_account": "no"}, headers=_HTMX)
    manual = ledger_client.post(url_operation_suggestions, {**payload, "manual_account": "yes"}, headers=_HTMX)

    assert f"data-account=\"{bank.pk}\"" in automatic.content.decode()
    assert f"data-account=\"{reserve.pk}\"" in manual.content.decode()
    assert f"data-category=\"{expense_category.pk}\"" in manual.content.decode()

def test_suggests_details_from_an_archived_account_without_autofilling_the_account(
    ledger_client: Client, url_operation_suggestions: str, book: Book, user: User, bank: Account, reserve: Account,
    expense_category: Category,
) -> None:
    description = "Абонемент в бассейн"
    Journal.create_operation(
        book=book, actor=user, account=bank, category=expense_category, kind=Operation.Kind.EXPENSE,
        posted_on=_POSTED_ON, description=description, amount_minor=4600,
    )
    bank.status = Account.Status.ARCHIVED
    bank.save(update_fields=["status"])

    response = ledger_client.post(url_operation_suggestions, {
        **get_csrf_fields(ledger_client), "description": "абонем", "account": reserve.pk, "manual_account": "no",
    })

    assert response.status_code == 200
    button, = Markup.iter_elements(parse_html(response.content.decode()), "button")
    attributes = dict(button.attributes)
    assert "data-account" not in attributes
    assert attributes["data-description"] == description
    assert attributes["data-category"] == f"{expense_category.pk}"
    assert (attributes["data-amount"], attributes["data-currency"]) == ("46", "RUB")

def test_edit_operation_suggests_description_prefixes_from_other_currencies(
    ledger_client: Client, url_operation_edit: Callable[[Operation], str], url_operation_suggestions: str,
    book: Book, user: User, bank: Account, expense_category: Category, recorded_expense: Operation,
) -> None:
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    abroad = ChartOfAccounts.save_account(book=book, name="Euro account", currency=euros, users=[user])
    pool, gym = "Абонемент в бассейн", "Абонемент в зал"

    for account, description, days, amount in ((bank, pool, 0, 1300), (abroad, pool, 1, 2000), (abroad, gym, 2, 2750)):
        Journal.create_operation(
            book=book, actor=user, account=account, category=expense_category, kind=Operation.Kind.EXPENSE,
            posted_on=_POSTED_ON + timedelta(days=days), description=description, amount_minor=amount,
        )

    editor = ledger_client.get(url_operation_edit(recorded_expense), headers=_EDITOR)
    page = parse_html(editor.content.decode())
    description = dict(Markup.get_by_id(page, "input", "id_description").attributes)
    assert description["data-operation-suggestions-url"] == url_operation_suggestions

    response = ledger_client.post(description["data-operation-suggestions-url"], {
        **get_csrf_fields(ledger_client), "description": "абонем", "account": bank.pk, "manual_account": "yes",
    })

    assert response.status_code == 200
    buttons = [dict(button.attributes) for button in Markup.iter_elements(parse_html(response.content.decode()), "button")]
    assert [(button["data-description"], button["data-currency"], button["data-amount"]) for button in buttons] == [
        (pool, "RUB", "13"), (gym, "EUR", "27.50"),
    ]
    assert {button["data-account"] for button in buttons} == {f"{bank.pk}"}
    assert {button["data-category"] for button in buttons} == {f"{expense_category.pk}"}

def test_suggests_each_category_with_its_reusable_descriptions(
    ledger_client: Client, url_operation_suggestions: str, book: Book, user: User, bank: Account, reserve: Account,
    expense_category: Category, income_category: Category, recorded_expense: Operation, db_queries: Queries,
) -> None:
    expense_category.user = user
    expense_category.save(update_fields=["user"])
    coffee = "A grocery receipt and a coffee"
    refund = "A grocery receipt refund"

    for account, category, description in (
        (reserve, expense_category, recorded_expense.description),
        (bank, expense_category, coffee),
        (bank, income_category, refund),
    ):
        Journal.create_operation(
            book=book, actor=user, account=account, category=category, kind=category.kind,
            posted_on=_POSTED_ON, description=description, amount_minor=100,
        )

    with db_queries.scope(expect=9):
        response = ledger_client.post(url_operation_suggestions, {
            **get_csrf_fields(ledger_client), "description": recorded_expense.description,
            "account": f"{bank.pk}", "manual_account": "yes",
        }, headers=_HTMX)

    result = parse_html(response.content.decode())
    buttons = [dict(button.attributes) for button in Markup.iter_elements(result, "button")]
    assert "Categories" in result
    assert "Food ★" in result
    assert [(button["data-category"], button["data-description"], button["data-amount"]) for button in buttons] == [
        (f"{expense_category.pk}", recorded_expense.description, "1"),
        (f"{expense_category.pk}", coffee, "1"),
        (f"{income_category.pk}", refund, "1"),
    ]

@pytest.mark.parametrize("refund_amount", [
    pytest.param(0, id="zero-refund"),
    pytest.param(4000, id="nonzero-refund"),
])
def test_suggests_latest_amount_without_refunds(
    ledger_client: Client, url_operation_suggestions: str, book: Book, user: User, bank: Account,
    expense_category: Category, recorded_expense: Operation, refund_amount: int,
) -> None:

    for days, amount in ((3, 1675), (1, 200)):
        Journal.create_operation(
            book=book, actor=user, account=bank, category=expense_category, kind=Operation.Kind.EXPENSE,
            posted_on=_POSTED_ON + timedelta(days=days), description=recorded_expense.description, amount_minor=amount,
        )

    Operation.objects.create(
        book=book, created_by=user, account=bank, category=expense_category, kind=Operation.Kind.EXPENSE,
        currency=bank.currency, posted_on=_POSTED_ON + timedelta(days=4), description=recorded_expense.description,
        amount_minor=refund_amount, is_reversed=True,
    )

    response = ledger_client.post(url_operation_suggestions, {
        **get_csrf_fields(ledger_client), "description": recorded_expense.description,
    }, headers=_HTMX)

    button, = Markup.iter_elements(parse_html(response.content.decode()), "button")
    assert dict(button.attributes)["data-amount"] == "16.75"

def test_operation_places_description_after_amount_in_tab_order(ledger_client: Client, url_categories: str) -> None:
    response = ledger_client.get(url_categories)

    panel = Markup.get_by_id(parse_html(response.content.decode()), "section", "operation-panel")
    assert [dict(label.attributes)["for"] for label in Markup.iter_elements(panel, "label")] == [
        "id_posted_on", "id_amount", "id_description", "id_category", "id_account", "id_target_account",
    ]
    searchable = {
        dict(select.attributes)["name"] for select in Markup.iter_elements(panel, "select")
        if "data-filter-select" in dict(select.attributes)
    }
    assert searchable == {"category", "account", "target_account"}

def test_operation_forms_offer_only_active_accounts_and_categories_accepting_operations(
    ledger_client: Client, url_category_branch: Callable[..., str], url_operation_edit: Callable[[Operation], str],
    book: Book, bank: Account, reserve: Account, expense_category: Category, recorded_expense: Operation,
    user: User, user_create: Callable[..., User],
) -> None:
    reserve.status = Account.Status.ARCHIVED
    reserve.save(update_fields=["status"])
    expense_category.user = user_create()
    expense_category.save(update_fields=["user"])
    parent = ChartOfAccounts.save_category(
        book=book, name="Expenses group", kind=expense_category.kind, accepts_operations=False,
    )
    child = ChartOfAccounts.save_category(book=book, name="Groceries", kind=parent.kind, parent=parent, user=user)

    workspace = ledger_client.get(url_category_branch(parent))
    editor = ledger_client.get(url_operation_edit(recorded_expense), headers=_EDITOR)

    assert workspace.status_code == editor.status_code == 200

    for response in (workspace, editor):
        panel = Markup.get_by_id(parse_html(response.content.decode()), "section", "operation-panel")
        options = {
            dict(select.attributes)["name"]: {
                dict(option.attributes)["value"]: Markup.get_text(option) for option in Markup.iter_elements(select, "option")
            }
            for select in Markup.iter_elements(panel, "select")
        }
        assert set(options["account"]) == set(options["target_account"]) == {"", f"{bank.pk}"}
        assert set(options["category"]) == {"", TRANSFER_CHOICE, f"{expense_category.pk}", f"{child.pk}"}
        assert options["category"][f"{child.pk}"] == "Expenses group / Groceries ★"
        assert options["category"][f"{expense_category.pk}"] == "Food"

@pytest.mark.parametrize("blocked_field", ["account", "target_account", "category"])
def test_new_operation_rejects_unavailable_choices(
    ledger_client: Client, url_categories: str, book: Book, reserve: Account, expense_category: Category,
    income_category: Category, expense_data: dict[str, str], blocked_field: str,
) -> None:
    reserve.status = Account.Status.ARCHIVED
    reserve.save(update_fields=["status"])
    expense_category.accepts_operations = False
    expense_category.save(update_fields=["accepts_operations"])
    overrides = {
        "account": {"account": reserve.pk, "category": income_category.pk},
        "target_account": {"target_account": reserve.pk, "category": TRANSFER_CHOICE},
        "category": {},
    }

    response = ledger_client.post(url_categories, {
        **expense_data, **get_csrf_fields(ledger_client), **overrides[blocked_field],
    }, headers=_HTMX)

    assert response.status_code == 200
    assert b"Select a valid choice." in response.content
    assert not book.operations.exists()

@pytest.mark.parametrize("blocked_field", ["account", "target_account", "category"])
def test_historical_operations_with_unavailable_choices_are_read_only(
    ledger_client: Client, url_categories: str, url_operation_edit: Callable[[Operation], str],
    url_operation_description: Callable[[Operation], str], book: Book, user: User, bank: Account, reserve: Account,
    expense_category: Category, income_category: Category, blocked_field: str,
) -> None:
    transfer = blocked_field == "target_account"
    operation = Journal.create_operation(
        book=book, actor=user, account=bank, kind=Operation.Kind.TRANSFER if transfer else expense_category.kind,
        target_account=reserve if transfer else None, category=None if transfer else expense_category,
        amount_minor=1000, posted_on=_POSTED_ON, description="Historical operation",
    )
    original = (operation.account_id, operation.target_account_id, operation.category_id)
    blocked = getattr(operation, blocked_field)

    if isinstance(blocked, Account):
        blocked.status = Account.Status.ARCHIVED
        blocked.save(update_fields=["status"])

    else:
        blocked.accepts_operations = False
        blocked.save(update_fields=["accepts_operations"])

    listing = ledger_client.get(url_categories)
    edit_url = url_operation_edit(operation)
    editor = ledger_client.get(edit_url, headers=_EDITOR)
    submitted = ledger_client.post(edit_url, {
        **get_csrf_fields(ledger_client), "account": reserve.pk if blocked_field == "account" else bank.pk,
        "category": income_category.pk, "amount": "30", "posted_on": _POSTED_ON.isoformat(), "description": "Unwanted edit",
    }, headers=_EDITOR)
    inline = ledger_client.post(url_operation_description(operation), {
        **get_csrf_fields(ledger_client), "description": "Unwanted inline edit",
    })

    row = Markup.get_by_id(parse_html(listing.content.decode()), "tr", f"operation-{operation.pk}")
    assert "Historical operation" in row and not list(Markup.iter_elements(row, "button"))
    assert dict(Markup.get_operation_date_link(row).attributes)["aria-label"].startswith("View operation: ")

    for response in (editor, submitted):
        assert response.status_code == 200
        assert b"Editing is unavailable" in response.content and b"Historical operation" in response.content
        assert b"type=\"submit\"" not in response.content and b"<select" not in response.content

    assert inline.status_code == 409
    operation.refresh_from_db()
    assert (operation.account_id, operation.target_account_id, operation.category_id) == original
    assert (operation.description, operation.amount_minor) == ("Historical operation", 1000)

@pytest.mark.parametrize(
    "headers,post_status,oob,expression,amount_minor,formatted,post_queries",
    [
        pytest.param({}, 302, None, "610 + 3 × 2,50", 61750, "617.50", 13, id="ordinary"),
        pytest.param(_HTMX, 200, "true", "1000 − 1999,65 ÷ 2", 18, "0.18", 19, id="htmx"),
    ],
)
def test_saves_calculated_amount_and_keeps_operation_form_ready(
    ledger_client: Client, url_categories: str, book: Book, user: User, bank: Account, reserve: Account,
    income_category: Category, time_machine: TimeMachineFixture, db_queries: Queries, headers: dict[str, str],
    post_status: int, oob: str | None, expression: str, amount_minor: int, formatted: str, post_queries: int,
) -> None:
    time_machine.move_to(_NOW, tick=False)
    original = ledger_client.get(url_categories)
    original_panel = Markup.get_by_id(parse_html(original.content.decode()), "section", "operation-panel")
    initial = _form_values(original_panel)
    assert "mode" not in initial
    assert initial["account"] == f"{bank.pk}"
    assert "kind" not in initial
    payload = {
        **get_csrf_fields(ledger_client),
        "kind": Operation.Kind.EXPENSE,
        "account": f"{reserve.pk}",
        "category": f"{income_category.pk}",
        "amount": expression,
        "description": "A contract payment",
        "posted_on": _POSTED_ON.isoformat(),
    }

    with db_queries.scope(expect=post_queries):
        response = ledger_client.post(url_categories, payload, headers=headers)

    assert response.status_code == post_status

    if post_status == 302:

        with db_queries.scope(expect=12):
            response = ledger_client.get(response.headers["Location"])

    assert response.status_code == 200
    operation = book.operations.get()
    assert operation.kind == Operation.Kind.INCOME
    assert (operation.amount_minor, operation.posted_on, operation.created_by_id) == (amount_minor, _POSTED_ON, user.pk)
    assert (operation.account, operation.category, operation.target_account) == (reserve, income_category, None)
    page = parse_html(response.content.decode())
    panel = Markup.get_by_id(page, "section", "operation-panel")
    assert dict(panel.attributes)["data-operation-mode"] == "add"
    expected = {
        "account": f"{reserve.pk}", "posted_on": _POSTED_ON.isoformat(),
        "amount": "", "description": "", "category": f"{income_category.pk}", "target_account": "",
    }
    assert _form_values(panel) == expected

    recent = Markup.get_by_id(page, "div", "category-results")
    assert dict(recent.attributes).get("hx-swap-oob") == oob
    assert "A contract payment" in recent
    assert formatted in recent

    toasts = Markup.get_by_id(page, "div", "status-toasts")
    toast, = Markup.iter_elements(toasts, "p")
    assert dict(toasts.attributes).get("hx-swap-oob") == ("beforeend" if oob else None)
    assert Markup.get_text(toast).strip() == "Operation added."
    assert "Operation added." not in panel

    reopened = parse_html(ledger_client.get(url_categories).content.decode())
    assert _form_values(Markup.get_by_id(reopened, "section", "operation-panel")) == {
        **expected, "posted_on": _TODAY, "category": "",
    }
    assert not list(Markup.iter_elements(Markup.get_by_id(reopened, "div", "status-toasts"), "p"))

@pytest.mark.parametrize("headers", ({}, _HTMX), ids=("ordinary", "htmx"))
def test_save_keeps_the_chosen_category_when_the_operation_is_outside_the_current_branch(
    ledger_client: Client, url_categories: str, url_category_branch: Callable[..., str], income_category: Category,
    book: Book, expense_data: dict[str, str], headers: dict[str, str],
) -> None:
    filtered_url = url_category_branch(income_category, description="demo", account=expense_data["account"])

    response = ledger_client.post(filtered_url, {**expense_data, **get_csrf_fields(ledger_client)}, headers=headers, follow=True)

    assert response.status_code == 200
    operation = book.operations.get()
    assert operation.description == expense_data["description"]
    page = parse_html(response.content.decode())
    panel = Markup.get_by_id(page, "section", "operation-panel")
    values = _form_values(panel)
    assert all(values[field] == expense_data[field] for field in ("category", "posted_on", "account"))
    assert dict(next(Markup.iter_elements(panel, "form")).attributes)["action"] == filtered_url
    recent = Markup.get_by_id(page, "div", "category-results")
    toasts = Markup.get_by_id(page, "div", "status-toasts")
    toast, = Markup.iter_elements(toasts, "p")
    assert operation.description not in recent
    assert Markup.get_text(toast).strip() == "Operation added, but it does not match the current filters."
    assert "bg-info" in dict(toast.attributes)["class"].split()

    unfiltered = parse_html(ledger_client.get(url_categories).content.decode())
    assert operation.description in Markup.get_by_id(unfiltered, "div", "category-results")

def test_operation_defaults_stay_in_one_browser_and_require_the_same_user_and_signature(
    ledger_client: Client, url_categories: str, user: User, user_create: Callable[..., User],
    bank: Account, reserve: Account, income_category: Category, request_client: Callable[..., Client],
) -> None:
    payload = {
        **get_csrf_fields(ledger_client), "account": reserve.pk, "category": income_category.pk,
        "posted_on": _POSTED_ON.isoformat(), "amount": "5.12", "description": "Browser-only preference example",
    }

    saved = ledger_client.post(url_categories, payload, headers=_HTMX)

    assert saved.status_code == 200
    cookie = saved.cookies[_DEFAULTS_COOKIE]
    assert cookie["httponly"] and cookie["samesite"] == "Lax"
    assert "Browser-only preference example" not in cookie.value
    assert _POSTED_ON.isoformat() not in cookie.value and "5.12" not in cookie.value
    later = parse_html(ledger_client.get(url_categories).content.decode())
    assert _form_values(Markup.get_by_id(later, "section", "operation-panel"))["account"] == f"{reserve.pk}"

    fresh = request_client(user=user).get(url_categories)
    ledger_client.force_login(user_create())
    different_user = ledger_client.get(url_categories)
    ledger_client.force_login(user)
    ledger_client.cookies[_DEFAULTS_COOKIE] = f"{cookie.value}tampered"
    altered_cookie = ledger_client.get(url_categories)

    for response in (fresh, different_user, altered_cookie):
        assert response.status_code == 200
        page = parse_html(response.content.decode())
        values = _form_values(Markup.get_by_id(page, "section", "operation-panel"))
        assert values["category"] == "" and values["account"] == f"{bank.pk}"

@pytest.mark.parametrize(
    "changes,message",
    [
        pytest.param({"category": ""}, "Choose a category for an income or expense.", id="missing-category"),
        pytest.param({"category": TRANSFER_CHOICE}, "Choose a destination account.", id="transfer-destination"),
        pytest.param({"category": TRANSFER_CHOICE, "account": ""}, "Choose an account.", id="transfer-source"),
        pytest.param({"amount": "12,50 + (4 / 2)"}, "Enter a number or use", id="unsupported-expression"),
        pytest.param({"amount": "12,50 + 4 / 0"}, "Enter a number or use", id="zero-divisor"),
        pytest.param({"amount": "0"}, "The amount must be positive for a new operation.", id="new-zero"),
    ],
)
def test_invalid_operation_keeps_the_input_without_writing(
    ledger_client: Client, url_categories: str, book: Book, expense_data: dict[str, str], changes: dict[str, str], message: str,
) -> None:
    payload = {**expense_data, **changes}
    cookies = set(ledger_client.cookies)

    response = ledger_client.post(url_categories, {**payload, **get_csrf_fields(ledger_client)}, headers=_HTMX)

    assert response.status_code == 200
    panel = Markup.get_by_id(parse_html(response.content.decode()), "section", "operation-panel")
    assert "data-operation-invalid" in dict(panel.attributes)
    assert message in Markup.get_text(panel)
    assert _form_values(panel) == {**payload, "target_account": ""}
    assert not book.operations.exists()
    assert set(ledger_client.cookies) == cookies

def test_quick_operation_does_not_accept_opening_balances(
    ledger_client: Client, url_categories: str, book: Book, expense_data: dict[str, str],
) -> None:

    response = ledger_client.post(url_categories, {
        **expense_data, **get_csrf_fields(ledger_client), "category": "opening",
    })

    assert response.status_code == 200
    panel = Markup.get_by_id(parse_html(response.content.decode()), "section", "operation-panel")
    assert "Select a valid choice." in panel
    assert not book.operations.exists()

def test_edits_another_users_expense_without_changing_its_author_or_operation_defaults(
    ledger_client: Client, url_operation_edit: Callable[[Operation], str], book: Book, user: User, bank: Account,
    reserve: Account, rub: Currency, expense_category: Category, user_create: Callable[..., User],
    time_machine: TimeMachineFixture, url_categories: str,
) -> None:
    time_machine.move_to(_NOW - timedelta(days=1), tick=False)
    author = user_create()
    other_bank = ChartOfAccounts.save_account(book=book, name="Other bank", currency=rub, users=[author])
    replacement = ChartOfAccounts.save_category(book=book, name="Travel", kind=expense_category.kind)
    operation = Journal.create_operation(
        book=book, actor=author, account=other_bank, category=expense_category, kind=Operation.Kind.EXPENSE,
        posted_on=_POSTED_ON, description="Original receipt", amount_minor=2530,
    )
    created_at = operation.created_at
    transfer = ledger_client.post(url_categories, {
        **get_csrf_fields(ledger_client), "category": TRANSFER_CHOICE, "account": reserve.pk,
        "target_account": bank.pk, "posted_on": _POSTED_ON.isoformat(), "description": "Earlier transfer", "amount": "9",
    }, headers=_HTMX)
    assert transfer.status_code == 200 and b"Operation added." in transfer.content
    previous_cookie = transfer.cookies[_DEFAULTS_COOKIE].value
    endpoint = url_operation_edit(operation)
    time_machine.move_to(_NOW, tick=False)

    chosen = ledger_client.get(endpoint, headers=_EDITOR)

    assert chosen.status_code == 200
    editor = Markup.get_by_id(parse_html(chosen.content.decode()), "section", "operation-panel")
    assert dict(editor.attributes)["data-operation-mode"] == "edit"
    assert dict(editor.attributes)["data-edit-operation"] == f"{operation.pk}"
    before = _form_values(editor)
    assert before == {
        "account": f"{other_bank.pk}", "category": f"{expense_category.pk}",
        "posted_on": _POSTED_ON.isoformat(), "amount": "25.30", "description": "Original receipt", "target_account": "",
    }
    edited = {
        **before, "category": f"{replacement.pk}", "description": "Corrected receipt",
        "amount": "27.75", "posted_on": "2025-06-10",
    }

    response = ledger_client.post(
        endpoint, {**edited, **get_csrf_fields(ledger_client)}, headers={**_EDITOR, "HX-Current-URL": f"http://testserver{endpoint}"},
    )

    assert response.status_code == 200
    assert response.headers["HX-Redirect"] == url_categories
    operation.refresh_from_db()
    assert operation.created_by_id == author.pk
    assert operation.created_at == created_at
    assert operation.updated_at == _NOW
    assert (operation.description, operation.amount_minor, operation.posted_on) == (
        "Corrected receipt", 2775, date(2025, 6, 10),
    )
    assert (operation.account, operation.category, operation.target_account) == (other_bank, replacement, None)
    assert _DEFAULTS_COOKIE not in response.cookies
    assert ledger_client.cookies[_DEFAULTS_COOKIE].value == previous_cookie
    page = parse_html(ledger_client.get(url_categories).content.decode())
    panel = Markup.get_by_id(page, "section", "operation-panel")
    assert dict(panel.attributes)["data-operation-mode"] == "add"
    assert _form_values(panel) == {
        "category": TRANSFER_CHOICE, "account": f"{reserve.pk}", "target_account": f"{bank.pk}",
        "posted_on": _TODAY, "description": "", "amount": "",
    }
    localized = ledger_client.get(url_categories, headers={"Accept-Language": "ru"})
    table = next(Markup.iter_elements(parse_html(localized.content.decode()), "tbody"))
    corrected = next(record for record in Markup.iter_elements(table, "tr") if "Corrected receipt" in record)
    date_cell = next(Markup.iter_elements(corrected, "td"))
    assert "10.06.2025" in date_cell
    assert dict(date_cell.attributes)["title"].splitlines() == [
        "Создано: 16.01.2026 02:00", "Изменено: 17.01.2026 02:00", f"Пользователь: {author.username}",
    ]

@pytest.mark.parametrize("mode", ("journal", "standalone", "no-js"))
def test_save_as_new_creates_an_operation_from_the_submitted_fields(
    ledger_client: Client, url_categories: str, url_operation_edit: Callable[[Operation], str],
    recorded_expense: Operation, reserve: Account, user: User, book: Book, expense_data: dict[str, str], mode: str,
) -> None:
    endpoint = url_operation_edit(recorded_expense)
    journal_url = f"{url_categories}?description=receipt"
    headers = {} if mode == "no-js" else {
        **_EDITOR, "HX-Current-URL": f"http://testserver{journal_url if mode == 'journal' else endpoint}",
    }
    editor = ledger_client.get(endpoint, {"return_to": journal_url}, headers=headers if mode == "journal" else {})
    panel = Markup.get_by_id(parse_html(editor.content.decode()), "section", "operation-panel")
    copy = _copy_button(panel)
    button = dict(copy.attributes)
    assert not Markup.get_text(copy).strip()
    assert list(Markup.iter_elements(copy, "svg"))
    assert button["aria-label"] == button["title"] == "Save as new"
    assert Markup.get_text(next(Markup.iter_elements(panel, "button"))).strip() == "Save"
    assert button["formaction"] == journal_url
    assert button["data-original-date"] == recorded_expense.posted_on.isoformat()
    assert button["data-confirm-same-date"] == "Save as a new operation with the same date?"

    if mode == "journal":
        localized = ledger_client.get(endpoint, {"return_to": journal_url}, headers={**headers, "Accept-Language": "ru"})
        localized_panel = Markup.get_by_id(parse_html(localized.content.decode()), "section", "operation-panel")
        localized_button = dict(_copy_button(localized_panel).attributes)
        assert localized_button["aria-label"] == localized_button["title"] == "Сохранить как новую"

    original_timestamp = recorded_expense.updated_at
    new_date = _POSTED_ON - timedelta(days=2)

    response = ledger_client.post(button["formaction"], {
        **expense_data, **get_csrf_fields(ledger_client), button["name"]: button["value"],
        "account": reserve.pk, "description": "Copied receipt", "amount": "44.25", "posted_on": new_date.isoformat(),
    }, headers=headers)

    if mode == "journal":
        assert response.status_code == 200 and response.headers["HX-Replace-Url"] == journal_url
        refreshed = response

    else:
        header = "HX-Redirect" if mode == "standalone" else "Location"
        assert response.headers[header] == (
            f"{journal_url}&posted_on={new_date.isoformat()}&operation_category={expense_data['category']}"
        )
        refreshed = ledger_client.get(response.headers[header])

    recorded_expense.refresh_from_db()
    assert (recorded_expense.description, recorded_expense.amount_minor, recorded_expense.posted_on) == (
        "A grocery receipt", 2530, _POSTED_ON,
    )
    assert recorded_expense.updated_at == original_timestamp
    created = book.operations.exclude(pk=recorded_expense.pk).get()
    assert (created.kind, created.account, created.category, created.created_by) == (
        Operation.Kind.EXPENSE, reserve, recorded_expense.category, user,
    )
    assert (created.description, created.amount_minor, created.posted_on) == ("Copied receipt", 4425, new_date)
    page = parse_html(refreshed.content.decode())
    next_panel = Markup.get_by_id(page, "section", "operation-panel")
    assert _form_values(next_panel)["category"] == expense_data["category"]
    assert "Copied receipt" in Markup.get_by_id(page, "div", "category-results")
    assert "Operation added." in Markup.get_by_id(page, "div", "status-toasts")

def test_invalid_copy_keeps_the_original_editor(
    ledger_client: Client, url_categories: str, url_operation_edit: Callable[[Operation], str],
    recorded_expense: Operation, book: Book, expense_data: dict[str, str],
) -> None:
    journal_url = f"{url_categories}?description=receipt"

    response = ledger_client.post(journal_url, {
        **expense_data, **get_csrf_fields(ledger_client), "copy_operation": recorded_expense.pk, "amount": "0",
    }, headers=_EDITOR)

    assert response.status_code == 200
    editor = Markup.get_by_id(parse_html(response.content.decode()), "section", "operation-panel")
    assert dict(editor.attributes)["data-edit-operation"] == f"{recorded_expense.pk}"
    assert "The amount must be positive for a new operation." in editor
    assert _form_values(editor)["amount"] == "0"
    form, = Markup.iter_elements(editor, "form")
    assert dict(form.attributes)["action"] == url_operation_edit(recorded_expense)
    assert dict(_copy_button(editor).attributes)["formaction"] == journal_url
    assert book.operations.get().amount_minor == recorded_expense.amount_minor

@pytest.mark.parametrize("reversed_entry", (False, True), ids=("opening", "reversal"))
def test_opening_balances_and_reversals_cannot_be_saved_as_new(
    ledger_client: Client, url_categories: str, url_operation_edit: Callable[[Operation], str],
    book: Book, user: User, bank: Account, expense_category: Category, expense_data: dict[str, str], reversed_entry: bool,
) -> None:
    operation = Operation.objects.create(
        book=book,
        kind=Operation.Kind.EXPENSE if reversed_entry else Operation.Kind.OPENING,
        account=bank, category=expense_category if reversed_entry else None, currency=bank.currency,
        posted_on=_POSTED_ON, amount_minor=1000, created_by=user, is_reversed=reversed_entry,
    )

    editor = ledger_client.get(url_operation_edit(operation), headers=_EDITOR)
    response = ledger_client.post(url_categories, {
        **expense_data, **get_csrf_fields(ledger_client), "copy_operation": operation.pk,
    }, headers=_EDITOR)

    assert editor.status_code == 200 and b"Save as new" not in editor.content
    assert response.status_code == 404
    assert book.operations.count() == 1

def test_zero_refund_without_category_is_read_only(
    ledger_client: Client, url_operation_edit: Callable[[Operation], str], book: Book, user: User, rub: Currency,
    bank: Account, expense_data: dict[str, str],
) -> None:
    refund = Operation.objects.create(
        book=book, kind=Operation.Kind.EXPENSE, currency=rub, posted_on=_POSTED_ON, description="Fully refunded",
        amount_minor=0, created_by=user, account=bank, is_reversed=True,
    )
    endpoint = url_operation_edit(refund)

    editor = ledger_client.get(endpoint, headers=_EDITOR)
    submitted = ledger_client.post(endpoint, {**expense_data, **get_csrf_fields(ledger_client)}, headers=_EDITOR)

    assert editor.status_code == submitted.status_code == 200
    assert b"Editing is unavailable" in editor.content
    assert b"type=\"submit\"" not in editor.content
    refund.refresh_from_db()
    assert (refund.category, refund.amount_minor, refund.description) == (None, 0, "Fully refunded")

def test_correcting_an_expense_to_zero_keeps_its_kind_and_sides(
    ledger_client: Client, url_operation_edit: Callable[[Operation], str], recorded_expense: Operation,
    bank: Account, expense_category: Category, expense_data: dict[str, str],
) -> None:

    response = ledger_client.post(url_operation_edit(recorded_expense), {
        **expense_data, **get_csrf_fields(ledger_client), "amount": "0",
    }, headers=_EDITOR)

    assert response.status_code == 200 and response.headers["HX-Redirect"]
    recorded_expense.refresh_from_db()
    assert (recorded_expense.kind, recorded_expense.amount_minor) == (Operation.Kind.EXPENSE, 0)
    assert (recorded_expense.account, recorded_expense.category, recorded_expense.target_account) == (
        bank, expense_category, None,
    )

def test_delete_requires_confirmation_and_reverses_the_balance_change(
    ledger_client: Client, recorded_expense: Operation, url_operation_delete: Callable[[Operation], str],
    url_operation_edit: Callable[[Operation], str], url_categories: str, db_queries: Queries,
) -> None:
    endpoint = url_operation_delete(recorded_expense)
    journal_url = f"{url_categories}?account={recorded_expense.account_id}&sort={OperationOrder.POSTED}"
    headers = {**_DIALOG, "HX-Current-URL": f"http://testserver{journal_url}"}
    payload = {**get_csrf_fields(ledger_client), "return_to": journal_url}
    editor = ledger_client.get(url_operation_edit(recorded_expense), {"return_to": journal_url}, headers=_EDITOR)
    trigger_link = next(
        link for link in Markup.iter_elements(parse_html(editor.content.decode()), "a")
        if dict(link.attributes).get("aria-label") == "Delete operation"
    )
    trigger = dict(trigger_link.attributes)

    with db_queries.scope(expect=5):
        confirmation = ledger_client.get(trigger["hx-get"], headers=headers)

    unconfirmed = ledger_client.post(endpoint, payload, headers=headers)

    assert urlsplit(trigger["href"]).path == endpoint
    assert trigger["hx-target"] == "#action-dialog-content" and trigger["hx-swap"] == "innerHTML"
    assert "title" not in trigger and not Markup.get_text(trigger_link).strip()
    assert list(Markup.iter_elements(trigger_link, "svg"))
    assert confirmation.status_code == unconfirmed.status_code == 200
    assert "HX-Location" not in unconfirmed.headers and "HX-Trigger" not in unconfirmed.headers
    panel = Markup.get_by_id(parse_html(confirmation.content.decode()), "section", "dialog-operation-panel")
    assert dict(panel.attributes)["data-operation-mode"] == "delete"
    assert recorded_expense.description in panel
    assert "June 11, 2025" in panel
    amount, = Markup.iter_elements(panel, "strong")
    assert "-25.30\u00a0RUB" in amount
    assert Operation.objects.filter(pk=recorded_expense.pk).exists()

    with db_queries.scope(expect=10):
        confirmed = ledger_client.post(endpoint, {**payload, "confirm": "yes"}, headers=headers)

    assert confirmed.status_code == 200
    assert "HX-Redirect" not in confirmed.headers
    assert loads(confirmed.headers["HX-Trigger"]) == {"deneg:close-action-dialog": {}}
    assert not Operation.objects.filter(pk=recorded_expense.pk).exists()

    with db_queries.scope(expect=10):
        refreshed = follow_hx_location(ledger_client, confirmed)

    assert refreshed.headers["HX-Replace-Url"] == journal_url
    page = parse_html(refreshed.content.decode())
    recent = Markup.get_by_id(page, "div", "category-results")
    assert recorded_expense.description not in recent
    assert "Operation deleted." in Markup.get_by_id(page, "div", "status-toasts")
    balances = LedgerReports.get_accounts_with_balances(book=recorded_expense.book)
    assert balances.get(pk=recorded_expense.account_id).balance == 0

def test_delete_last_row_on_page_refreshes_the_previous_page(
    ledger_client: Client, recorded_expense: Operation, url_operation_delete: Callable[[Operation], str],
    url_category_branch: Callable[..., str],
) -> None:
    remaining = Journal.create_operation(
        book=recorded_expense.book, actor=recorded_expense.created_by, kind=Operation.Kind.EXPENSE,
        posted_on=recorded_expense.posted_on + timedelta(days=1), description="Later receipt", amount_minor=1500,
        account=recorded_expense.account, category=recorded_expense.category,
    )
    filters = {"description": "receipt", "sort": OperationOrder.POSTED, "page_size": 1}
    second_page = url_category_branch(recorded_expense.category, **filters, page=2)

    response = ledger_client.post(url_operation_delete(recorded_expense), {
        **get_csrf_fields(ledger_client), "confirm": "yes", "return_to": second_page,
    }, headers={**_DIALOG, "HX-Current-URL": f"http://testserver{second_page}"})
    refreshed = follow_hx_location(ledger_client, response)

    assert refreshed.status_code == 200
    assert refreshed.headers["HX-Replace-Url"] == url_category_branch(recorded_expense.category, **filters)
    content = parse_html(refreshed.content.decode())
    recent = Markup.get_by_id(content, "div", "category-results")
    rows = next(Markup.iter_elements(recent, "tbody"))
    row, = Markup.iter_elements(rows, "tr")
    assert Markup.get_operation_description(row) == remaining.description

@pytest.mark.parametrize("headers,status,location_header", [
    pytest.param({}, 302, "Location", id="ordinary"),
    pytest.param(_DIALOG, 200, "HX-Redirect", id="standalone"),
])
def test_delete_redirects_when_the_journal_is_not_open(
    ledger_client: Client, recorded_expense: Operation, url_operation_delete: Callable[[Operation], str],
    url_categories: str, headers: dict[str, str], status: int, location_header: str,
) -> None:
    endpoint = url_operation_delete(recorded_expense)

    response = ledger_client.post(endpoint, {**get_csrf_fields(ledger_client), "confirm": "yes"}, headers={
        **headers, "HX-Current-URL": f"http://testserver{endpoint}",
    })

    assert response.status_code == status and response.headers[location_header] == url_categories
    assert "HX-Location" not in response.headers and "HX-Trigger" not in response.headers
    assert not Operation.objects.filter(pk=recorded_expense.pk).exists()

@pytest.mark.parametrize("action", ["create", "edit", "delete"])
def test_writes_require_signin_and_csrf(
    request_client: Callable[..., Client], user: User, book: Book, url_signin: str, url_categories: str, action: str,
    url_operation_edit: Callable[[Operation], str], url_operation_delete: Callable[[Operation], str],
    recorded_expense: Operation, expense_data: dict[str, str],
) -> None:
    endpoint = {
        "create": url_categories, "edit": url_operation_edit(recorded_expense), "delete": url_operation_delete(recorded_expense),
    }[action]
    guest_client = request_client(enforce_csrf_checks=True)
    guest_client.get(url_signin)
    payload = {**expense_data, "confirm": "yes", "description": "Rejected change"}

    guest = guest_client.post(endpoint, {**payload, **get_csrf_fields(guest_client)}, headers=_HTMX)
    signed_in_client = request_client(user=user, enforce_csrf_checks=True)
    signed_in_client.get(url_categories)
    missing_token = signed_in_client.post(endpoint, payload, headers=_HTMX)

    assert guest.status_code == 302
    redirect_url = urlsplit(guest.headers["Location"])
    assert redirect_url.path == url_signin
    assert parse_qs(redirect_url.query) == {"next": [endpoint]}
    assert missing_token.status_code == 403
    assert list(book.operations.values_list("description", "account_id", "category_id")) == [
        (recorded_expense.description, recorded_expense.account_id, recorded_expense.category_id),
    ]

def test_branch_shows_20_by_operation_time_and_keeps_the_filter_when_adding_a_backdated_operation(
    ledger_client: Client, book: Book, user: User, bank: Account, expense_category: Category,
    expense_data: dict[str, str], time_machine: TimeMachineFixture, url_category_branch: Callable[..., str],
) -> None:
    time_machine.move_to(_NOW, tick=False)
    descriptions = [f"Existing receipt {number:02}" for number in range(20)]

    for description in descriptions:
        Journal.create_operation(
            book=book, actor=user, account=bank, category=expense_category, kind=Operation.Kind.EXPENSE,
            posted_on=date.fromisoformat(_TODAY), description=description, amount_minor=100,
        )

    time_machine.move_to(_NOW + timedelta(minutes=1), tick=False)

    filters = {"description": "receipt"}
    branch = url_category_branch(expense_category, **filters, page=2)
    response = ledger_client.post(branch, {**expense_data, **get_csrf_fields(ledger_client)}, headers=_HTMX)

    assert response.status_code == 200
    assert response.headers["HX-Replace-Url"] == url_category_branch(expense_category, **filters)
    page = parse_html(response.content.decode())
    panel = Markup.get_by_id(page, "section", "operation-panel")
    assert _form_values(panel)["category"] == f"{expense_category.pk}"
    recent = Markup.get_by_id(page, "div", "category-results")
    tbody = next(Markup.iter_elements(recent, "tbody"))
    assert [Markup.get_operation_description(row) for row in Markup.iter_elements(tbody, "tr")] == [
        expense_data["description"], *reversed(descriptions[1:]),
    ]

@pytest.mark.parametrize("headers", ({}, _HTMX), ids=("ordinary", "htmx"))
def test_save_opens_the_page_of_a_backdated_operation_when_sorted_by_date(
    ledger_client: Client, url_categories: str, recorded_expense: Operation, expense_data: dict[str, str],
    headers: dict[str, str],
) -> None:
    url = f"{url_categories}?sort={OperationOrder.POSTED}&page_size=1"
    earlier = (recorded_expense.posted_on - timedelta(days=1)).isoformat()

    response = ledger_client.post(url, {
        **expense_data, **get_csrf_fields(ledger_client), "posted_on": earlier,
    }, headers=headers, follow=not headers)

    assert response.status_code == 200

    if headers:
        assert response.headers["HX-Replace-Url"] == f"{url}&page=2"

    else:
        assert response.redirect_chain == [(f"{url}&page=2&posted_on={earlier}&operation_category={expense_data['category']}", 302)]

    page = parse_html(response.content.decode())
    tbody = next(Markup.iter_elements(page, "tbody"))
    row, = Markup.iter_elements(tbody, "tr")
    assert Markup.get_operation_description(row) == expense_data["description"]
    assert "Operation added." in Markup.get_by_id(page, "div", "status-toasts")
