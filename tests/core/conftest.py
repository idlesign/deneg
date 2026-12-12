from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

@pytest.fixture
def gnucash_xml() -> bytes:
    return (Path(__file__).parent / "imports" / "datafixtures" / "gnucash.xml").read_bytes()

@pytest.fixture
def run_backup_job(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], None]]:
    pending: list[Callable[[], None]] = []

    def defer(*, target: Callable[..., None], args: tuple[object, ...], **options: object) -> SimpleNamespace:
        return SimpleNamespace(start=lambda: pending.append(partial(target, *args)))

    def run_next() -> None:
        pending.pop(0)()

    monkeypatch.setattr("deneg.core.services.backups.Thread", defer)

    try:
        yield run_next

    finally:

        for job in pending:
            job()
