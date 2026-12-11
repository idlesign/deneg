from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils.translation import gettext_lazy as _

from .timestamped import TimestampedModel

class Book(TimestampedModel):
    """Separate the chart of accounts and journal from other books."""

    name = models.CharField(max_length=120)

    def __str__(self) -> str:
        return self.name

    def is_empty(self) -> bool:
        """Return whether the ledger has no accounts, categories or operations."""
        return not (self.accounts.exists() or self.categories.exists() or self.operations.exists())

    def require_exists(self, *, for_update: bool = False) -> None:
        """Check that the book exists and optionally lock it for a ledger write."""
        books = type(self).objects.all()

        if for_update:
            # All ledger writers lock the same row. SQLite reserves the writer at BEGIN IMMEDIATE.
            books = books.select_for_update()

        if self.pk is None or not books.filter(pk=self.pk).exists():
            raise ValidationError(_("Choose an existing book."))

    @transaction.atomic
    def clear(self) -> None:
        """Remove the ledger contents without deleting the book or shared data."""
        self.require_exists(for_update=True)
        self.operations.all().delete()
        # Drop only this book's parent links so PROTECT does not block the tree deletion.
        self.categories.filter(parent__isnull=False).update(parent=None)
        self.categories.all().delete()
        self.accounts.all().delete()
