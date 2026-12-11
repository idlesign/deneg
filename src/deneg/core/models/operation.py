from collections.abc import Iterable

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from .timestamped import TimestampedModel
from .account import Account
from .book import Book
from .category import Category
from .currency import Currency

class OperationKind(models.IntegerChoices):
    INCOME = 1, _("Income")
    EXPENSE = 2, _("Expense")
    TRANSFER = 3, _("Transfer")
    OPENING = 4, _("Opening balance")

class Operation(TimestampedModel):
    """Keep the amount and both sides of an operation in one row."""

    Kind = OperationKind

    _OUTFLOW_KINDS = (Kind.EXPENSE, Kind.TRANSFER)

    book = models.ForeignKey(Book, related_name="operations", on_delete=models.PROTECT)
    kind = models.PositiveSmallIntegerField(choices=Kind)
    account = models.ForeignKey(Account, related_name="operations", on_delete=models.PROTECT, null=True, blank=True)
    target_account = models.ForeignKey(
        Account, related_name="incoming_operations", on_delete=models.PROTECT, null=True, blank=True,
    )
    category = models.ForeignKey(Category, related_name="operations", on_delete=models.PROTECT, null=True, blank=True)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    posted_on = models.DateField()
    description = models.TextField(blank=True)
    description_key = models.TextField(blank=True, default="", editable=False)
    amount_minor = models.PositiveBigIntegerField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="operations", on_delete=models.PROTECT)
    is_reversed = models.BooleanField(default=False, editable=False)

    class Meta:
        indexes = [
            models.Index(fields=["book", "-created_at", "-id"], name="core_recent_book"),
            models.Index(fields=["book", "-posted_on", "-created_at"], name="core_dated_book"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    # The source can omit a side when a refund is already netted to zero.
                    (
                        Q(kind__in=[OperationKind.INCOME.value, OperationKind.EXPENSE.value], target_account__isnull=True)
                        & (Q(account__isnull=False, category__isnull=False) | Q(amount_minor=0, is_reversed=True))
                    )
                    | (
                        Q(account__isnull=False, category__isnull=True)
                        & (
                            Q(kind=OperationKind.TRANSFER.value, target_account__isnull=False, is_reversed=False)
                            | Q(kind=OperationKind.OPENING.value, target_account__isnull=True)
                        )
                    )
                ),
                name="core_operation_sides",
            ),
            models.CheckConstraint(
                condition=Q(target_account__isnull=True) | (
                    Q(account__isnull=False) & ~Q(account=F("target_account"))
                ),
                name="core_distinct_operation_accounts",
            ),
        ]

    def __str__(self) -> str:

        if self.description:
            return self.description

        return f"{self.posted_on} · {self.get_kind_display()}"

    @property
    def has_category(self) -> bool:
        """Return whether the operation kind requires a category."""
        return self.kind in (self.Kind.INCOME, self.Kind.EXPENSE)

    @property
    def is_transfer(self) -> bool:
        """Return whether the movement is between two accounts."""
        return self.kind == self.Kind.TRANSFER

    @property
    def is_editable(self) -> bool:
        """Check that all required accounts and categories are present and available."""
        return (
            self.account is not None and self.account.is_active
            and (self.target_account is None or self.target_account.is_active)
            and (not self.has_category or (self.category is not None and self.category.accepts_operations))
        )

    @property
    def can_save_as_new(self) -> bool:
        """Allow copying regular editable operations, not reversals or opening balances."""
        return (
            self.kind in (self.Kind.INCOME, self.Kind.EXPENSE, self.Kind.TRANSFER)
            and not self.is_reversed and self.is_editable
        )

    @property
    def account_amount_minor(self) -> int:
        """Return the signed change on the main account."""
        is_outflow = self.kind in self._OUTFLOW_KINDS
        return -self.amount_minor if is_outflow != self.is_reversed else self.amount_minor

    @classmethod
    def get_amount_expression(cls, *, account_side: bool = False) -> models.Case:
        """Return the signed turnover, or its effect on the main account."""
        amount = models.Case(
            models.When(is_reversed=True, then=-F("amount_minor")),
            default=F("amount_minor"), output_field=models.BigIntegerField(),
        )

        if account_side:
            return models.Case(
                models.When(kind__in=cls._OUTFLOW_KINDS, then=-amount),
                default=amount, output_field=models.BigIntegerField(),
            )

        return amount

    @staticmethod
    def normalize_description(description: str) -> str:
        """Provide case-insensitive lookup on both PostgreSQL and SQLite."""
        return " ".join(description.casefold().split())

    @classmethod
    def validate_amount(cls, amount_minor: int) -> None:
        """Check that the amount is an integer accepted by the database field."""

        if type(amount_minor) is not int:
            raise ValidationError(_("Enter a whole amount in minor currency units."))

        cls._meta.get_field("amount_minor").run_validators(amount_minor)

    def save(
        self, *, force_insert: bool | tuple[type[models.Model], ...] = False, force_update: bool = False,
        using: str | None = None, update_fields: Iterable[str] | None = None,
    ) -> None:
        """Refresh the searchable description on a single-row write."""
        fields = None if update_fields is None else set(update_fields)

        if fields is None or "description" in fields:
            self.description_key = self.normalize_description(self.description)

            if fields is not None:
                fields.add("description_key")

        super().save(force_insert=force_insert, force_update=force_update, using=using, update_fields=fields)
