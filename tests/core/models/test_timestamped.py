from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from deneg.core.models import Book, Operation

if TYPE_CHECKING:
    from time_machine import TimeMachineFixture

    from deneg.core.models import Currency, User

def test_timestamp_tracks_updates_without_persisting_an_empty_update(time_machine: TimeMachineFixture) -> None:
    created_at = datetime(2026, 12, 9, 8, tzinfo=UTC)
    time_machine.move_to(created_at, tick=False)
    book = Book.objects.create(name="Original")
    assert book.created_at == book.updated_at == created_at
    modified_at = created_at + timedelta(minutes=1)
    time_machine.move_to(modified_at, tick=False)
    book.name = "Updated"
    book.created_at = created_at - timedelta(days=1)

    book.save(update_fields=iter(("name",)))

    stored = Book.objects.get(pk=book.pk)
    assert (stored.name, stored.created_at) == ("Updated", created_at)
    assert book.updated_at == stored.updated_at == modified_at

    time_machine.move_to(modified_at + timedelta(minutes=1), tick=False)
    book.name = "Also not saved"
    book.save(update_fields=iter(()))

    stored.refresh_from_db()
    assert (stored.name, stored.created_at, stored.updated_at) == ("Updated", created_at, modified_at)
    assert book.updated_at == modified_at

def test_explicit_creation_timestamps_are_kept_in_single_and_bulk_inserts(book: Book, rub: Currency, user: User) -> None:
    created_at = datetime(2014, 2, 1, 9, tzinfo=UTC)
    updated_at = datetime(2015, 3, 10, 7, tzinfo=UTC)
    fields = {
        "book": book,
        "currency": rub,
        "kind": Operation.Kind.EXPENSE,
        "is_reversed": True,
        "posted_on": date(2014, 2, 1),
        "created_by": user,
        "created_at": created_at,
        "updated_at": updated_at,
        "amount_minor": 0,
    }

    single = Operation.objects.create(**fields, description="Single imported operation")
    bulk, = Operation.objects.bulk_create([Operation(**fields, description="Bulk imported operation")])

    timestamps = Operation.objects.filter(pk__in=[single.pk, bulk.pk]).values_list("created_at", "updated_at")
    assert list(timestamps) == [(created_at, updated_at), (created_at, updated_at)]
