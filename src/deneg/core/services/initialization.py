from pathlib import Path

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import connection, transaction

from ..models import Book, Currency, User

class LedgerInitialization:
    """Prepare the database and create first-use ledger records."""

    def __init__(self, *, username: str, currency_code: str) -> None:
        currency_code = currency_code.strip()

        if len(currency_code) != 3 or not (currency_code.isalpha() and currency_code.isascii()):
            raise ValidationError("Use a three-letter currency code, for example RUB.")

        self._user = User(username=User.normalize_username(username))
        self._user.clean_fields(exclude=["password"])
        self._currency_code = currency_code.upper()

    @staticmethod
    def prepare_storage() -> None:
        """Create the configured SQLite directory if this database needs one."""

        if connection.vendor != "sqlite" or connection.is_in_memory_db():
            return

        directory = Path(connection.settings_dict["NAME"]).parent

        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)

        except OSError as error:
            raise ValidationError("Could not create the SQLite database directory.") from error

    @transaction.atomic
    def ensure_defaults(self) -> None:
        """Create the book and configured currency if they do not exist."""

        try:
            Book.objects.get()

        except Book.DoesNotExist:
            Book.objects.create(name="Default")

        except Book.MultipleObjectsReturned as error:
            raise ValidationError("Several books exist. Initialization requires a single book.") from error

        Currency.objects.get_or_create(code=self._currency_code)

    def has_user(self) -> bool:
        """Check whether the chosen username already exists."""
        return User.objects.filter(username=self._user.username).exists()

    def create_user(self, *, password: str) -> None:
        """Validate the password and create a regular user."""
        validate_password(password, self._user)
        User.objects.create_user(username=self._user.username, password=password)
