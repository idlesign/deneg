import sys
from collections.abc import Callable
from io import StringIO
from pathlib import Path
from subprocess import run

import pytest
from django.core.management.base import CommandError
from django.db import connection
from pytest_djangoapp.fixtures.settings import SettingsProxy

from deneg import manage
from deneg.core.management.commands import bootstrap
from deneg.core.models import Book, Currency, User

_INITIAL_SECRET = "TestOnly!Riverside93"

class _Terminal(StringIO):
    def isatty(self) -> bool:
        return True

def test_bootstrap_creates_a_book_rubles_and_a_regular_user_in_memory(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DENEG_INIT_PASSWORD", _INITIAL_SECRET)
    output = StringIO()

    command_run("bootstrap", options={"verbosity": 0, "stdout": output})

    assert connection.vendor == "sqlite" and connection.is_in_memory_db()
    assert not list(tmp_path.iterdir())
    assert Book.objects.count() == 1
    assert Currency.objects.get(pk="RUB").minor_digits == 2
    user = User.objects.get(username="user")
    assert user.is_active and not user.is_staff and not user.is_superuser
    assert user.password != _INITIAL_SECRET and user.check_password(_INITIAL_SECRET)
    assert _INITIAL_SECRET not in output.getvalue()

@pytest.mark.parametrize(("options", "code"), [
    pytest.param({}, "USD", id="configured-default"),
    pytest.param({"currency": " eur "}, "EUR", id="explicit-currency"),
])
def test_bootstrap_selects_the_currency(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch, options: dict[str, str],
    code: str, settings: SettingsProxy,
) -> None:
    monkeypatch.setenv("DENEG_INIT_PASSWORD", _INITIAL_SECRET)
    settings.DEFAULT_CURRENCY = "USD"

    command_run("bootstrap", options={"verbosity": 0, **options})

    assert list(Currency.objects.values_list("code", flat=True)) == [code]

def test_bootstrap_rejects_an_invalid_currency_before_creating_records(command_run: Callable[..., str | None]) -> None:

    with pytest.raises(CommandError, match="Use a three-letter currency code"):
        command_run("bootstrap", options={"currency": "EURO", "verbosity": 0})

    assert not Book.objects.exists()
    assert not Currency.objects.exists()
    assert not User.objects.exists()

def test_repeated_bootstrap_leaves_existing_password_and_privileges_unchanged(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch, user_create: Callable[..., User],
) -> None:
    user = user_create(superuser=True, attributes={"username": "existing", "password": _INITIAL_SECRET})
    password_hash = user.password
    monkeypatch.setenv("DENEG_INIT_PASSWORD", "TestOnly!AReplacement982")
    output = StringIO()

    command_run("bootstrap", options={"username": user.username, "verbosity": 0, "stdout": output})
    monkeypatch.delenv("DENEG_INIT_PASSWORD")
    command_run("bootstrap", options={"username": user.username, "verbosity": 0, "stdout": output})

    user.refresh_from_db()
    assert User.objects.count() == Book.objects.count() == 1
    assert user.password == password_hash and user.is_staff and user.is_superuser
    assert "left unchanged" in output.getvalue()

def test_bootstrap_requires_a_password_when_there_is_no_terminal(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DENEG_INIT_PASSWORD", raising=False)
    monkeypatch.setattr(sys, "stdin", StringIO())

    with pytest.raises(CommandError, match="Set DENEG_INIT_PASSWORD or run deneg-bootstrap in an interactive terminal"):
        command_run("bootstrap", options={"verbosity": 0})

    assert not User.objects.exists()

def test_bootstrap_uses_the_confirmed_terminal_password(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DENEG_INIT_PASSWORD", raising=False)
    monkeypatch.setattr(sys, "stdin", _Terminal())
    prompts = []

    def read_password(prompt: str) -> str:
        prompts.append(prompt)
        return _INITIAL_SECRET

    monkeypatch.setattr(bootstrap, "getpass", read_password)

    command_run("bootstrap", options={"username": "chosen", "verbosity": 0})

    assert len(prompts) == 2
    assert User.objects.get(username="chosen").check_password(_INITIAL_SECRET)

def test_bootstrap_rejects_mismatched_terminal_passwords(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DENEG_INIT_PASSWORD", raising=False)
    monkeypatch.setattr(sys, "stdin", _Terminal())
    passwords = iter((_INITIAL_SECRET, "TestOnly!NotTheSame93"))
    monkeypatch.setattr(bootstrap, "getpass", lambda prompt: next(passwords))

    with pytest.raises(CommandError, match="Enter matching, nonempty passwords"):
        command_run("bootstrap", options={"verbosity": 0})

    assert not User.objects.exists()

def test_bootstrap_does_not_choose_from_multiple_books(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    Book.objects.bulk_create([Book(name="First book"), Book(name="Second book")])
    monkeypatch.setenv("DENEG_INIT_PASSWORD", _INITIAL_SECRET)

    with pytest.raises(CommandError, match="Several books exist"):
        command_run("bootstrap", options={"verbosity": 0})

    assert Book.objects.count() == 2
    assert not User.objects.exists()

def test_direct_manage_exposes_bootstrap_from_another_directory(tmp_path: Path) -> None:
    result = run(
        [sys.executable, manage.__file__, "bootstrap", "--help"],
        cwd=tmp_path, env={"PYTHON_ENV": "testing"}, capture_output=True, text=True, timeout=10, check=True,
    )

    assert "Apply migrations and create the initial book" in result.stdout
    assert "--currency" in result.stdout
    assert not list(tmp_path.iterdir())
