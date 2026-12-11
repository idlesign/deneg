from django.db import models

from .timestamped import TimestampedModel

class Book(TimestampedModel):
    """Separate the chart of accounts and journal from other books."""

    name = models.CharField(max_length=120)

    def __str__(self) -> str:
        return self.name

    def is_empty(self) -> bool:
        """Return whether the ledger has no accounts, categories or operations."""
        return not (self.accounts.exists() or self.categories.exists() or self.operations.exists())
