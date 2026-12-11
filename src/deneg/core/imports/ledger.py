from dataclasses import dataclass
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter
from itertools import chain
from typing import BinaryIO

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from ..models import Account, AccountUser, Book, Category, Currency, Operation, User
from ..services.ledger import require_book
from ..services.reports import LedgerReports
from .gnucash import GnuCashAccount, GnuCashBook, GnuCashOperation, GnuCashParser

@dataclass(frozen=True, slots=True)
class ImportSummary:
    """Counts from a completed import."""

    account_count: int
    operation_count: int
    skipped_count: int

@dataclass(slots=True)
class _ImportPlan:
    accounts: dict[str, Account]
    categories: dict[str, Category]
    parents: dict[str, str]
    operations: list[Operation]
    balances: dict[str, int]
    skipped_count: int = 0

class GnuCashImporter:
    """Import one file into a selected empty book."""

    _MONEY_KINDS = {"BANK", "CASH", "ASSET"}
    _CATEGORY_KINDS = {"INCOME": Category.Kind.INCOME, "EXPENSE": Category.Kind.EXPENSE}

    @classmethod
    def import_gnucash_book(cls, *, book: Book, actor: User, stream: BinaryIO) -> ImportSummary:
        """Save the operations together and check their balances before committing."""

        cls._require_empty_book(book)
        source = GnuCashParser.read_gnucash_book(stream)

        with transaction.atomic():
            cls._require_empty_book(book, for_update=True)

            if not User.objects.filter(pk=actor.pk, is_active=True).exists():
                raise ValidationError(_("Choose an existing active user."))

            plan = cls._prepare_import(book, source)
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

        return ImportSummary(
            account_count=len(plan.accounts), operation_count=len(plan.operations), skipped_count=plan.skipped_count,
        )

    @staticmethod
    def _require_empty_book(book: Book, *, for_update: bool = False) -> None:
        require_book(book, for_update=for_update)

        if not book.is_empty():
            raise ValidationError(_("GnuCash import is only available in an empty book."))

    @classmethod
    def _prepare_import(cls, book: Book, source: GnuCashBook) -> _ImportPlan:
        currencies = cls._get_currencies(source)
        accounts = {
            key: Account(book=book, name=account.name, currency=currencies[account.currency_code])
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

        parents = cls._get_category_parents(source.accounts, categories)
        plan = _ImportPlan(accounts, categories, parents, operations=[], balances=dict.fromkeys(accounts, 0))

        for source_operation in source.operations:
            if not any(source_operation.movements.values()) and not source_operation.description.strip():
                plan.skipped_count += 1
                continue

            currency = currencies[source_operation.currency_code]
            active = {
                key: cls._to_minor_units(amount, currency) for key, amount in source_operation.movements.items() if amount
            }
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

    @classmethod
    def _get_currencies(cls, source: GnuCashBook) -> dict[str, Currency]:
        codes = set()

        for account in source.accounts.values():

            if account.kind not in cls._MONEY_KINDS:
                continue

            if not account.uses_currency:
                raise ValidationError(_("A monetary GnuCash account must use a three-letter currency code."))

            codes.add(account.currency_code)

        operations = [
            operation for operation in source.operations if operation.description.strip() or any(operation.movements.values())
        ]
        codes.update(operation.currency_code for operation in operations)
        currencies = Currency.objects.in_bulk(codes)
        missing = {
            code: cls._get_minor_digits(source.currency_fractions[code], code) if code in source.currency_fractions else 2
            for code in codes - currencies.keys()
        }

        for operation in operations:
            code = operation.currency_code

            if code in missing and code not in source.currency_fractions:
                required = max(
                    (cls._get_minor_digits(amount.denominator, code) for amount in operation.movements.values()),
                    default=0,
                )
                missing[code] = max(missing[code], required)

        for code, digits in sorted(missing.items()):
            currencies[code], _created = Currency.objects.get_or_create(code=code, defaults={"minor_digits": digits})

        return currencies

    @staticmethod
    def _get_minor_digits(denominator: int, code: str) -> int:

        for digits in range(7):

            if 10**digits % denominator == 0:
                return digits

        raise ValidationError(
            _("The GnuCash amounts for %(currency)s require an unsupported precision.") % {"currency": code},
        )

    @staticmethod
    def _to_minor_units(amount: Fraction, currency: Currency) -> int:
        scaled = amount * 10**currency.minor_digits

        if scaled.denominator != 1:
            raise ValidationError(
                _("A GnuCash posting does not fit the precision of %(currency)s.") % {"currency": currency.code},
            )

        return scaled.numerator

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

        if account.currency_code and (not account.uses_currency or account.currency_code != currency_code):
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

        if any(account.currency_id != operation.currency_id for account in accounts):
            raise ValidationError(_("A GnuCash posting uses a different currency from its operation."))

        if len(accounts) == 2 and len(categories) != 1:
            operation.kind = Operation.Kind.TRANSFER
            operation.account, operation.target_account = accounts
            return

        account = accounts[0] if len(accounts) == 1 else next(
            (item for item in plan.accounts.values() if item.currency_id == operation.currency_id), None,
        )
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
