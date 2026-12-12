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
        pytest.param("de-DE,de;q=0.9", "de", "Anmelden", id="german"),
        pytest.param("es-MX,es;q=0.9", "es", "Iniciar sesión", id="spanish"),
        pytest.param("fr-CA,fr;q=0.9", "fr", "Se connecter", id="french"),
        pytest.param("zh-CN,zh;q=0.9", "zh-hans", "登录", id="simplified-chinese"),
        pytest.param("hi-IN,hi;q=0.9", "hi", "साइन इन करें", id="hindi"),
        pytest.param("it,ja;q=0.8", "en", "Sign in", id="default"),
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

@pytest.mark.parametrize(("language", "operations", "categories", "transfer", "heading"), [
    pytest.param("en", "Operations", "Categories", "Transfer", "New operation", id="english"),
    pytest.param("ru", "Операции", "Категории", "Перевод", "Новая операция", id="russian"),
    pytest.param("de", "Buchungen", "Kategorien", "Umbuchung", "Neue Buchung", id="german"),
    pytest.param("es", "Operaciones", "Categorías", "Transferencia", "Nueva operación", id="spanish"),
    pytest.param("fr", "Opérations", "Catégories", "Virement", "Nouvelle opération", id="french"),
    pytest.param("zh-hans", "交易", "分类", "转账", "新建交易", id="simplified-chinese"),
    pytest.param("hi", "लेन-देन", "श्रेणियाँ", "अंतरण", "नया लेन-देन", id="hindi"),
])
def test_workspace_uses_localized_navigation_and_operation_form(
    request_client: Callable[..., Client], user: User, book: Book, rub: Currency, url_categories: str,
    language: str, operations: str, categories: str, transfer: str, heading: str,
) -> None:
    client = request_client(user=user)

    response = client.get(url_categories, headers={"Accept-Language": language})

    assert response.status_code == 200
    assert response.headers["Content-Language"] == language
    content = response.content.decode()
    assert f"aria-current=\"page\">{operations}</a>" in content
    assert f"aria-label=\"{categories}\"" in content
    assert f"value=\"transfer\">{transfer}</option>" in content
    assert heading in content
