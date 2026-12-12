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

_ADMIN_SECRET = "TestOnly!Fieldstone87"
_INITIAL_SECRET = "TestOnly!Riverside93"
_INITIAL_USERNAME = "owner"

class _Terminal(StringIO):
    def isatty(self) -> bool:
        return True

@pytest.fixture
def credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DENEG_ADMIN_PASSWORD", _ADMIN_SECRET)
    monkeypatch.setenv("DENEG_INIT_USERNAME", _INITIAL_USERNAME)
    monkeypatch.setenv("DENEG_INIT_PASSWORD", _INITIAL_SECRET)

@pytest.mark.usefixtures("credentials")
def test_bootstrap_creates_the_book_currency_and_both_users_in_memory(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    output = StringIO()

    command_run("bootstrap", options={"verbosity": 0, "stdout": output})

    assert connection.vendor == "sqlite" and connection.is_in_memory_db()
    assert not list(tmp_path.iterdir())
    assert Book.objects.count() == 1
    assert Currency.objects.get(pk="RUB").minor_digits == 2
    admin = User.objects.get(username="admin")
    assert admin.is_active and admin.is_superuser
    assert admin.password != _ADMIN_SECRET and admin.check_password(_ADMIN_SECRET)
    user = User.objects.get(username=_INITIAL_USERNAME)
    assert user.is_active and not user.is_superuser
    assert user.password != _INITIAL_SECRET and user.check_password(_INITIAL_SECRET)
    assert _ADMIN_SECRET not in output.getvalue() and _INITIAL_SECRET not in output.getvalue()

@pytest.mark.usefixtures("credentials")
@pytest.mark.parametrize(("options", "code"), [
    pytest.param({}, "USD", id="configured-default"),
    pytest.param({"currency": " eur "}, "EUR", id="explicit-currency"),
])
def test_bootstrap_selects_the_currency(
    command_run: Callable[..., str | None], options: dict[str, str], code: str, settings: SettingsProxy,
) -> None:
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
    command_run: Callable[..., str | None], user_create: Callable[..., User],
) -> None:
    admin = user_create(superuser=True, attributes={"username": "admin", "password": _ADMIN_SECRET})
    user = user_create(attributes={"username": "existing", "password": _INITIAL_SECRET})
    admin.is_staff = False
    admin.save(update_fields=["is_staff"])
    user.is_staff = True
    user.save(update_fields=["is_staff"])
    admin_hash = admin.password
    user_hash = user.password
    output = StringIO()

    command_run("bootstrap", options={"username": user.username, "verbosity": 0, "stdout": output})

    admin.refresh_from_db()
    user.refresh_from_db()
    assert User.objects.count() == 2 and Book.objects.count() == 1
    assert admin.password == admin_hash and not admin.is_staff and admin.is_superuser
    assert user.password == user_hash and user.is_staff and not user.is_superuser
    assert "left unchanged" in output.getvalue()

@pytest.mark.usefixtures("credentials")
@pytest.mark.parametrize("variable", ["DENEG_ADMIN_PASSWORD", "DENEG_INIT_USERNAME", "DENEG_INIT_PASSWORD"])
def test_bootstrap_requires_credentials_when_there_is_no_terminal(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch, variable: str,
) -> None:
    monkeypatch.delenv(variable)
    monkeypatch.setattr(sys, "stdin", StringIO())

    with pytest.raises(CommandError, match=f"Set {variable}"):
        command_run("bootstrap", options={"verbosity": 0})

    assert not User.objects.exists()

@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("DENEG_ADMIN_PASSWORD", "DENEG_INIT_USERNAME", "DENEG_INIT_PASSWORD"):
        monkeypatch.delenv(variable, raising=False)

    monkeypatch.setattr(sys, "stdin", _Terminal())

@pytest.mark.usefixtures("terminal")
def test_bootstrap_prompts_for_admin_password_then_regular_username_and_password(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompts = []
    passwords = iter((_ADMIN_SECRET, _ADMIN_SECRET, _INITIAL_SECRET, _INITIAL_SECRET))

    def read_password(prompt: str) -> str:
        prompts.append(prompt)
        return next(passwords)

    def read_username(prompt: str) -> str:
        prompts.append(prompt)
        return _INITIAL_USERNAME

    monkeypatch.setattr("builtins.input", read_username)
    monkeypatch.setattr(bootstrap, "getpass", read_password)

    command_run("bootstrap", options={"verbosity": 0})

    assert prompts == [
        "Password for admin: ", "Repeat password for admin: ", "Username for the regular user: ",
        f"Password for {_INITIAL_USERNAME}: ", f"Repeat password for {_INITIAL_USERNAME}: ",
    ]

@pytest.mark.usefixtures("terminal")
def test_bootstrap_rejects_mismatched_terminal_passwords(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    passwords = iter((_ADMIN_SECRET, _ADMIN_SECRET, _INITIAL_SECRET, "TestOnly!NotTheSame93"))
    monkeypatch.setattr(bootstrap, "getpass", lambda prompt: next(passwords))

    with pytest.raises(CommandError, match="Enter matching, nonempty passwords"):
        command_run("bootstrap", options={"username": _INITIAL_USERNAME, "verbosity": 0})

    assert not User.objects.exists()

@pytest.mark.usefixtures("credentials")
def test_bootstrap_does_not_create_admin_when_the_regular_password_is_invalid(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DENEG_INIT_PASSWORD", "123")

    with pytest.raises(CommandError, match="password is too short"):
        command_run("bootstrap", options={"verbosity": 0})

    assert not User.objects.exists()

@pytest.mark.usefixtures("credentials")
def test_bootstrap_does_not_assign_admin_username_to_regular_user(command_run: Callable[..., str | None]) -> None:

    with pytest.raises(CommandError, match="admin is reserved"):
        command_run("bootstrap", options={"username": "admin", "verbosity": 0})

    assert not User.objects.exists()

@pytest.mark.usefixtures("credentials")
def test_bootstrap_does_not_promote_an_existing_user_named_admin(
    command_run: Callable[..., str | None], user_create: Callable[..., User],
) -> None:
    user = user_create(attributes={"username": "admin", "password": _INITIAL_SECRET})

    with pytest.raises(CommandError, match="admin already belongs to a non-administrator"):
        command_run("bootstrap", options={"verbosity": 0})

    user.refresh_from_db()
    assert not user.is_superuser
    assert User.objects.count() == 1

def test_bootstrap_does_not_choose_from_multiple_books(
    command_run: Callable[..., str | None],
) -> None:
    Book.objects.bulk_create([Book(name="First book"), Book(name="Second book")])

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
