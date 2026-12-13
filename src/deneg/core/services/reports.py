from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import BigIntegerField, F, OuterRef, Prefetch, QuerySet, Subquery, Sum
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from ..models import Account, Book, Category, Currency, Operation, User

type _BalanceKey = tuple[int | None, bool]
type _CategoryAmounts = dict[int, int]
type _TurnoverKey = tuple[str, int]

class ReportComparison(StrEnum):
    """Calendar offsets for the comparison column."""

    MONTH = "month"
    YEAR = "year"

@dataclass(frozen=True, slots=True)
class BalanceGroup:
    """The balance of a user's accounts or of the shared accounts."""

    label: str | Promise
    user_id: int | None
    amount_minor: int
    is_shared: bool

@dataclass(frozen=True, slots=True)
class CurrencyBalance:
    """Balances in a single currency, with each account counted once."""

    currency: Currency
    groups: tuple[BalanceGroup, ...]
    total_minor: int

@dataclass(frozen=True, slots=True)
class SummaryTotals:
    """Turnover for one period and one currency."""

    income_minor: int
    expense_minor: int

    @property
    def net_minor(self) -> int:
        """Return the difference between income and expenses."""
        return self.income_minor - self.expense_minor

@dataclass(frozen=True, slots=True)
class CategorySummaryRow:
    """Report movement on the category itself and on all its descendants."""

    category: Category
    path: tuple[str, ...]
    depth: int
    amount_minor: int
    own_minor: int
    previous_minor: int | None
    previous_own_minor: int | None
    children: tuple["CategorySummaryRow", ...]

@dataclass(frozen=True, slots=True)
class MonthlySeries:
    """Turnover from January through December, with None for missing months."""

    year: int
    amounts_minor: tuple[int | None, ...]

@dataclass(frozen=True, slots=True)
class CurrencySummary:
    """Turnover and its category branches in one currency."""

    currency: Currency
    totals: SummaryTotals
    previous_totals: SummaryTotals | None
    tree: tuple[CategorySummaryRow, ...]
    rows: tuple[CategorySummaryRow, ...]
    monthly_income: tuple[MonthlySeries, ...]
    monthly_expense: tuple[MonthlySeries, ...]

@dataclass(frozen=True, slots=True)
class PeriodSummary:
    """Inclusive operation dates, optional comparison and per-currency figures."""

    start: date
    end: date
    previous_start: date | None
    previous_end: date | None
    currencies: tuple[CurrencySummary, ...]

class LedgerReports:
    """Aggregate the balances and category turnover of a book."""

    @staticmethod
    def _get_group(account: Account) -> tuple[_BalanceKey, str | Promise]:
        users = list(account.users.all())

        if len(users) == 1:
            user = users[0]
            return (user.pk, False), user.get_full_name() or user.get_username()

        if users:
            return (None, True), _("Shared")

        return (None, False), _("Unassigned")

    @staticmethod
    def _sum_account_side(operations: QuerySet[Operation], *, incoming: bool = False) -> QuerySet:
        field = "target_account" if incoming else "account"

        if incoming:
            operations = operations.filter(kind=Operation.Kind.TRANSFER)
            amount = F("amount_minor")

        else:
            amount = Operation.get_amount_expression(account_side=True)

        return operations.order_by().values(field).annotate(total=Sum(amount))

    @classmethod
    def annotate_account_balances(cls, accounts: QuerySet[Account], *, book: Book) -> QuerySet[Account]:
        """Add signed balances to the chosen accounts in this book."""
        operations = book.operations.filter(currency_id=OuterRef("currency_id"))
        outgoing = cls._sum_account_side(operations.filter(account_id=OuterRef("pk"))).values("total")
        incoming = cls._sum_account_side(operations.filter(target_account_id=OuterRef("pk")), incoming=True).values("total")
        return accounts.annotate(
            balance=Coalesce(Subquery(outgoing), 0, output_field=BigIntegerField())
            + Coalesce(Subquery(incoming), 0, output_field=BigIntegerField()),
        )

    @classmethod
    def get_account_balances(cls, *, book: Book, account_ids: Iterable[int]) -> dict[int, int]:
        """Sum both sides for this book's accounts in their respective currencies."""
        balances = dict.fromkeys(account_ids, 0)

        if not balances:
            return balances

        operations = book.operations.all()
        outgoing = operations.filter(account_id__in=balances, account__book=book, currency_id=F("account__currency_id"))
        incoming = operations.filter(
            target_account_id__in=balances, target_account__book=book, currency_id=F("target_account__currency_id"),
        )
        totals = cls._sum_account_side(outgoing).values_list("account_id", "total")
        transfers = cls._sum_account_side(incoming, incoming=True).values_list("target_account_id", "total")

        for account_id, total in totals.union(transfers, all=True):
            balances[account_id] += int(total)

        return balances

    @classmethod
    def get_accounts_with_balances(cls, *, book: Book) -> QuerySet[Account]:
        """Fetch signed balances and the user links shown in the ledger."""
        visible_users = User.objects.filter(is_superuser=False).order_by("username", "pk")
        accounts = book.accounts.select_related("currency").prefetch_related(Prefetch("users", queryset=visible_users))
        return cls.annotate_account_balances(accounts, book=book)

    @classmethod
    def summarize_balances(cls, accounts: Iterable[Account]) -> tuple[CurrencyBalance, ...]:
        """Group the fetched balances by currency and user without counting any account twice."""
        grouped: dict[str, dict[_BalanceKey, int]] = defaultdict(lambda: defaultdict(int))
        labels: dict[_BalanceKey, str | Promise] = {}
        currencies: dict[str, Currency] = {}

        for account in accounts:
            currency = account.currency
            key, label = cls._get_group(account)
            currencies[currency.code] = currency
            labels[key] = label
            grouped[currency.code][key] += int(account.balance)

        return tuple(
            CurrencyBalance(
                currency=currencies[code],
                groups=tuple(
                    BalanceGroup(label=labels[key], user_id=key[0], amount_minor=grouped[code][key], is_shared=key[1])
                    for key in sorted(grouped[code], key=lambda item: (item[0] is None, labels[item].casefold(), item[0] or 0))
                ),
                total_minor=sum(grouped[code].values()),
            )
            for code in sorted(currencies)
        )

    @staticmethod
    def _get_bounds(start: date | None, end: date | None) -> tuple[date, date]:
        end = end if end is not None else timezone.localdate()

        if start is None:
            start = end - timedelta(days=min(29, (end - date.min).days))

        if start > end:
            raise ValidationError(_("The start date must not be after the end date."))

        return start, end

    @staticmethod
    def _move_back_months(boundary: date, months: int) -> date:
        index = (boundary.year - 1) * 12 + boundary.month - 1 - months

        if index < 0:
            raise ValidationError(_("The selected period has no matching earlier period."))

        years, months = divmod(index, 12)
        year, month = years + 1, months + 1
        day = min(boundary.day, monthrange(year, month)[1])
        return date(year, month, day)

    @staticmethod
    def _get_turnover_operations(book: Book, category_ids: set[int] | None) -> QuerySet[Operation]:
        operations = Operation.objects.filter(
            kind__in=(Operation.Kind.INCOME, Operation.Kind.EXPENSE),
            book=book, category__book=book, category__kind=F("kind"),
        ).exclude(amount_minor=0, is_reversed=True)

        return operations if category_ids is None else operations.filter(category_id__in=category_ids)

    @staticmethod
    def _sum_categories(operations: QuerySet[Operation], start: date, end: date) -> dict[str, _CategoryAmounts]:
        movements = (
            operations.filter(posted_on__range=(start, end)).order_by()
            .values("currency_id", "category_id")
            .annotate(amount=Sum(Operation.get_amount_expression()))
            .values_list("currency_id", "category_id", "amount")
        )
        by_currency: dict[str, _CategoryAmounts] = defaultdict(dict)

        for code, category_id, amount in movements:
            by_currency[code][category_id] = int(amount)

        return by_currency

    @staticmethod
    def _sum_months(operations: QuerySet[Operation], year: int) -> dict[_TurnoverKey, tuple[MonthlySeries, ...]]:
        start = date(max(date.min.year, year - 2), 1, 1)
        end = date(min(date.max.year, year + 2), 12, 31)
        movements = (
            operations.filter(posted_on__range=(start, end)).order_by()
            .annotate(month=TruncMonth("posted_on"))
            .values("currency_id", "kind", "month")
            .annotate(amount=Sum(Operation.get_amount_expression()))
            .values_list("currency_id", "kind", "month", "amount")
        )
        grouped: dict[_TurnoverKey, dict[int, list[int | None]]] = defaultdict(dict)

        for code, kind, month, amount in movements:
            years = grouped[code, kind]

            if month.year not in years:
                years[month.year] = [None] * 12

            years[month.year][month.month - 1] = int(amount)

        return {
            key: tuple(MonthlySeries(year, tuple(amounts)) for year, amounts in sorted(years.items()))
            for key, years in grouped.items()
        }

    @staticmethod
    def _get_category_order(children: dict[int | None, list[Category]]) -> list[tuple[Category, tuple[str, ...]]]:
        """Visit categories before their children, retaining their full paths."""
        ordered = []
        pending: list[tuple[Category, tuple[str, ...]]] = [
            (category, (category.name,)) for category in reversed(children.get(None, ()))
        ]

        while pending:
            category, path = pending.pop()
            ordered.append((category, path))
            pending.extend((child, (*path, child.name)) for child in reversed(children.get(category.pk, ())))

        return ordered

    @staticmethod
    def _get_totals(
        amounts: _CategoryAmounts, kinds: dict[int, int],
    ) -> SummaryTotals:
        income_minor = expense_minor = 0

        for category_id, amount in amounts.items():

            if kinds[category_id] == Category.Kind.INCOME:
                income_minor += amount

            else:
                expense_minor += amount

        return SummaryTotals(income_minor=income_minor, expense_minor=expense_minor)

    @staticmethod
    def _get_summary_rows(
        ordered: list[tuple[Category, tuple[str, ...]]],
        children: dict[int | None, list[Category]],
        current: _CategoryAmounts,
        previous: _CategoryAmounts | None,
    ) -> tuple[CategorySummaryRow, ...]:
        rows: dict[int, CategorySummaryRow] = {}

        for category, path in reversed(ordered):
            branches = tuple(sorted(
                (rows[child.pk] for child in children.get(category.pk, ()) if child.pk in rows),
                key=lambda row: row.amount_minor, reverse=True,
            ))

            if not branches and category.pk not in current and (previous is None or category.pk not in previous):
                continue

            own = current.get(category.pk, 0)
            previous_own = previous.get(category.pk, 0) if previous is not None else None
            rows[category.pk] = CategorySummaryRow(
                category=category,
                path=path,
                depth=len(path) - 1,
                amount_minor=own + sum(branch.amount_minor for branch in branches),
                own_minor=own,
                previous_minor=(
                    previous_own + sum(branch.previous_minor or 0 for branch in branches) if previous_own is not None else None
                ),
                previous_own_minor=previous_own,
                children=branches,
            )

        roots = (rows[category.pk] for category in children.get(None, ()) if category.pk in rows)
        pending = sorted(roots, key=lambda row: row.amount_minor, reverse=True)[::-1]
        ordered_rows = []

        while pending:
            row = pending.pop()
            ordered_rows.append(row)
            pending.extend(reversed(row.children))

        return tuple(ordered_rows)

    @staticmethod
    def _filter_summary_rows(
        rows: tuple[CategorySummaryRow, ...], minimum: Decimal | None, maximum: Decimal | None,
    ) -> tuple[CategorySummaryRow, ...]:
        """Keep matching rows and their ancestors without changing their amounts."""
        visible: dict[int, CategorySummaryRow] = {}

        for row in reversed(rows):
            branches = tuple(visible[child.category.pk] for child in row.children if child.category.pk in visible)
            below = minimum is not None and row.amount_minor < minimum
            above = maximum is not None and row.amount_minor > maximum

            if branches or not (below or above):
                visible[row.category.pk] = replace(row, children=branches)

        return tuple(visible[row.category.pk] for row in rows if row.category.pk in visible)

    @classmethod
    def get_period_summary(
        cls,
        *,
        book: Book,
        start: date | None = None,
        end: date | None = None,
        comparison: str = "",
        category: str = "",
        amount_from: Decimal | None = None,
        amount_to: Decimal | None = None,
        include_monthly: bool = False,
    ) -> PeriodSummary:
        """Aggregate turnover by date and name, with optional trends around the start year."""
        start, end = cls._get_bounds(start, end)
        offset = {ReportComparison.MONTH: 1, ReportComparison.YEAR: 12}.get(comparison, 0)
        previous_start = cls._move_back_months(start, offset) if offset else None
        previous_end = cls._move_back_months(end, offset) if offset else None
        children: dict[int | None, list[Category]] = defaultdict(list)
        kinds = {}

        for node in book.categories.order_by("name", "pk"):
            children[node.parent_id].append(node)
            kinds[node.pk] = node.kind

        ordered = cls._get_category_order(children)
        search = category.strip().casefold()
        category_ids = None

        if search:
            category_ids = set()

            for node, _ in ordered:

                if node.parent_id in category_ids or search in node.name.casefold():
                    category_ids.add(node.pk)

        operations = cls._get_turnover_operations(book, category_ids)
        current_amounts = cls._sum_categories(operations, start, end)
        previous_amounts = (
            cls._sum_categories(operations, previous_start, previous_end)
            if previous_start is not None and previous_end is not None else {}
        )
        monthly_amounts = cls._sum_months(operations, start.year) if include_monthly else {}

        currency_codes = current_amounts.keys() | previous_amounts.keys() | {code for code, _ in monthly_amounts}

        if not currency_codes and not search:
            currency_codes.add(settings.DEFAULT_CURRENCY)

        currencies = Currency.objects.filter(pk__in=currency_codes)
        summaries = []

        for currency in currencies.order_by("code"):
            current = current_amounts.get(currency.code, {})
            previous = previous_amounts.get(currency.code, {}) if offset else None
            rows = cls._get_summary_rows(ordered, children, current, previous)

            if amount_from is not None or amount_to is not None:
                rows = cls._filter_summary_rows(
                    rows,
                    amount_from.scaleb(currency.minor_digits) if amount_from is not None else None,
                    amount_to.scaleb(currency.minor_digits) if amount_to is not None else None,
                )

            summaries.append(CurrencySummary(
                currency=currency,
                totals=cls._get_totals(current, kinds),
                previous_totals=cls._get_totals(previous, kinds) if previous is not None else None,
                tree=tuple(row for row in rows if row.depth == 0),
                rows=rows,
                monthly_income=monthly_amounts.get((currency.code, Operation.Kind.INCOME), ()),
                monthly_expense=monthly_amounts.get((currency.code, Operation.Kind.EXPENSE), ()),
            ))

        return PeriodSummary(
            start=start,
            end=end,
            previous_start=previous_start,
            previous_end=previous_end,
            currencies=tuple(summaries),
        )
