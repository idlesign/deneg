from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import connection, models, transaction
from django.utils.translation import gettext_lazy as _

from .book import Book
from .timestamped import TimestampedModel

class Currency(TimestampedModel):
    """Describe the precision of the amounts booked in a currency."""

    code = models.CharField(max_length=3, primary_key=True)
    minor_digits = models.PositiveSmallIntegerField(default=2, validators=[MaxValueValidator(6)])

    def __str__(self) -> str:
        return self.code

    @transaction.atomic
    def set_minor_digits(self, digits: int) -> None:
        """Change precision without changing the value of any recorded amount."""
        self._meta.get_field("minor_digits").run_validators(digits)
        # Journal writes and imports lock their book before touching amounts.
        list(Book.objects.order_by("pk").select_for_update().values_list("pk", flat=True))
        stored = type(self).objects.select_for_update().get(pk=self.pk)
        change = digits - stored.minor_digits

        if change:
            factor = 10 ** abs(change)
            operations = stored.operation_set.all()
            amount = models.F("amount_minor")

            if change > 0:
                field_type = operations.model._meta.get_field("amount_minor").get_internal_type()
                maximum = connection.ops.integer_field_range(field_type)[1]

                if operations.filter(amount_minor__gt=maximum // factor).exists():
                    raise ValidationError(_("Some amounts are too large for this precision."))

                operations.update(amount_minor=amount * factor)

            else:

                if operations.alias(remainder=amount % factor).exclude(remainder=0).exists():
                    raise ValidationError(_("Existing amounts cannot be represented without rounding."))

                operations.update(amount_minor=amount / factor)

            stored.minor_digits = digits
            stored.save(update_fields=["minor_digits"])

        self.minor_digits = digits
