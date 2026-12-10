from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from .timestamped import TimestampedModel
from .book import Book

class CategoryKind(models.IntegerChoices):
    INCOME = 1, _("Income")
    EXPENSE = 2, _("Expense")

class Category(TimestampedModel):
    """Classify income or expenses in one book's category tree."""

    Kind = CategoryKind

    book = models.ForeignKey(Book, related_name="categories", on_delete=models.PROTECT)
    name = models.CharField(_("Name"), max_length=255)
    kind = models.PositiveSmallIntegerField(_("Kind"), choices=Kind)
    parent = models.ForeignKey("self", related_name="children", on_delete=models.PROTECT, null=True, blank=True)
    accepts_operations = models.BooleanField(_("Accepts operations"), default=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("Category")
        verbose_name_plural = _("Categories")
        constraints = [
            models.CheckConstraint(condition=Q(kind__in=CategoryKind.values), name="core_category_kind"),
            models.CheckConstraint(condition=~Q(parent=F("pk")), name="core_category_not_own_parent"),
        ]

    def __str__(self) -> str:
        return self.name
