from pathlib import Path

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import connection, transaction

from ..models import Book, Currency, User

class LedgerInitialization:
    """Prepare the database and create first-use ledger records."""

    ADMIN_USERNAME = "admin"

    def __init__(self, *, currency_code: str) -> None:
        currency_code = currency_code.strip()

        if len(currency_code) != 3 or not (currency_code.isalpha() and currency_code.isascii()):
            raise ValidationError("Use a three-letter currency code, for example RUB.")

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

    @staticmethod
    def should_initialize() -> bool:
        """Only provision accounts in a ledger without users."""

        if User.objects.filter(is_superuser=True).exists():
            return False

        if User.objects.exists():
            raise ValidationError("The database contains users but no superuser.")

        return True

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

    def needs_admin(self) -> bool:
        """Check whether the administrator needs to be created."""
        admin = User.objects.filter(username=self.ADMIN_USERNAME).first()

        if admin is not None and not admin.is_superuser:
            raise ValidationError("The username admin already belongs to a non-administrator.")

        return admin is None

    def prepare_user(self, username: str) -> User:
        """Return the existing regular user or validate their chosen username."""
        username = User.normalize_username(username.strip())

        if not username:
            raise ValidationError("Enter a nonempty username for the regular user.")

        if username.casefold() == self.ADMIN_USERNAME:
            raise ValidationError("The username admin is reserved for the administrator.")

        user = User(username=username)
        user.clean_fields(exclude=["password"])
        existing = User.objects.filter(username=username).first()

        if existing is not None and existing.is_superuser:
            raise ValidationError("Choose a username for a regular user, not an administrator.")

        return existing if existing is not None else user

    @transaction.atomic
    def create_users(self, *, admin_password: str | None, user: User, user_password: str | None) -> None:
        """Create missing accounts together without changing existing credentials."""

        if admin_password is not None:
            validate_password(admin_password, User(username=self.ADMIN_USERNAME))
            User.objects.create_superuser(username=self.ADMIN_USERNAME, password=admin_password)

        if user_password is not None:
            validate_password(user_password, user)
            User.objects.create_user(username=user.username, password=user_password)
