from django.contrib.auth.models import AbstractUser

from .timestamped import TimestampedModel

class User(AbstractUser, TimestampedModel):
    """An account provisioned by an administrator."""
