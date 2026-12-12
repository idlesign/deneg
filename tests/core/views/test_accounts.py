from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import pytest
from django.test.html import Element, parse_html
from django.urls import reverse

from deneg import VERSION
from deneg.core.models import Account, Currency, Operation
from deneg.core.services.ledger import ChartOfAccounts, Journal

from .support import Markup, get_csrf_fields

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpResponse
    from django.test import Client
    from pytest_djangoapp.fixtures.settings import SettingsProxy

    from deneg.core.models import Book, Category, User

def _selected_value(root: Element, field: str) -> str:
    select = next(node for node in Markup.iter_elements(root, "select") if dict(node.attributes).get("name") == field)
    attributes = (dict(option.attributes) for option in Markup.iter_elements(select, "option"))
    return next(attrs["value"] for attrs in attributes if "selected" in attrs)

def _checked_users(root: Element) -> set[str]:
    return {
        attrs["value"]
        for node in Markup.iter_elements(root, "input")
        if (attrs := dict(node.attributes)).get("name") == "users" and attrs.get("type") == "checkbox" and "checked" in attrs
    }

def _read_balance_rows(container: Element) -> set[tuple[str, str]]:
    labels = (Markup.get_text(label) for label in Markup.iter_elements(container, "th"))
    balances = (Markup.get_text(balance) for balance in Markup.iter_elements(container, "td"))
    return set(zip(labels, balances, strict=True))

def _account_balances(response: HttpResponse) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    page = parse_html(response.content.decode())
    totals, = Markup.iter_elements(page, "tfoot")
    breakdown = Markup.get_by_id(page, "section", "user-balances")
    return _read_balance_rows(totals), _read_balance_rows(breakdown)

def _opening_balance(*, book: Book, actor: User, account: Account, amount_minor: int) -> None:
    Journal.create_operation(
        book=book, actor=actor, account=account, kind=Operation.Kind.OPENING,
        posted_on=date(2025, 6, 11), description="Opening amount", amount_minor=amount_minor,
    )

@pytest.fixture
def url_accounts() -> str:
    return reverse("deneg:accounts")

@pytest.fixture
def url_account_create() -> str:
    return reverse("deneg:account_create")

@pytest.fixture
def url_account_edit() -> Callable[[Account], str]:
    return lambda account: reverse("deneg:account_edit", args=[account.pk])

@pytest.fixture
def url_account_opening() -> Callable[[Account], str]:
    return lambda account: reverse("deneg:account_opening", args=[account.pk])

@pytest.fixture
def partner(user_create: Callable[..., User]) -> User:
    return user_create(attributes={"username": "another_user", "first_name": "Taylor", "last_name": "Reed"})

def test_accounts_show_status_and_keep_archived_balances(
    ledger_client: Client, url_accounts: str, url_account_edit: Callable[[Account], str],
    url_account_opening: Callable[[Account], str], book: Book, user: User, partner: User, bank: Account,
) -> None:
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    other = ChartOfAccounts.save_account(book=book, name="второй", currency=euros, users=[partner])
    ChartOfAccounts.save_account(book=book, name="Новый", currency=bank.currency, users=[user])
    _opening_balance(book=book, actor=user, account=bank, amount_minor=12_345)
    _opening_balance(book=book, actor=partner, account=other, amount_minor=678)

    edit_url = url_account_edit(other)
    archived = ledger_client.post(edit_url, {
        **get_csrf_fields(ledger_client), "name": other.name, "currency": euros.code, "users": [partner.pk],
        "status": Account.Status.ARCHIVED,
    }, follow=True)
    response = ledger_client.get(url_accounts)

    assert archived.redirect_chain == [(edit_url, 302)]
    assert _selected_value(parse_html(archived.content.decode()), "status") == Account.Status.ARCHIVED
    assert b"Enter an opening balance" not in archived.content
    assert ledger_client.get(url_account_opening(other)).status_code == 404
    assert response.status_code == 200
    page = parse_html(response.content.decode())
    accounts, _ = Markup.iter_elements(page, "table")
    headings, = Markup.iter_elements(accounts, "thead")
    assert [Markup.get_text(cell) for cell in Markup.iter_elements(headings, "th")] == ["Account", "Status", "Balance"]
    tbody, = Markup.iter_elements(accounts, "tbody")
    rows = Markup.iter_elements(tbody, "tr")
    assert [tuple(Markup.get_text(cell) for cell in Markup.iter_elements(row, "td")) for row in rows] == [
        ("Bank ★", "Active", "123.45\u00a0RUB"), ("второй", "Archived", "6.78\u00a0EUR"), ("Новый ★", "Active", "0\u00a0RUB"),
    ]
    assert _account_balances(response) == (
        {("Total", "123.45\u00a0RUB"), ("Total", "6.78\u00a0EUR")},
        {(user.username, "123.45\u00a0RUB"), ("Taylor Reed", "6.78\u00a0EUR")},
    )
    footer, = Markup.iter_elements(page, "footer")
    assert Markup.get_text(footer).strip() == f"v{VERSION}"
    assert url_account_edit(other) in [dict(link.attributes).get("href") for link in Markup.iter_elements(tbody, "a")]

def test_create_defaults_to_configured_currency_and_the_current_user_and_links_to_opening_operation(
    ledger_client: Client, url_account_create: str, url_account_edit: Callable[[Account], str],
    url_account_opening: Callable[[Account], str], book: Book, user: User, partner: User, rub: Currency, settings: SettingsProxy,
) -> None:
    euro = Currency.objects.create(code="EUR", minor_digits=2)
    settings.DEFAULT_CURRENCY = euro.code

    form = ledger_client.get(url_account_create)

    assert form.status_code == 200
    page = parse_html(form.content.decode())
    assert _selected_value(page, "currency") == euro.code
    assert _selected_value(page, "status") == Account.Status.ACTIVE
    assert _checked_users(page) == {f"{user.pk}"}
    assert any(
        (attrs := dict(node.attributes)).get("name") == "users" and attrs.get("value") == f"{partner.pk}"
        for node in Markup.iter_elements(page, "input")
    )

    created = ledger_client.post(url_account_create, {
        "csrfmiddlewaretoken": ledger_client.cookies["csrftoken"].value,
        "name": "Savings", "currency": rub.code, "users": [user.pk], "balance": "123.45",
        "status": Account.Status.ACTIVE,
    }, follow=True)

    assert created.status_code == 200
    account = book.accounts.get(name="Savings")
    assert created.redirect_chain == [(url_account_edit(account), 302)]
    assert account.currency_id == rub.code
    assert account.is_active
    assert list(account.users.values_list("pk", flat=True)) == [user.pk]
    assert not account.has_operations()
    detail = parse_html(created.content.decode())
    assert all(dict(node.attributes).get("name") != "balance" for node in Markup.iter_elements(detail, "input"))
    links = Markup.iter_elements(detail, "a")
    opening_link = next(link for link in links if Markup.get_text(link) == "Enter an opening balance")
    assert dict(opening_link.attributes)["href"] == url_account_opening(account)

@pytest.mark.parametrize(
    "headers,status,redirect_header",
    [
        pytest.param({}, 302, "Location", id="ordinary"),
        pytest.param({"HX-Request": "true"}, 200, "HX-Redirect", id="htmx"),
    ],
)
def test_saves_opening_balance_for_the_selected_account_without_a_category(
    ledger_client: Client, url_account_opening: Callable[[Account], str], url_account_edit: Callable[[Account], str],
    user: User, bank: Account, reserve: Account, expense_category: Category, book: Book,
    headers: dict[str, str], status: int, redirect_header: str,
) -> None:
    endpoint = url_account_opening(reserve)
    opening = ledger_client.get(endpoint)

    assert opening.status_code == 200
    editor = Markup.get_by_id(parse_html(opening.content.decode()), "section", "operation-panel")
    form, = Markup.iter_elements(editor, "form")
    assert dict(form.attributes)["action"] == endpoint
    assert "Opening balance" in editor
    assert "Reserve · RUB" in editor
    assert not list(Markup.iter_elements(form, "select"))
    assert {dict(field.attributes)["name"] for field in Markup.iter_elements(form, "input")} == {
        "csrfmiddlewaretoken", "amount", "description", "posted_on",
    }
    description = Markup.get_by_id(form, "input", "id_description")
    assert "data-operation-suggestions-url" not in dict(description.attributes)
    assert not book.operations.exists()

    saved = ledger_client.post(endpoint, {
        **get_csrf_fields(ledger_client), "amount": "500,25", "description": "Already on the account",
        "posted_on": "2025-06-11", "kind": Operation.Kind.EXPENSE, "account": bank.pk, "category": expense_category.pk,
    }, headers=headers)

    assert saved.status_code == status
    assert saved.headers[redirect_header] == url_account_edit(reserve)
    assert "deneg_operation_defaults" not in saved.cookies
    operation = book.operations.get()
    assert (operation.kind, operation.amount_minor, operation.posted_on, operation.created_by_id) == (
        Operation.Kind.OPENING, 50_025, date(2025, 6, 11), user.pk,
    )
    assert (operation.account, operation.category, operation.target_account) == (reserve, None, None)
    detail = parse_html(ledger_client.get(url_account_edit(reserve)).content.decode())
    balance, = Markup.iter_elements(detail, "dd")
    assert "500.25\u00a0RUB" in balance

def test_relinking_an_account_updates_the_user_balances_without_changing_the_total(
    ledger_client: Client, url_accounts: str, url_account_edit: Callable[[Account], str],
    book: Book, rub: Currency, user: User, partner: User, bank: Account, reserve: Account,
) -> None:
    other = ChartOfAccounts.save_account(book=book, name="Other account", currency=rub, users=[partner])
    _opening_balance(book=book, actor=user, account=bank, amount_minor=10_001)
    _opening_balance(book=book, actor=user, account=reserve, amount_minor=1_234)
    _opening_balance(book=book, actor=partner, account=other, amount_minor=678)
    account_url = url_account_edit(bank)

    initial = ledger_client.get(url_accounts)
    linked = ledger_client.post(account_url, {
        "csrfmiddlewaretoken": ledger_client.cookies["csrftoken"].value,
        "name": bank.name, "currency": rub.code, "users": [user.pk, partner.pk],
        "status": Account.Status.ACTIVE,
    }, follow=True)

    assert initial.status_code == linked.status_code == 200
    assert linked.redirect_chain == [(account_url, 302)]
    assert set(bank.users.values_list("pk", flat=True)) == {user.pk, partner.pk}
    assert _checked_users(parse_html(linked.content.decode())) == {f"{user.pk}", f"{partner.pk}"}
    initial_total, initial_groups = _account_balances(initial)
    updated_total, updated_groups = _account_balances(ledger_client.get(url_accounts))
    assert initial_total == updated_total == {("Total", "119.13\u00a0RUB")}
    assert initial_groups == {(user.username, "112.35\u00a0RUB"), ("Taylor Reed", "6.78\u00a0RUB")}
    assert updated_groups == {
        (user.username, "12.34\u00a0RUB"), ("Taylor Reed", "6.78\u00a0RUB"), ("Shared", "100.01\u00a0RUB"),
    }
    assert book.operations.count() == 3

def test_account_edit_can_unlink_the_last_user(
    ledger_client: Client, url_accounts: str, url_account_edit: Callable[[Account], str], bank: Account, user: User,
) -> None:
    _opening_balance(book=bank.book, actor=user, account=bank, amount_minor=4000)
    target = url_account_edit(bank)

    saved = ledger_client.post(target, {
        **get_csrf_fields(ledger_client),
        "name": "Unlinked account", "currency": bank.currency_id,
        "status": Account.Status.ACTIVE,
    }, follow=True)
    accounts = ledger_client.get(url_accounts)

    assert saved.redirect_chain == [(target, 302)]
    assert not _checked_users(parse_html(saved.content.decode()))
    bank.refresh_from_db()
    assert bank.name == "Unlinked account" and not bank.users.exists()
    assert _account_balances(accounts) == ({("Total", "40\u00a0RUB")}, {("Unassigned", "40\u00a0RUB")})

def test_superusers_stay_hidden_in_accounts_without_removing_existing_links(
    request_client: Callable[..., Client], url_accounts: str, url_account_create: str,
    url_account_edit: Callable[[Account], str], bank: Account, book: Book, rub: Currency,
    user: User, partner: User, user_create: Callable[..., User],
) -> None:
    administrator = user_create(superuser=True)
    bank.users.add(administrator)
    admin_account = ChartOfAccounts.save_account(book=book, name="Legacy account", currency=rub, users=[administrator])
    _opening_balance(book=book, actor=user, account=bank, amount_minor=4000)
    _opening_balance(book=book, actor=user, account=admin_account, amount_minor=1500)
    account_url = url_account_edit(bank)
    client = request_client(user=administrator, enforce_csrf_checks=True)

    account_list = client.get(url_accounts)
    create_form = client.get(url_account_create)
    edit_form = client.get(account_url)

    assert account_list.status_code == create_form.status_code == edit_form.status_code == 200
    assert administrator.username.encode() not in account_list.content
    tbody = next(Markup.iter_elements(parse_html(account_list.content.decode()), "tbody"))
    assert [Markup.get_text(link) for link in Markup.iter_elements(tbody, "a")] == ["Bank ★", "Legacy account ★"]
    assert _account_balances(account_list) == (
        {("Total", "55\u00a0RUB")}, {(user.username, "40\u00a0RUB"), ("Unassigned", "15\u00a0RUB")},
    )
    new_account = parse_html(create_form.content.decode())
    existing_account = parse_html(edit_form.content.decode())

    for form in (new_account, existing_account):
        inputs = (dict(node.attributes) for node in Markup.iter_elements(form, "input"))
        assert {attrs["value"] for attrs in inputs if attrs.get("name") == "users"} == {f"{user.pk}", f"{partner.pk}"}

    assert not _checked_users(new_account)
    assert _checked_users(existing_account) == {f"{user.pk}"}
    linked = client.post(account_url, {
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        "name": bank.name, "currency": rub.code, "users": [partner.pk],
        "status": Account.Status.ACTIVE,
    }, follow=True)

    assert linked.redirect_chain == [(account_url, 302)]
    assert set(bank.users.values_list("pk", flat=True)) == {administrator.pk, partner.pk}
    assert _account_balances(client.get(url_accounts)) == (
        {("Total", "55\u00a0RUB")}, {("Taylor Reed", "40\u00a0RUB"), ("Unassigned", "15\u00a0RUB")},
    )
