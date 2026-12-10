from collections.abc import Iterable
from typing import Any

from django.db import models
from django.utils import timezone

class TimestampedModel(models.Model):
    """Record creation and modification times while allowing historical timestamps on import."""

    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        abstract = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Use a single timestamp for newly constructed rows by default."""

        # Django loads positional values from the database, including deferred fields.
        if not args:
            created_at = kwargs.setdefault("created_at", timezone.now())
            kwargs.setdefault("updated_at", created_at)

        super().__init__(*args, **kwargs)

    def save(
        self, *, force_insert: bool | tuple[type[models.Model], ...] = False, force_update: bool = False,
        using: str | None = None, update_fields: Iterable[str] | None = None,
    ) -> None:
        """Advance the modification time on a real update without overriding imported dates."""
        fields = None if update_fields is None else set(update_fields)

        if not self._state.adding and (fields is None or fields):
            self.updated_at = timezone.now()

            if fields is not None:
                fields.add("updated_at")

        super().save(force_insert=force_insert, force_update=force_update, using=using, update_fields=fields)
