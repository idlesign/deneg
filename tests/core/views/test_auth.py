from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import SESSION_KEY
from django.db import connection
from django.templatetags.static import static
from django.test.html import parse_html
from django.urls import reverse

from .support import Markup

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client
    from pytest_djangoapp.fixtures.admin import AdminClient

    from deneg.core.models import Book, User

def test_accounts_use_isolated_test_database(user: User, user_model: type[User]) -> None:

    assert connection.vendor == "sqlite"
    assert connection.is_in_memory_db()
    assert user_model.objects.filter(pk=user.pk).exists()

@pytest.fixture
def url_home() -> str:
    return reverse("deneg:home")

def test_home_opens_the_category_workspace(
    request_client: Callable[..., Client], url_home: str, url_categories: str,
) -> None:

    response = request_client().get(url_home)

    assert response.status_code == 302 and response.headers["Location"] == url_categories

def test_signin_uses_the_same_versioned_icon_for_the_tab_and_header(
    request_client: Callable[..., Client], url_signin: str, url_categories: str,
) -> None:
    page = parse_html(request_client().get(url_signin).content.decode())
    favicon, = (link for link in Markup.iter_elements(page, "link") if dict(link.attributes).get("rel") == "icon")
    header, = Markup.iter_elements(page, "header")
    home_link, = Markup.iter_elements(header, "a")
    icon, = Markup.iter_elements(home_link, "img")

    assert dict(home_link.attributes)["href"] == url_categories
    assert not Markup.get_text(home_link).strip()
    assert dict(icon.attributes)["alt"] == "deneg"
    icon_url = dict(icon.attributes)["src"]
    assert dict(favicon.attributes)["href"] == icon_url
    target = urlsplit(icon_url)
    assert target.path == static("deneg/icon.svg")
    assert parse_qs(target.query).get("v")

def test_signin_opens_the_category_workspace(
    request_client: Callable[..., Client], user: User, url_signin: str, url_categories: str, url_admin_user_create: str,
) -> None:
    client = request_client(enforce_csrf_checks=True)
    client.get(url_signin)
    payload = {
        "signin_flow": "DenegSignin",
        "username": user.username,
        "password": user.password_plain,
        "next": url_admin_user_create,
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    }

    response = client.post(url_signin, payload)

    assert response.status_code == 302
    assert response.headers["Location"] == url_categories
    assert client.session[SESSION_KEY] == f"{user.pk}"

def test_signin_rejects_bad_password(request_client: Callable[..., Client], user: User, url_signin: str) -> None:
    client = request_client(enforce_csrf_checks=True)
    client.get(url_signin)
    payload = {
        "signin_flow": "DenegSignin",
        "username": user.username,
        "password": "wrong-password",
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    }

    response = client.post(url_signin, payload, headers={"Accept-Language": "en"})

    assert response.status_code == 200
    assert b"Please enter a correct username and password" in response.content
    assert SESSION_KEY not in client.session

def test_guest_is_redirected_from_categories(
    request_client: Callable[..., Client], url_categories: str, url_signin: str,
) -> None:

    response = request_client().get(url_categories)

    assert response.status_code == 302
    target = urlsplit(response.headers["Location"])
    assert target.path == url_signin
    assert parse_qs(target.query) == {"next": [url_categories]}

def test_signout_shows_an_accessible_icon(
    request_client: Callable[..., Client], user: User, book: Book, url_categories: str, url_signout: str,
) -> None:

    response = request_client(user=user).get(url_categories, headers={"Accept-Language": "ru"})

    rendered = parse_html(response.content.decode())
    form, = (form for form in Markup.iter_elements(rendered, "form") if dict(form.attributes).get("action") == url_signout)
    button, = Markup.iter_elements(form, "button")
    icon, = Markup.iter_elements(button, "svg")
    assert dict(button.attributes)["title"] == dict(button.attributes)["aria-label"] == "Выйти"
    assert not Markup.get_text(button).strip()
    assert dict(icon.attributes)["aria-hidden"] == "true"

def test_signout_requires_protected_post(
    request_client: Callable[..., Client], user: User, book: Book, url_categories: str, url_signin: str, url_signout: str,
) -> None:
    client = request_client(user=user, enforce_csrf_checks=True)
    client.get(url_categories)
    token = client.cookies["csrftoken"].value

    get_response = client.get(url_signout)
    unprotected_response = client.post(url_signout)

    assert get_response.status_code == 405
    assert unprotected_response.status_code == 403
    assert client.session[SESSION_KEY] == f"{user.pk}"

    response = client.post(url_signout, {"csrfmiddlewaretoken": token})

    assert response.status_code == 302
    assert response.headers["Location"] == url_signin
    assert SESSION_KEY not in client.session

def test_signin_does_not_offer_or_process_registration(
    request_client: Callable[..., Client], url_signin: str, user_model: type[User],
) -> None:
    client = request_client(enforce_csrf_checks=True)
    page = client.get(url_signin)
    payload = {
        "signup_flow": "ModernSignup",
        "username": "public-registration",
        "password1": "UnsolicitedRegistration-2026",
        "password2": "UnsolicitedRegistration-2026",
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    }

    response = client.post(url_signin, payload)

    assert b"name=\"signin_flow\"" in page.content
    assert b"name=\"signup_flow\"" not in page.content
    assert response.status_code == 200
    assert not user_model.objects.filter(username="public-registration").exists()

def test_regular_user_cannot_open_admin(
    request_client: Callable[..., Client], user: User, url_admin_user_create: str, url_admin_login: str,
) -> None:

    response = request_client(user=user).get(url_admin_user_create)

    assert response.status_code == 302
    assert urlsplit(response.headers["Location"]).path == url_admin_login

def test_administrator_can_open_add_user_page(admin_client: AdminClient, user_model: type[User]) -> None:
    admin_client.configure(app=user_model._meta.app_label, model=user_model)

    response = admin_client.client.get(admin_client.url_add)

    assert response.status_code == 200
    assert b"name=\"username\"" in response.content
