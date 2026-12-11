from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import SESSION_KEY
from django.test.html import parse_html
from django.urls import reverse

from .support import Markup, get_csrf_fields

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client

    from deneg.core.models import Book, User

_PASSWORD = "Example!Harbor72"

@pytest.fixture
def url_users() -> str:
    return reverse("deneg:users")

@pytest.fixture
def url_user_create() -> str:
    return reverse("deneg:user_create")

@pytest.fixture
def url_user_edit(user: User) -> str:
    return reverse("deneg:user_edit", args=[user.pk])

@pytest.fixture
def administrator(user_create: Callable[..., User]) -> User:
    return user_create(superuser=True)

@pytest.fixture
def users_client(request_client: Callable[..., Client], administrator: User) -> Client:
    return request_client(user=administrator, enforce_csrf_checks=True)

@pytest.fixture
def url_admin_edit(administrator: User) -> str:
    return reverse("deneg:user_edit", args=[administrator.pk])

def test_superuser_sees_users_icon_and_links(
    users_client: Client, user: User, url_users: str, url_user_create: str, url_user_edit: str,
) -> None:
    user.first_name, user.last_name = "Morgan", "Lee"
    user.save(update_fields=["first_name", "last_name"])

    response = users_client.get(url_users, headers={"Accept-Language": "ru"})

    assert response.status_code == 200
    page = parse_html(response.content.decode())
    header = next(Markup.iter_elements(page, "header"))
    users_link, = (link for link in Markup.iter_elements(header, "a") if dict(link.attributes)["href"] == url_users)
    icon, = Markup.iter_elements(users_link, "svg")
    attrs = dict(users_link.attributes)
    assert attrs["aria-current"] == "page"
    assert attrs["title"] == attrs["aria-label"] == "Пользователи"
    assert dict(icon.attributes)["aria-hidden"] == "true"
    assert not Markup.get_text(users_link).strip()
    assert "Morgan Lee" in Markup.get_text(page)
    assert {url_user_create, url_user_edit} <= {dict(link.attributes).get("href") for link in Markup.iter_elements(page, "a")}

@pytest.mark.parametrize("staff", [False, True])
def test_non_superuser_cannot_access_user_management(
    staff: bool, request_client: Callable[..., Client], user: User, book: Book, url_categories: str,
    url_users: str, url_user_create: str, url_user_edit: str,
) -> None:
    user.is_staff = staff
    user.save(update_fields=["is_staff"])
    client = request_client(user=user)

    assert url_users.encode() not in client.get(url_categories).content
    assert client.get(url_users).status_code == 403
    assert client.get(url_user_create).status_code == 403
    assert client.get(url_user_edit).status_code == 403
    assert client.post(url_user_create).status_code == 403
    assert client.post(url_user_edit, {"first_name": "Changed"}).status_code == 403
    user.refresh_from_db()
    assert user.first_name != "Changed"

def test_users_page_requires_signin(request_client: Callable[..., Client], url_users: str, url_signin: str) -> None:

    response = request_client().get(url_users)

    assert response.status_code == 302
    assert urlsplit(response.headers["Location"]).path == url_signin

def test_superuser_adds_a_regular_user(
    users_client: Client, user_model: type[User], url_user_create: str, url_users: str,
) -> None:
    page = users_client.get(url_user_create, headers={"Accept-Language": "en"})
    assert page.status_code == 200
    assert b"Your password must contain" not in page.content
    assert b"Enter the same password as before" not in page.content
    data = {
        "username": "new-user", "first_name": "Alex", "last_name": "River",
        "password1": _PASSWORD, "password2": _PASSWORD, "is_superuser": "on", "is_staff": "on",
    }

    assert users_client.post(url_user_create, data).status_code == 403
    response = users_client.post(url_user_create, {**data, **get_csrf_fields(users_client)})

    assert response.status_code == 302 and response.headers["Location"] == url_users
    created = user_model.objects.get(username="new-user")
    assert created.get_full_name() == "Alex River"
    assert created.is_active and not created.is_staff and not created.is_superuser
    assert created.password != _PASSWORD and created.check_password(_PASSWORD)

@pytest.mark.parametrize(("password", "confirmation", "error"), [
    pytest.param(_PASSWORD, "different", "password fields didn’t match", id="mismatch"),
    pytest.param("1234567", "1234567", "password is too short", id="too-short"),
])
def test_user_creation_rejects_invalid_passwords(
    users_client: Client, user_model: type[User], url_user_create: str,
    password: str, confirmation: str, error: str,
) -> None:
    users_client.get(url_user_create)

    response = users_client.post(url_user_create, {
        **get_csrf_fields(users_client), "username": "new-user", "password1": password, "password2": confirmation,
    })

    assert response.status_code == 200
    assert error in response.content.decode()
    assert f'value="{password}"'.encode() not in response.content
    assert not user_model.objects.filter(username="new-user").exists()

def test_superuser_edits_names_without_changing_credentials_or_role(
    users_client: Client, user: User, url_user_edit: str, url_users: str,
) -> None:
    username, password = user.username, user.password
    page = users_client.get(url_user_edit)

    response = users_client.post(url_user_edit, {
        **get_csrf_fields(users_client), "first_name": "Jamie", "last_name": "River", "is_active": "on",
        "username": "replacement", "password": _PASSWORD, "is_superuser": "on", "is_staff": "on",
    })

    fields = {dict(node.attributes).get("name") for node in Markup.iter_elements(parse_html(page.content.decode()), "input")}
    assert fields == {"first_name", "last_name", "is_active", "csrfmiddlewaretoken"}
    assert response.status_code == 302 and response.headers["Location"] == url_users
    user.refresh_from_db()
    assert (user.first_name, user.last_name) == ("Jamie", "River")
    assert (user.username, user.password) == (username, password)
    assert user.is_active and not user.is_staff and not user.is_superuser

def test_deactivation_blocks_signin_until_the_user_is_reactivated(
    users_client: Client, request_client: Callable[..., Client], user: User, url_user_edit: str,
    url_users: str, url_signin: str,
) -> None:
    users_client.get(url_user_edit)
    names = {"first_name": user.first_name, "last_name": user.last_name}
    deactivation = users_client.post(url_user_edit, {**get_csrf_fields(users_client), **names})
    client = request_client(enforce_csrf_checks=True)
    client.get(url_signin)
    credentials = {"signin_flow": "DenegSignin", "username": user.username, "password": user.password_plain}

    rejected = client.post(url_signin, {**get_csrf_fields(client), **credentials})

    assert deactivation.status_code == 302
    user.refresh_from_db()
    assert not user.is_active
    assert "Неактивный" in users_client.get(url_users, headers={"Accept-Language": "ru"}).content.decode()
    assert rejected.status_code == 200 and SESSION_KEY not in client.session

    reactivation = users_client.post(url_user_edit, {**get_csrf_fields(users_client), **names, "is_active": "on"})
    accepted = client.post(url_signin, {**get_csrf_fields(client), **credentials})

    assert reactivation.status_code == 302
    user.refresh_from_db()
    assert user.is_active
    assert accepted.status_code == 302 and client.session[SESSION_KEY] == f"{user.pk}"

def test_superuser_cannot_deactivate_their_own_account(
    users_client: Client, administrator: User, url_admin_edit: str,
) -> None:
    page = parse_html(users_client.get(url_admin_edit).content.decode())
    checkbox, = (node for node in Markup.iter_elements(page, "input") if dict(node.attributes).get("name") == "is_active")

    response = users_client.post(url_admin_edit, {**get_csrf_fields(users_client), "first_name": "Alex"})

    assert "disabled" in dict(checkbox.attributes)
    assert response.status_code == 302
    administrator.refresh_from_db()
    assert administrator.is_active and administrator.first_name == "Alex"
