from django.core.validators import MaxValueValidator
from django.db import models

from .timestamped import TimestampedModel

class Currency(TimestampedModel):
    """Describe the precision of the amounts booked in a currency."""

    code = models.CharField(max_length=3, primary_key=True)
    minor_digits = models.PositiveSmallIntegerField(default=2, validators=[MaxValueValidator(6)])

    def __str__(self) -> str:
        return self.code
