from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from itertools import chain
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from ..models import Account, AccountUser, Book, Category, Currency, Operation, User
from ..services.ledger import require_book
from ..services.reports import LedgerReports
from .gnucash import GnuCashAccount, GnuCashOperation, GnuCashParser

@dataclass(frozen=True, slots=True)
class ImportBalance:
    """A balance shown in the import preview."""

    name: str
    amount_minor: int

@dataclass(frozen=True, slots=True)
class ImportSummary:
    """The counts and balances from the source file."""

    operation_count: int
    skipped_count: int
    balances: tuple[ImportBalance, ...]

    @property
    def account_count(self) -> int:
        """Return the number of source monetary accounts."""
        return len(self.balances)

@dataclass(slots=True)
class _ImportPlan:
    accounts: dict[str, Account]
    categories: dict[str, Category]
    parents: dict[str, str]
    operations: list[Operation]
    balances: dict[str, int]
    skipped_count: int = 0

    def get_summary(self) -> ImportSummary:
        """Report counts and source balances without inspecting the database."""
        return ImportSummary(
            operation_count=len(self.operations), skipped_count=self.skipped_count,
            balances=tuple(ImportBalance(account.name, self.balances[key]) for key, account in self.accounts.items()),
        )

class GnuCashImporter:
    """Inspect or import one file into the existing, empty book."""

    _MONEY_KINDS = {"BANK", "CASH", "ASSET"}
    _CATEGORY_KINDS = {"INCOME": Category.Kind.INCOME, "EXPENSE": Category.Kind.EXPENSE}

    @classmethod
    def inspect_gnucash_import(cls, *, book: Book, path: Path) -> ImportSummary:
        """Calculate the import preview without writing anything."""
        cls._require_empty_book(book)
        return cls._prepare_import(book, path).get_summary()

    @classmethod
    def import_gnucash_book(cls, *, book: Book, actor: User, path: Path) -> ImportSummary:
        """Save the operations together and check their balances before committing."""

        if actor.pk is None:
            raise ValidationError(_("Choose an existing author."))

        plan = cls._prepare_import(book, path)

        with transaction.atomic():
            cls._require_empty_book(book, for_update=True)
            Account.objects.bulk_create(plan.accounts.values())
            Category.objects.bulk_create(plan.categories.values())

            for key, parent in plan.parents.items():
                plan.categories[key].parent = plan.categories[parent]

            Category.objects.bulk_update([plan.categories[key] for key in plan.parents], ["parent"])
            AccountUser.objects.bulk_create([AccountUser(account=account, user=actor) for account in plan.accounts.values()])

            for operation in plan.operations:
                operation.created_by = actor

            Operation.objects.bulk_create(plan.operations)
            cls._verify_balances(book, plan)

        return plan.get_summary()

    @staticmethod
    def _require_empty_book(book: Book, *, for_update: bool = False) -> None:
        require_book(book, for_update=for_update)

        if book.accounts.exists() or book.categories.exists() or book.operations.exists():
            raise ValidationError(_("GnuCash import is only available in an empty book."))

    @classmethod
    def _prepare_import(cls, book: Book, path: Path) -> _ImportPlan:
        currency = Currency.objects.filter(pk=GnuCashParser.currency_code, minor_digits=2).first()

        if currency is None:
            raise ValidationError(_("The RUB currency must be configured with two decimal places before importing."))

        source = GnuCashParser.read_gnucash_book(path)
        accounts = {
            key: Account(book=book, name=account.name, currency=currency)
            for key, account in source.accounts.items()
            if account.kind in cls._MONEY_KINDS
        }
        categories = {
            key: Category(book=book, name=account.name, kind=cls._CATEGORY_KINDS[account.kind])
            for key, account in source.accounts.items()
            if account.kind in cls._CATEGORY_KINDS
        }

        for item in chain(accounts.values(), categories.values()):
            item._meta.get_field("name").clean(item.name, item)

        for key in accounts:
            cls._check_currency(source.accounts[key], currency.code)

        parents = cls._get_category_parents(source.accounts, categories)
        plan = _ImportPlan(accounts, categories, parents, operations=[], balances=dict.fromkeys(accounts, 0))

        for source_operation in source.operations:
            active = {key: amount for key, amount in source_operation.movements.items() if amount}

            if not active and not source_operation.description.strip():
                plan.skipped_count += 1
                continue

            operation = Operation(
                book=book, currency=currency, posted_on=source_operation.posted_on, created_at=source_operation.entered_at,
                updated_at=source_operation.entered_at, description=source_operation.description,
                description_key=Operation.normalize_description(source_operation.description), amount_minor=0,
            )

            if active:
                cls._assign_sides(operation, active, source.accounts, plan)
                Operation.validate_amount(operation.amount_minor)

                for key in active.keys() & accounts.keys():
                    plan.balances[key] += active[key]

            else:
                cls._assign_zero_sides(operation, source_operation, plan)

            plan.operations.append(operation)

        return plan

    @staticmethod
    def _get_category_parents(
        source: dict[str, GnuCashAccount], categories: dict[str, Category],
    ) -> dict[str, str]:
        parents = {
            key: parent for key, category in categories.items()
            if (parent := source[key].parent) in categories and categories[parent].kind == category.kind
        }

        try:
            TopologicalSorter({key: (parent,) for key, parent in parents.items()}).prepare()

        except CycleError:
            raise ValidationError(_("The GnuCash account tree contains a cycle.")) from None

        return parents

    @staticmethod
    def _check_currency(account: GnuCashAccount, currency_code: str) -> None:

        if account.currency_code and account.currency_code != currency_code:
            raise ValidationError(_("A GnuCash posting uses a different currency from its operation."))

    @classmethod
    def _assign_sides(
        cls, operation: Operation, amounts: dict[str, int], source: dict[str, GnuCashAccount], plan: _ImportPlan,
    ) -> None:

        if len(amounts) != 2:
            raise ValidationError(_("A GnuCash operation with movement must have two sides."))

        for key in amounts:
            account = source.get(key)

            if account is None:
                raise ValidationError(_("A GnuCash posting references a missing account."))

            cls._check_currency(account, operation.currency_id)

        outgoing, incoming = sorted(amounts, key=amounts.__getitem__)
        origin = plan.accounts.get(outgoing)
        destination = plan.accounts.get(incoming)
        operation.amount_minor = amounts[incoming]

        if origin is not None and destination is not None:
            operation.kind = Operation.Kind.TRANSFER
            operation.account = origin
            operation.target_account = destination
            return

        if origin is None and destination is None:
            raise ValidationError(_("A GnuCash operation with nonzero amounts has no monetary account."))

        operation.account = origin or destination
        counterpart = incoming if origin is not None else outgoing
        category = plan.categories.get(counterpart)

        if category is not None:
            operation.kind = category.kind
            operation.category = category
            operation.is_reversed = origin is None if category.kind == Category.Kind.EXPENSE else origin is not None

        elif source[counterpart].kind == "EQUITY":
            operation.kind = Operation.Kind.OPENING
            operation.is_reversed = origin is not None

        else:
            raise ValidationError(_("A GnuCash operation uses an unsupported account kind."))

    @staticmethod
    def _assign_zero_sides(operation: Operation, source_operation: GnuCashOperation, plan: _ImportPlan) -> None:
        accounts = [plan.accounts[key] for key in source_operation.movements if key in plan.accounts]
        categories = [plan.categories[key] for key in source_operation.movements if key in plan.categories]

        if len(accounts) == 2 and len(categories) != 1:
            operation.kind = Operation.Kind.TRANSFER
            operation.account, operation.target_account = accounts
            return

        account = accounts[0] if len(accounts) == 1 else next(iter(plan.accounts.values()), None)
        category = categories[0] if len(categories) == 1 else next(
            (root for key, root in plan.categories.items() if root.kind == Category.Kind.EXPENSE and key not in plan.parents),
            None,
        )

        if account is None:
            raise ValidationError(_("The GnuCash book has no monetary account for a zero-amount operation."))

        if category is None:
            raise ValidationError(_("The GnuCash book has no root expense category for a zero-amount operation."))

        operation.account = account
        operation.category = category
        operation.kind = category.kind
        operation.is_reversed = True

    @staticmethod
    def _verify_balances(book: Book, plan: _ImportPlan) -> None:
        expected = {plan.accounts[key].pk: amount for key, amount in plan.balances.items()}
        observed = dict(LedgerReports.get_accounts_with_balances(book=book).order_by().values_list("pk", "balance"))

        if observed != expected:
            raise ValidationError(_("The imported account balances do not match the GnuCash file."))
