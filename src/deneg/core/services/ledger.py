from collections.abc import Iterable
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.utils.translation import gettext_lazy as _

from ..models import Account, Book, Category, Currency, Operation, User

_CATEGORY_KINDS = (Category.Kind.INCOME, Category.Kind.EXPENSE)

class ChartOfAccounts:
    """Manage the accounts and categories of each book."""

    @classmethod
    @transaction.atomic
    def save_account(
        cls,
        *,
        book: Book,
        name: str,
        currency: Currency,
        users: Iterable[User],
        account: Account | None = None,
        status: str | None = None,
    ) -> Account:
        """Save a monetary account and its grouping links together."""
        book.require_exists(for_update=True)
        user_ids = cls._check_user_ids(users)
        stored = Account(book=book) if account is None else cls.get_account(book, account)

        if stored.pk and stored.currency_id != currency.pk and stored.has_operations():
            raise ValidationError(_("The currency cannot change once an account has operations."))

        stored.name = name.strip()
        stored.currency = currency

        if status is not None:
            stored.status = status

        stored.full_clean()
        stored.save()
        stored.users.set(user_ids)
        return stored

    @classmethod
    @transaction.atomic
    def save_category(
        cls,
        *,
        book: Book,
        name: str,
        kind: int,
        parent: Category | None = None,
        category: Category | None = None,
        accepts_operations: bool | None = None,
        user: User | None = None,
    ) -> Category:
        """Save a category and its optional user link without breaking the tree."""
        book.require_exists(for_update=True)

        if not isinstance(kind, int) or isinstance(kind, bool) or kind not in _CATEGORY_KINDS:
            raise ValidationError(_("Choose an income or expense category."))

        stored = Category(book=book, kind=kind) if category is None else cls.get_category(book, category)

        if stored.kind != kind:
            raise ValidationError(_("The category kind cannot change."))

        if parent is not None:
            parent = cls.get_category(book, parent)
            cls._check_ancestors(book, kind, parent, stored)

        stored.name = name.strip()
        stored.parent = parent
        stored.user = user

        if accepts_operations is not None:
            stored.accepts_operations = accepts_operations

        stored.full_clean()
        stored.save()
        return stored

    @classmethod
    @transaction.atomic
    def delete_category(cls, *, book: Book, category: Category) -> None:
        """Delete a category only if no operation or child keeps it in use."""
        book.require_exists(for_update=True)
        stored = cls.get_category(book, category)
        error_message = _("Only categories without operations or subcategories can be deleted.")

        # Reject dependencies without loading the protected rows into Django's deletion collector.
        if not stored.is_empty():
            raise ValidationError(error_message)

        try:
            stored.delete()

        except ProtectedError as error:
            raise ValidationError(error_message) from error

    @staticmethod
    def get_account(book: Book, account: Account | None) -> Account:
        """Find an account in the requested book."""

        if not isinstance(account, Account) or account.pk is None:
            raise ValidationError(_("Choose an account."))

        if (stored := Account.objects.filter(book=book, pk=account.pk).select_related("currency").first()) is None:
            raise ValidationError(_("The account is not in this book."))

        return stored

    @staticmethod
    def get_category(book: Book, category: Category | None) -> Category:
        """Find a category in the requested book."""

        if not isinstance(category, Category) or category.pk is None:
            raise ValidationError(_("Choose an income or expense category."))

        if (stored := Category.objects.filter(book=book, pk=category.pk).first()) is None:
            raise ValidationError(_("The category is not in this book."))

        return stored

    @staticmethod
    def _check_user_ids(users: Iterable[User]) -> set[int]:
        user_ids = {user.pk for user in users}
        existing_ids = set(User.objects.filter(pk__in=user_ids).values_list("pk", flat=True))

        if user_ids != existing_ids:
            raise ValidationError(_("Choose existing users."))

        return existing_ids

    @staticmethod
    def _check_ancestors(book: Book, kind: int, parent: Category, stored: Category) -> None:
        current: Category | None = parent
        seen = {stored.pk}

        while current is not None:

            if current.book_id != book.pk or current.kind != kind:
                raise ValidationError(_("Choose a parent category of the same kind in this book."))

            if current.pk in seen:
                raise ValidationError(_("A category cannot be its own ancestor."))

            seen.add(current.pk)
            current = current.parent

class Journal:
    """Create, correct, and delete balanced operations."""

    @classmethod
    @transaction.atomic
    def create_operation(
        cls,
        *,
        book: Book,
        actor: User,
        kind: int,
        posted_on: date,
        description: str,
        amount_minor: int,
        account: Account,
        category: Category | None = None,
        target_account: Account | None = None,
    ) -> Operation:
        """Validate both sides before inserting the operation."""
        book.require_exists(for_update=True)
        cls._check_details(kind, amount_minor, creating=True)
        account = cls._get_current_account(book, account)

        if actor.pk is None or not User.objects.filter(pk=actor.pk).exists():
            raise ValidationError(_("Choose an existing author."))

        category, target_account = cls._get_counterpart(book, kind, account, category, target_account)
        return Operation.objects.create(
            book=book,
            kind=kind,
            account=account,
            category=category,
            target_account=target_account,
            currency_id=account.currency_id,
            posted_on=posted_on,
            created_by=actor,
            description=description,
            amount_minor=amount_minor,
        )

    @classmethod
    @transaction.atomic
    def update_operation(
        cls,
        *,
        book: Book,
        operation: Operation,
        kind: int,
        posted_on: date,
        description: str,
        amount_minor: int,
        account: Account,
        category: Category | None = None,
        target_account: Account | None = None,
    ) -> Operation:
        """Update both sides without changing the author or creation time."""
        book.require_exists(for_update=True)
        cls._check_details(kind, amount_minor, creating=False)
        stored = cls._get_operation(book, operation, require_editable=True)
        account = cls._get_current_account(book, account)

        if stored.currency_id != account.currency_id:
            raise ValidationError(_("The currency of an existing operation cannot change."))

        category, target_account = cls._get_counterpart(book, kind, account, category, target_account)
        category_id = category.pk if category is not None else None
        target_account_id = target_account.pk if target_account is not None else None

        if not amount_minor and (kind, account.pk, category_id, target_account_id) != (
            stored.kind, stored.account_id, stored.category_id, stored.target_account_id,
        ):
            raise ValidationError(_("Keep the existing accounts and category for a zero amount."))

        stored.is_reversed = stored.is_reversed and kind == stored.kind
        stored.kind = kind
        stored.account = account
        stored.category = category
        stored.target_account = target_account
        stored.amount_minor = amount_minor
        stored.posted_on = posted_on
        stored.description = description
        stored.save(update_fields=[
            "kind", "account", "category", "target_account", "amount_minor", "posted_on", "description", "is_reversed",
        ])
        return stored

    @classmethod
    @transaction.atomic
    def update_description(cls, *, book: Book, operation: Operation, description: str) -> None:
        """Correct just the description of an editable operation."""
        book.require_exists(for_update=True)
        stored = cls._get_operation(book, operation, require_editable=True)

        if stored.description != description:
            stored.description = description
            stored.save(update_fields=["description"])

    @classmethod
    @transaction.atomic
    def delete_operation(cls, *, book: Book, operation: Operation) -> None:
        """Remove the entire operation from the book."""
        book.require_exists(for_update=True)
        cls._get_operation(book, operation).delete()

    @staticmethod
    def _get_current_account(book: Book, account: Account) -> Account:
        stored = ChartOfAccounts.get_account(book, account)

        if stored.currency_id != account.currency_id:
            raise ValidationError({"amount": _("The account currency has changed. Check the amount and try again.")})

        if stored.currency.minor_digits != account.currency.minor_digits:
            raise ValidationError({"amount": _("The currency precision has changed. Check the amount and try again.")})

        return stored

    @staticmethod
    def _get_operation(book: Book, operation: Operation, *, require_editable: bool = False) -> Operation:
        operations = book.operations.all()

        if require_editable:
            operations = operations.select_related("account", "target_account", "category")

        if operation.pk is None or (stored := operations.filter(pk=operation.pk).first()) is None:
            raise ValidationError(_("The operation is not in this book."))

        if require_editable and not stored.is_editable:
            raise ValidationError(_("Editing is unavailable: a required account or category is missing or unavailable."))

        return stored

    @staticmethod
    def _check_details(kind: int, amount_minor: int, *, creating: bool) -> None:

        if kind not in Operation.Kind.values:
            raise ValidationError(_("Choose a supported kind of operation."))

        try:
            Operation.validate_amount(amount_minor)

        except ValidationError as error:
            raise ValidationError({"amount": error}) from error

        if creating and amount_minor == 0:
            raise ValidationError({"amount": _("The amount must be positive for a new operation.")})

    @staticmethod
    def _get_counterpart(
        book: Book,
        kind: int,
        account: Account,
        category: Category | None,
        target_account: Account | None,
    ) -> tuple[Category | None, Account | None]:

        if not account.is_active:
            raise ValidationError(_("Choose an active account."))

        if kind != Operation.Kind.TRANSFER and target_account is not None:
            raise ValidationError(_("Only transfers can have a destination account."))

        if kind in (Operation.Kind.INCOME, Operation.Kind.EXPENSE):

            if category is None:
                raise ValidationError(_("Choose a category for an income or expense."))

            category = ChartOfAccounts.get_category(book, category)

            if category.kind != kind:
                raise ValidationError(_("The category must match the kind of operation."))

            if not category.accepts_operations:
                raise ValidationError(_("This category does not accept operations."))

            return category, None

        if category is not None:
            raise ValidationError(_("This kind of operation cannot have a category."))

        if kind == Operation.Kind.TRANSFER:
            target = ChartOfAccounts.get_account(book, target_account)

            if not target.is_active:
                raise ValidationError(_("Choose an active account."))

            if target.pk == account.pk:
                raise ValidationError(_("Choose distinct accounts for the transfer."))

            if target.currency_id != account.currency_id:
                raise ValidationError(_("Transfer accounts must have the same currency."))

            return None, target

        return None, None
