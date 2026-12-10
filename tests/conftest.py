from __future__ import annotations

from os import environ
from typing import TYPE_CHECKING

import pytest
from django.urls import reverse
from pytest_djangoapp import configure_djangoapp_plugin

if TYPE_CHECKING:
    from deneg.core.models import Book, Currency

environ["PYTHON_ENV"] = "testing"
pytest_plugins = configure_djangoapp_plugin(settings="deneg.settings")

@pytest.fixture
def book() -> Book:
    from deneg.core.models import Book

    return Book.objects.get_or_create(name="Default")[0]

@pytest.fixture
def rub() -> Currency:
    from deneg.core.models import Currency

    return Currency.objects.get_or_create(code="RUB", defaults={"minor_digits": 2})[0]

@pytest.fixture
def url_categories() -> str:
    return reverse("deneg:categories")

@pytest.fixture
def url_signin() -> str:
    return reverse("deneg:signin")

@pytest.fixture
def url_signout() -> str:
    return reverse("deneg:signout")

@pytest.fixture
def url_admin_user_create() -> str:
    return reverse("admin:core_user_add")

@pytest.fixture
def url_admin_login() -> str:
    return reverse("admin:login")
