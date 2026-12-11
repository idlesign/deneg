from __future__ import annotations

from gzip import compress
from typing import TYPE_CHECKING

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test.html import parse_html
from django.urls import reverse

from deneg.core.models import Book

from .support import Markup, get_csrf_fields

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client
    from pytest_djangoapp.fixtures.settings import SettingsProxy

    from deneg.core.models import Currency, User

@pytest.fixture
def url_settings() -> str:
    return reverse("deneg:settings")

@pytest.fixture
def url_book_settings() -> Callable[[Book], str]:
    return lambda book: reverse("deneg:book_settings", args=[book.pk])

@pytest.fixture
def settings_client(request_client: Callable[..., Client], user_create: Callable[..., User]) -> Client:
    return request_client(user=user_create(superuser=True), enforce_csrf_checks=True)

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

def test_staff_without_superuser_privileges_cannot_manage_books(
    request_client: Callable[..., Client], user: User, book: Book, url_categories: str,
    url_settings: str, url_book_settings: Callable[[Book], str],
) -> None:
    user.is_staff = True
    user.save(update_fields=["is_staff"])
    client = request_client(user=user)
    target = url_book_settings(book)

    assert url_settings.encode() not in client.get(url_categories).content
    assert client.get(url_settings).status_code == 403
    assert client.get(target).status_code == 403
    assert client.post(target, {"action": "rename", "name": "Changed"}).status_code == 403
    assert client.post(target, {"action": "import"}).status_code == 403
    book.refresh_from_db()
    assert book.name != "Changed"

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
