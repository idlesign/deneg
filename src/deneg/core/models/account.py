from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from .timestamped import TimestampedModel
from .book import Book
from .currency import Currency

class Account(TimestampedModel):
    """Represent a monetary account in the book."""

    class Status(models.TextChoices):
        ACTIVE = "active", _("Active")
        ARCHIVED = "archived", _("Archived")

    book = models.ForeignKey(Book, related_name="accounts", on_delete=models.PROTECT)
    name = models.CharField(_("Name"), max_length=255)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    status = models.CharField(_("Status"), max_length=8, choices=Status, default=Status.ACTIVE)
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, through="AccountUser", related_name="accounts")

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self) -> str:
        return self.name

    @property
    def is_active(self) -> bool:
        """Return whether the account is available for recording operations."""
        return self.status == self.Status.ACTIVE

    def has_operations(self) -> bool:
        """Return whether any operation uses this account on either side."""
        return self.operations.exists() or self.incoming_operations.exists()

class AccountUser(TimestampedModel):
    """Link a monetary account to a user for grouping and suggestions, not access control."""

    account = models.ForeignKey(Account, related_name="user_links", on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="account_links", on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "user"], name="core_account_user_unique"),
        ]
