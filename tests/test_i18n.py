from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client

    from deneg.core.models import Book, Currency, User

@pytest.mark.parametrize(
    ("accept_language", "language", "heading"),
    [
        pytest.param("ru-RU,ru;q=0.9,en;q=0.8", "ru", "Войти", id="russian"),
        pytest.param("en-US,en;q=0.9,ru;q=0.8", "en", "Sign in", id="english"),
        pytest.param("de,fr;q=0.8", "en", "Sign in", id="default"),
    ],
)
def test_uses_browser_language(
    request_client: Callable[..., Client], url_signin: str, accept_language: str, language: str, heading: str,
) -> None:

    response = request_client().get(url_signin, headers={"Accept-Language": accept_language})

    assert response.status_code == 200
    assert response.headers["Content-Language"] == language
    content = response.content.decode()
    assert f"<html lang=\"{language}\"" in content
    assert f"<title>{heading} · deneg</title>" in content

def test_workspace_uses_localized_navigation_and_operation_form(
    request_client: Callable[..., Client], user: User, book: Book, rub: Currency, url_categories: str,
) -> None:
    client = request_client(user=user)

    english = client.get(url_categories, headers={"Accept-Language": "en"})
    russian = client.get(url_categories, headers={"Accept-Language": "ru-RU,ru;q=0.9"})

    assert english.status_code == russian.status_code == 200
    assert "aria-current=\"page\">Operations</a>" in english.content.decode()
    assert b"aria-label=\"Categories\"" in english.content
    content = russian.content.decode()
    assert "aria-current=\"page\">Операции</a>" in content
    assert "aria-label=\"Категории\"" in content
    assert "value=\"transfer\">Перевод</option>" in content
    assert "Новая операция" in content
