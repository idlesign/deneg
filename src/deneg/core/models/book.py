from django.db import models

from .timestamped import TimestampedModel

class Book(TimestampedModel):
    """Separate the chart of accounts and journal from other books."""

    name = models.CharField(max_length=120)

    def __str__(self) -> str:
        return self.name
