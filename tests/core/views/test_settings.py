from __future__ import annotations

from contextlib import closing
from datetime import date
from gzip import compress
from io import BytesIO
from json import dumps
from sqlite3 import connect
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.defaultfilters import filesizeformat
from django.test.html import parse_html
from django.urls import reverse

from deneg import VERSION
from deneg.core.imports.ledger import GnuCashImporter
from deneg.core.models import AccountUser, Book, Category, Currency, Operation
from deneg.core.services.backups import SQLiteBackups
from deneg.core.services.ledger import Journal

from .support import Markup, get_csrf_fields

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from django.test import Client
    from pytest import MonkeyPatch
    from pytest_djangoapp.fixtures.settings import SettingsProxy

    from deneg.core.models import Account, User

@pytest.fixture
def url_settings() -> str:
    return reverse("deneg:settings")

@pytest.fixture
def url_currency_create() -> str:
    return reverse("deneg:currency_create")

@pytest.fixture
def url_currency_edit() -> Callable[[Currency], str]:
    return lambda currency: reverse("deneg:currency_edit", args=[currency.pk])

@pytest.fixture
def url_book_settings() -> Callable[[Book], str]:
    return lambda book: reverse("deneg:book_settings", args=[book.pk])

@pytest.fixture
def settings_client(request_client: Callable[..., Client], user_create: Callable[..., User]) -> Client:
    return request_client(user=user_create(superuser=True), enforce_csrf_checks=True)

@pytest.fixture
def imported_book(book: Book, user: User, gnucash_xml: bytes) -> Book:
    GnuCashImporter.import_gnucash_book(book=book, actor=user, stream=BytesIO(gnucash_xml))
    return book

@pytest.fixture
def update_root(settings: SettingsProxy, tmp_path: Path) -> Path:
    settings.DENEG_UPDATE_ROOT = tmp_path
    (tmp_path / "bin").mkdir()
    (tmp_path / "state").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "bin" / "deneg-install").touch()
    return tmp_path

@pytest.fixture
def sqlite_backups(tmp_path: Path, monkeypatch: MonkeyPatch) -> SQLiteBackups:
    source = tmp_path / "ledger.sqlite3"

    with closing(connect(source)) as database:
        database.execute("CREATE TABLE ledger (entry INTEGER)")
        database.execute("INSERT INTO ledger VALUES (42)")
        database.commit()

    backups = SQLiteBackups(source, tmp_path / "backups")
    monkeypatch.setattr(SQLiteBackups, "for_default_database", classmethod(lambda cls: backups))
    return backups

def test_admin_can_create_a_backup_and_download_it_from_the_list(
    settings_client: Client, url_settings: str, sqlite_backups: SQLiteBackups, run_backup_job: Callable[[], None],
) -> None:
    url = reverse("deneg:backups")
    headers = {"HX-Request": "true", "HX-Target": "settings-backups"}
    page = settings_client.get(url_settings)
    rejected = settings_client.post(url, headers=headers)

    started = settings_client.post(url, get_csrf_fields(settings_client), headers=headers)

    assert b"Data backups" in page.content
    assert rejected.status_code == 403
    assert started.status_code == 200 and not sqlite_backups.list_files()
    block = Markup.get_by_id(parse_html(started.content.decode()), "section", "settings-backups")
    assert dict(block.attributes)["hx-trigger"] == "every 1s"
    poll = dict(block.attributes)["hx-get"]
    assert poll == url
    run_backup_job()

    ready = settings_client.get(poll, headers=headers)
    snapshot, = sqlite_backups.list_files()
    download = reverse("deneg:backup_download", args=[snapshot.name])
    block = Markup.get_by_id(parse_html(ready.content.decode()), "section", "settings-backups")
    link, = Markup.iter_elements(block, "a")
    attributes = dict(link.attributes)
    assert "hx-trigger" not in dict(block.attributes)
    assert attributes["href"] == download and "download" in attributes and "hidden" not in attributes
    assert Markup.get_text(link) == snapshot.name and filesizeformat(snapshot.size) in block

    response = settings_client.get(download)

    try:
        assert response.status_code == 200 and response.streaming
        assert response.headers["Content-Type"] == "application/vnd.sqlite3"
        assert response.headers["Content-Disposition"] == f'attachment; filename="{snapshot.name}"'
        assert "no-store" in response.headers["Cache-Control"]
        assert b"".join(response.streaming_content).startswith(b"SQLite format 3\x00")

    finally:
        response.close()

def test_sqlite_backups_require_an_administrator(ledger_client: Client, sqlite_backups: SQLiteBackups) -> None:
    url = reverse("deneg:backups")
    download = reverse("deneg:backup_download", args=["deneg-2026-12-12_00-00-00.000000Z.sqlite3"])

    assert ledger_client.get(url).status_code == 403
    assert ledger_client.post(url, get_csrf_fields(ledger_client)).status_code == 403
    assert ledger_client.get(download).status_code == 403
    assert sqlite_backups.get_job() is None

def test_backup_block_is_not_available_for_an_in_memory_database(settings_client: Client, url_settings: str) -> None:
    url = reverse("deneg:backups")

    response = settings_client.get(url_settings)

    assert response.status_code == 200 and b'id="settings-backups"' not in response.content
    assert settings_client.post(url, get_csrf_fields(settings_client)).status_code == 404

def test_settings_lists_books_and_shows_gear_next_to_users(
    settings_client: Client, book: Book, url_settings: str, url_book_settings: Callable[[Book], str],
) -> None:
    other = Book.objects.create(name="Another book")

    response = settings_client.get(url_settings, headers={"Accept-Language": "ru"})

    assert response.status_code == 200
    page = parse_html(response.content.decode())
    header = next(Markup.iter_elements(page, "header"))
    links = list(Markup.iter_elements(header, "a"))
    index = next(index for index, link in enumerate(links) if dict(link.attributes)["href"] == url_settings)
    assert dict(links[index].attributes)["aria-label"] == "Настройки"
    assert dict(links[index].attributes)["aria-current"] == "page"
    assert dict(links[index + 1].attributes)["aria-label"] == "Пользователи"
    assert {url_book_settings(book), url_book_settings(other)} <= {
        dict(link.attributes)["href"] for link in Markup.iter_elements(page, "a")
    }

def test_superuser_can_add_currency_from_settings(
    settings_client: Client, url_settings: str, url_currency_create: str, url_currency_edit: Callable[[Currency], str],
    rub: Currency,
) -> None:
    Currency.objects.create(code="USD")
    data = {"code": " jpy ", "minor_digits": "0"}

    page = settings_client.get(url_settings)
    original = Markup.get_by_id(parse_html(page.content.decode()), "section", "settings-currencies")
    add_link, = [link for link in Markup.iter_elements(original, "a") if dict(link.attributes)["href"] == url_currency_create]
    assert dict(add_link.attributes)["aria-label"] == "Add currency"
    assert list(Markup.iter_elements(add_link, "svg")) and not Markup.get_text(add_link).strip()
    assert not list(Markup.iter_elements(original, "form"))

    form = settings_client.get(url_currency_create)
    rejected = settings_client.post(url_currency_create, data)
    saved = settings_client.post(url_currency_create, {**data, **get_csrf_fields(settings_client)}, follow=True)

    assert rejected.status_code == 403
    assert saved.redirect_chain == [(url_settings, 302)] and b"Currency added." in saved.content
    precision = Markup.get_by_id(parse_html(form.content.decode()), "input", "id_minor_digits")
    assert dict(precision.attributes)["value"] == "2"
    updated = parse_html(saved.content.decode())
    assert [Markup.get_text(heading) for heading in Markup.iter_elements(updated, "h2")] == [
        "Books", "Currencies", "Update",
    ]
    section = Markup.get_by_id(updated, "section", "settings-currencies")
    list_body, = Markup.iter_elements(section, "tbody")
    assert [
        (Markup.get_text(next(Markup.iter_elements(row, "th"))), Markup.get_text(next(Markup.iter_elements(row, "td"))))
        for row in Markup.iter_elements(list_body, "tr")
    ] == [("JPY", "0"), ("RUB", "2"), ("USD", "2")]
    yen = Currency.objects.get(code="JPY")
    assert yen.minor_digits == 0
    assert url_currency_edit(yen) in {dict(link.attributes)["href"] for link in Markup.iter_elements(section, "a")}

@pytest.mark.parametrize(("code", "precision", "error"), [
    pytest.param("rub", "6", "This currency already exists.", id="duplicate"),
    pytest.param("E1R", "2", "Use a three-letter currency code.", id="invalid-code"),
    pytest.param("EUR", "-1", "Ensure this value is greater than or equal to 0.", id="negative-precision"),
    pytest.param("EUR", "7", "Ensure this value is less than or equal to 6.", id="excessive-precision"),
])
def test_settings_reject_invalid_currencies(
    settings_client: Client, url_currency_create: str, rub: Currency, code: str, precision: str, error: str,
) -> None:
    settings_client.get(url_currency_create)

    response = settings_client.post(url_currency_create, {
        **get_csrf_fields(settings_client), "code": code, "minor_digits": precision,
    })

    assert response.status_code == 200 and error.encode() in response.content
    assert list(Currency.objects.values_list("code", "minor_digits")) == [(rub.code, 2)]

@pytest.mark.parametrize(("digits", "amount", "scaled"), [
    pytest.param(3, 215, 2150, id="increase"),
    pytest.param(1, 230, 23, id="decrease"),
])
def test_superuser_can_edit_currency_precision_without_changing_amounts(
    settings_client: Client, url_settings: str, url_currency_edit: Callable[[Currency], str], rub: Currency,
    book: Book, bank: Account, user: User, digits: int, amount: int, scaled: int,
) -> None:
    operation = Journal.create_operation(
        book=book, actor=user, kind=Operation.Kind.OPENING, account=bank, amount_minor=amount,
        posted_on=date(2026, 12, 12), description="Opening amount",
    )
    target = url_currency_edit(rub)
    form = settings_client.get(target)

    saved = settings_client.post(target, {
        **get_csrf_fields(settings_client), "minor_digits": digits, "code": "EUR",
    })

    assert saved.status_code == 302 and saved.headers["Location"] == url_settings
    assert b'name="code"' not in form.content
    precision = Markup.get_by_id(parse_html(form.content.decode()), "input", "id_minor_digits")
    assert dict(precision.attributes)["value"] == "2"
    rub.refresh_from_db()
    operation.refresh_from_db()
    assert rub.minor_digits == digits and operation.amount_minor == scaled
    assert operation.currency_id == rub.code and not Currency.objects.filter(pk="EUR").exists()

@pytest.mark.parametrize(("digits", "amount", "error"), [
    pytest.param(1, 215, "Existing amounts cannot be represented without rounding.", id="would-round"),
    pytest.param(3, 10**18, "Some amounts are too large for this precision.", id="would-overflow"),
])
def test_currency_edit_rejects_changes_that_would_corrupt_amounts(
    settings_client: Client, url_currency_edit: Callable[[Currency], str], rub: Currency,
    book: Book, bank: Account, user: User, digits: int, amount: int, error: str,
) -> None:
    operation = Journal.create_operation(
        book=book, actor=user, kind=Operation.Kind.OPENING, account=bank, amount_minor=amount,
        posted_on=date(2026, 12, 12), description="Opening amount",
    )
    target = url_currency_edit(rub)
    settings_client.get(target)

    rejected = settings_client.post(target, {**get_csrf_fields(settings_client), "minor_digits": digits})

    assert rejected.status_code == 200 and error.encode() in rejected.content
    rub.refresh_from_db()
    operation.refresh_from_db()
    assert rub.minor_digits == 2 and operation.amount_minor == amount

def test_settings_checks_for_the_newest_compatible_pypi_release(
    settings_client: Client, url_settings: str, update_root: Path, monkeypatch: MonkeyPatch,
) -> None:
    wheel = "deneg-{}-py3-none-any.whl"
    files = [
        {"filename": wheel.format("1.2.0")},
        {"filename": wheel.format("1.10.0"), "requires-python": ">=3.12"},
        {"filename": wheel.format("2.0.0"), "requires-python": ">=4"},
        {"filename": wheel.format("2.1.0rc1")},
        {"filename": wheel.format("2.2.0"), "yanked": True},
        {"filename": "deneg-2.3.0.tar.gz"},
        {"filename": "deneg-2.4.0-cp311-cp311-win_amd64.whl"},
    ]
    fetch = Mock(return_value=BytesIO(dumps({"files": files}).encode()))
    monkeypatch.setattr("deneg.core.services.updates.urlopen", fetch)

    page = settings_client.get(url_settings)
    fetch.assert_not_called()
    response = settings_client.post(url_settings, {**get_csrf_fields(settings_client), "action": "check-update"})

    assert page.status_code == response.status_code == 200
    assert f"Installed version: {VERSION}".encode() in page.content
    assert b"Available version: 1.10.0" in response.content
    assert b'class="badge badge-soft badge-info"' in response.content
    assert b"Install update" in response.content and b"PyPI" not in response.content
    fetch.assert_called_once()
    assert fetch.call_args.args[0].full_url == "https://pypi.org/simple/deneg/"
    assert not (update_root / "state" / "update.request").exists()

def test_settings_reports_when_pypi_is_unavailable(
    settings_client: Client, url_settings: str, update_root: Path, monkeypatch: MonkeyPatch,
) -> None:
    monkeypatch.setattr("deneg.core.services.updates.urlopen", Mock(side_effect=TimeoutError))
    settings_client.get(url_settings)

    response = settings_client.post(url_settings, {**get_csrf_fields(settings_client), "action": "check-update"})

    assert response.status_code == 200
    assert b"Could not check for updates." in response.content
    assert b'class="badge badge-soft badge-error"' in response.content
    assert b"Install update" not in response.content and b"PyPI" not in response.content
    assert not (update_root / "state" / "update.request").exists()

@pytest.mark.parametrize(("result", "label", "badge", "installed"), [
    pytest.param("success", "Update complete.", "badge-success", "0.4.0", id="success"),
    pytest.param("exit-code", "Update failed.", "badge-error", VERSION, id="failed"),
])
def test_settings_disables_a_queued_update_until_its_result(
    settings_client: Client, url_settings: str, update_root: Path, monkeypatch: MonkeyPatch,
    result: str, label: str, badge: str, installed: str,
) -> None:
    settings_client.get(url_settings)
    marker = update_root / "state" / "update.request"
    data = {"action": "update", "version": "2.0.0", "index": "https://example.invalid"}
    headers = {"HX-Request": "true", "HX-Target": "settings-update"}

    rejected = settings_client.post(url_settings, data)
    assert rejected.status_code == 403
    assert not marker.exists()

    data.update(get_csrf_fields(settings_client))
    queued = settings_client.post(url_settings, data, headers=headers)
    initial = marker.stat()
    duplicate = settings_client.post(url_settings, data, headers=headers)

    assert queued.status_code == duplicate.status_code == 200

    for pending in (queued, duplicate):
        fragment = parse_html(pending.content.decode())
        button, = Markup.iter_elements(fragment, "button")
        assert Markup.get_text(button) == "Install update"
        assert "disabled" in dict(button.attributes)
        assert "Updating…" in fragment
        assert b'hx-trigger="every 3s"' in pending.content

    assert initial.st_mtime_ns == marker.stat().st_mtime_ns
    assert marker.read_bytes() == b""

    (update_root / "config" / "update-result").write_text(f"{result}\n", encoding="utf-8")
    marker.unlink()
    monkeypatch.setattr("deneg.core.views.settings.VERSION", installed)
    completed = settings_client.get(url_settings, headers=headers)

    if result == "success":
        assert completed.headers["HX-Refresh"] == "true"
        completed = settings_client.get(url_settings)

    else:
        assert "HX-Refresh" not in completed.headers

    assert label.encode() in completed.content and badge.encode() in completed.content
    assert f"Installed version: {installed}".encode() in completed.content
    fragment = Markup.get_by_id(parse_html(completed.content.decode()), "section", "settings-update")
    button, = Markup.iter_elements(fragment, "button")
    assert Markup.get_text(button) == "Check for updates"
    assert "disabled" not in dict(button.attributes)
    assert b'hx-trigger="every 3s"' not in completed.content

def test_staff_without_superuser_privileges_cannot_manage_settings(
    request_client: Callable[..., Client], user: User, book: Book, url_categories: str,
    url_settings: str, url_book_settings: Callable[[Book], str],
    url_currency_create: str, url_currency_edit: Callable[[Currency], str], rub: Currency,
) -> None:
    user.is_staff = True
    user.save(update_fields=["is_staff"])
    client = request_client(user=user)
    target = url_book_settings(book)

    assert url_settings.encode() not in client.get(url_categories).content
    assert client.get(url_settings).status_code == 403
    assert client.post(url_settings, {"action": "update"}).status_code == 403
    assert client.get(url_currency_create).status_code == 403
    assert client.post(url_currency_create, {"code": "EUR", "minor_digits": "2"}).status_code == 403
    assert client.get(url_currency_edit(rub)).status_code == 403
    assert client.post(url_currency_edit(rub), {"minor_digits": "3"}).status_code == 403
    assert client.get(target).status_code == 403
    assert client.post(target, {"action": "rename", "name": "Changed"}).status_code == 403
    assert client.post(target, {"action": "import"}).status_code == 403
    assert client.get(target, {"action": "clear"}).status_code == 403
    assert client.post(target, {"action": "clear", "confirm": "yes"}).status_code == 403
    book.refresh_from_db()
    assert book.name != "Changed"
    assert not Currency.objects.filter(code="EUR").exists()
    rub.refresh_from_db()
    assert rub.minor_digits == 2

def test_superuser_can_rename_the_selected_book(
    settings_client: Client, book: Book, url_book_settings: Callable[[Book], str],
) -> None:
    other = Book.objects.create(name="Another book")
    target = url_book_settings(other)
    settings_client.get(target)

    rejected = settings_client.post(target, {"action": "rename", "name": "Renamed"})
    saved = settings_client.post(target, {**get_csrf_fields(settings_client), "action": "rename", "name": " Renamed "})

    assert rejected.status_code == 403
    assert saved.status_code == 302 and saved.headers["Location"] == target
    book.refresh_from_db()
    other.refresh_from_db()
    assert other.name == "Renamed" and book.name == "Default"

def test_clear_book_requires_confirmation_and_preserves_other_books(
    settings_client: Client, imported_book: Book, user: User, gnucash_xml: bytes, url_book_settings: Callable[[Book], str],
) -> None:
    other = Book.objects.create(name="Another book")
    GnuCashImporter.import_gnucash_book(book=other, actor=user, stream=BytesIO(gnucash_xml))
    target = url_book_settings(imported_book)
    accounts = list(imported_book.accounts.values_list("pk", flat=True))
    page = parse_html(settings_client.get(target).content.decode())
    button, = (link for link in Markup.iter_elements(page, "a") if Markup.get_text(link).strip() == "Clear")
    attrs = dict(button.attributes)
    headers = {"HX-Request": "true", "HX-Target": "action-dialog-content"}
    action = {"action": "clear"}

    ordinary = settings_client.get(attrs["href"])
    dialog = settings_client.get(attrs["hx-get"], headers=headers)
    missing_token = settings_client.post(target, {**action, "confirm": "yes"})
    unconfirmed = settings_client.post(target, {**get_csrf_fields(settings_client), **action})

    assert attrs["hx-target"] == "#action-dialog-content"
    assert ordinary.status_code == dialog.status_code == 200
    assert b"will be deleted permanently" in ordinary.content and b"will be deleted permanently" in dialog.content
    assert b'id="dialog-heading"' in dialog.content and b"<main " not in dialog.content
    assert b'name="confirm" value="yes"' in dialog.content
    assert missing_token.status_code == 403 and unconfirmed.status_code == 400
    assert imported_book.operations.count() == 7
    assert imported_book.categories.get(name="Lunch").parent.name == "Food"

    cleared = settings_client.post(target, {**get_csrf_fields(settings_client), **action, "confirm": "yes"}, headers=headers)
    refreshed = settings_client.get(target)

    assert cleared.status_code == 200 and cleared.headers["HX-Redirect"] == target
    assert refreshed.status_code == 200 and b"Book cleared." in refreshed.content
    assert b"data-import-submit" in refreshed.content and b"?action=clear" not in refreshed.content
    imported_book.refresh_from_db()
    user.refresh_from_db()
    assert imported_book.name == "Default" and imported_book.is_empty()
    assert not AccountUser.objects.filter(account_id__in=accounts).exists()
    assert other.operations.count() == 7
    assert other.categories.get(name="Lunch").parent.name == "Food"
    assert other.accounts.filter(users=user).count() == 3
    assert Currency.objects.filter(pk="RUB").exists()

def test_clear_book_leaves_all_data_intact_if_another_book_references_it(
    settings_client: Client, imported_book: Book, url_book_settings: Callable[[Book], str],
) -> None:
    other = Book.objects.create(name="Another book")
    parent = imported_book.categories.get(name="Food")
    foreign = Category.objects.create(book=other, name="Legacy reference", kind=parent.kind, parent=parent)
    target = url_book_settings(imported_book)
    settings_client.get(target)

    response = settings_client.post(target, {
        **get_csrf_fields(settings_client), "action": "clear", "confirm": "yes",
    }, follow=True)

    assert response.redirect_chain == [(target, 302)]
    assert b"The book cannot be cleared because its data is used elsewhere." in response.content
    assert imported_book.operations.count() == 7
    assert imported_book.accounts.count() == 3
    assert imported_book.categories.get(name="Lunch").parent_id == parent.pk
    foreign.refresh_from_db()
    assert foreign.parent_id == parent.pk

@pytest.mark.parametrize(("compressed", "memory_limit"), [
    pytest.param(False, 1024**2, id="plain-xml"),
    pytest.param(True, 0, id="gzip-on-disk"),
])
def test_upload_imports_immediately_into_the_selected_book(
    settings_client: Client, book: Book, rub: Currency, user: User, url_book_settings: Callable[[Book], str],
    gnucash_xml: bytes, compressed: bool, memory_limit: int, settings: SettingsProxy,
) -> None:
    settings.FILE_UPLOAD_MAX_MEMORY_SIZE = memory_limit
    other = Book.objects.create(name="Another book")
    target = url_book_settings(other)
    page = settings_client.get(target)
    contents = compress(gnucash_xml.replace(b"RUB", b"EUR")) if compressed else gnucash_xml
    data = {"action": "import", "actor": user.pk, **get_csrf_fields(settings_client)}

    response = settings_client.post(target, {**data, "file": SimpleUploadedFile("finance", contents)}, follow=True)

    assert b'enctype="multipart/form-data"' in page.content
    assert b"data-import-submit" in page.content
    assert response.redirect_chain == [(target, 302)]
    assert b"Imported 7 operations." in response.content
    assert b"GnuCash import is only available in an empty book." in response.content
    assert other.operations.count() == 7
    assert set(other.operations.values_list("created_by_id", flat=True)) == {user.pk}
    assert set(other.operations.values_list("currency_id", flat=True)) == {"EUR" if compressed else "RUB"}
    assert other.accounts.filter(users=user).count() == 3
    assert book.is_empty()

    repeated = settings_client.post(target, {**data, "file": SimpleUploadedFile("finance", contents)})

    assert repeated.status_code == 200
    assert other.operations.count() == 7

@pytest.mark.parametrize(("active", "invalid_xml", "error"), [
    pytest.param(False, False, "Select a valid choice", id="inactive-author"),
    pytest.param(True, True, "Read a valid GnuCash XML or gzip file", id="invalid-file"),
])
def test_upload_validation_does_not_change_the_book(
    settings_client: Client, book: Book, rub: Currency, user: User, url_book_settings: Callable[[Book], str],
    gnucash_xml: bytes, active: bool, invalid_xml: bool, error: str,
) -> None:
    user.is_active = active
    user.save(update_fields=["is_active"])
    target = url_book_settings(book)
    settings_client.get(target)
    contents = b"invalid" if invalid_xml else gnucash_xml

    response = settings_client.post(target, {
        **get_csrf_fields(settings_client), "action": "import", "actor": user.pk,
        "file": SimpleUploadedFile("finance", contents),
    })

    assert response.status_code == 200
    assert error in response.content.decode()
    assert book.is_empty()
