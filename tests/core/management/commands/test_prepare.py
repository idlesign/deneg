from collections.abc import Callable
from pathlib import Path

import pytest
from django.core.management.base import CommandError
from django.test import override_settings

from deneg.core.models import Book, Currency, User

def test_prepare_collects_static_files_on_install_and_update(
    command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    static_root = tmp_path / "staticfiles"
    stylesheet = static_root / "deneg/app.css"

    with override_settings(STATIC_ROOT=static_root):

        with monkeypatch.context() as environment:
            environment.setenv("DENEG_ADMIN_PASSWORD", "TestOnly!Fieldstone87")
            environment.setenv("DENEG_INIT_USERNAME", "owner")
            environment.setenv("DENEG_INIT_PASSWORD", "TestOnly!Riverside93")
            command_run("prepare", options={"bootstrap": True, "verbosity": 0})

        assert set(User.objects.values_list("username", flat=True)) == {"admin", "owner"}
        assert stylesheet.is_file()
        stylesheet.unlink()

        command_run("prepare", options={"verbosity": 0})

        assert stylesheet.is_file()
        assert User.objects.count() == 2

def test_prepare_preserves_restored_ledger(command_run: Callable[..., str | None], tmp_path: Path) -> None:
    owner = User.objects.create_superuser(username="owner", password="Restored!Owner27")
    Book.objects.create(name="Personal")
    Book.objects.create(name="Work")
    static_root = tmp_path / "staticfiles"

    with override_settings(STATIC_ROOT=static_root):
        command_run("prepare", options={"bootstrap": True, "verbosity": 0})

    assert User.objects.get().password == owner.password
    assert set(Book.objects.values_list("name", flat=True)) == {"Personal", "Work"}
    assert not Currency.objects.exists()
    assert (static_root / "deneg/app.css").is_file()

def test_prepare_refuses_to_provision_admin_in_existing_ledger(command_run: Callable[..., str | None]) -> None:
    User.objects.create_user(username="owner")

    with pytest.raises(CommandError, match="users but no superuser"):
        command_run("prepare", options={"bootstrap": True, "verbosity": 0})

    assert not User.objects.get().is_superuser
    assert not Book.objects.exists()
