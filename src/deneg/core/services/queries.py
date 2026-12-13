from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import chain

from django.db.models import BigIntegerField, Case, Count, Exists, F, OuterRef, Q, QuerySet, Sum, When, prefetch_related_objects

from ..models import Account, AccountUser, Book, Category, Currency, Operation, User
from .amounts import MoneyAmounts

_OPERATION_RELATIONS = ("created_by", "currency", "account", "target_account", "category")

@dataclass(frozen=True, slots=True)
class CategoryNode:
    """A category and its position in the flattened tree."""

    category: Category
    depth: int
    path: str

class CategoryTree:
    """Keep the book's ordered nodes and child links in one snapshot."""

    def __init__(self, categories: list[Category]) -> None:
        by_id = {category.pk: category for category in categories}
        self._children: dict[int | None, list[Category]] = defaultdict(list)

        for category in by_id.values():
            parent = by_id.get(category.parent_id)
            parent_id = parent.pk if parent and (parent.book_id, parent.kind) == (category.book_id, category.kind) else None
            self._children[parent_id].append(category)

        self.nodes = self._get_ordered_nodes(by_id.values())

    def _get_ordered_nodes(self, categories: Iterable[Category]) -> dict[int, CategoryNode]:
        nodes: dict[int, CategoryNode] = {}

        # Visit any nodes left over from damaged branches after the normal roots.
        for root in chain(self._children[None], categories):

            if root.pk in nodes:
                continue

            pending = [CategoryNode(category=root, depth=0, path=root.name)]

            while pending:
                node = pending.pop()
                category_id = node.category.pk

                if category_id in nodes:
                    continue

                nodes[category_id] = node
                pending.extend(
                    CategoryNode(category=child, depth=node.depth + 1, path=f"{node.path} / {child.name}")
                    for child in reversed(self._children.get(category_id, ()))
                )

        return nodes

    def get_branch_ids(self, category_id: int) -> set[int]:
        """Find the selected node and its descendants without fetching the tree again."""
        branch: set[int] = set()
        pending = [category_id] if category_id in self.nodes else []

        while pending:
            current_id = pending.pop()

            if current_id not in branch:
                branch.add(current_id)
                pending.extend(child.pk for child in self._children.get(current_id, ()))

        return branch

    def get_path(self, category: Category | None, *, user_id: int | None = None) -> str:
        """Return the path, with a star if the category is linked to the given user."""

        if category is None:
            return ""

        node = self.nodes.get(category.pk)
        return category.get_display_name(user_id, path=node.path if node is not None else None)

@dataclass(frozen=True, slots=True)
class OperationDetails:
    """Represent the journal row and the accounts needed by the editor."""

    operation: Operation
    account: Account | None
    category: Category | None
    target_account: Account | None
    category_path: str
    signed_amount_minor: int

@dataclass(frozen=True, slots=True)
class OperationSummary:
    """Count the journal rows and keep their signed totals by currency."""

    count: int
    totals: tuple[tuple[Currency, int], ...]

class LedgerQueries:
    """Read journal operations and their chart of accounts."""

    @staticmethod
    def get_book() -> Book:
        """Return the only configured book without concealing an ambiguous configuration."""
        return Book.objects.get()

    @staticmethod
    def annotate_account_links(accounts: QuerySet[Account], *, user: User) -> QuerySet[Account]:
        """Mark the user's linked accounts without hiding any accounts."""
        links = AccountUser.objects.filter(account_id=OuterRef("pk"), user_id=user.pk)
        return accounts.annotate(linked_to_user=Exists(links))

    @staticmethod
    def _get_categories() -> QuerySet[Category]:
        return Category.objects.order_by("-kind", "name", "pk")

    @classmethod
    def get_category_tree(cls, *, book: Book) -> CategoryTree:
        """Load the category tree for reuse by the journal and editor."""
        categories = list(cls._get_categories().filter(book=book))
        return CategoryTree(categories)

    @staticmethod
    def _get_book_operations(book: Book) -> QuerySet[Operation]:
        return Operation.objects.filter(book=book).select_related("created_by", "currency")

    @staticmethod
    def _get_amount_filter(amount: Decimal, *, tolerance: Decimal | None, account: Account | None) -> Q:
        codes_by_precision: dict[int, list[str]] = defaultdict(list)

        if account is None:

            for code, minor_digits in Currency.objects.values_list("code", "minor_digits"):
                codes_by_precision[minor_digits].append(code)

        else:
            codes_by_precision[account.currency.minor_digits].append(account.currency_id)

        matches = Q(pk__in=[])

        for minor_digits, codes in codes_by_precision.items():
            amount_minor = MoneyAmounts.round_to_minor_units(amount, minor_digits=minor_digits)
            tolerance_minor = (
                MoneyAmounts.round_to_minor_units(tolerance, minor_digits=minor_digits) if tolerance is not None else 0
            )
            matches |= Q(
                currency_id__in=codes,
                amount_minor__gte=amount_minor - tolerance_minor,
                amount_minor__lte=amount_minor + tolerance_minor,
            )

        return matches

    @classmethod
    def find_operations(
        cls,
        *,
        book: Book,
        description: str = "",
        amount: Decimal | None = None,
        tolerance: Decimal | None = None,
        start: date | None = None,
        end: date | None = None,
        category: Category | None = None,
        account: Account | None = None,
        transfers: bool = False,
        category_tree: CategoryTree | None = None,
    ) -> QuerySet[Operation]:
        """Filter journal operations by normalized substring, inclusive amount and dates, or category branch."""
        operations = cls._get_book_operations(book).order_by("-posted_on", "-created_at", "-pk")

        if description_key := Operation.normalize_description(description):
            operations = operations.filter(description_key__contains=description_key)

        if amount is not None:
            operations = operations.filter(cls._get_amount_filter(amount, tolerance=tolerance, account=account))

        if start is not None:
            operations = operations.filter(posted_on__gte=start)

        if end is not None:
            operations = operations.filter(posted_on__lte=end)

        if category is not None:

            if category.book_id != book.pk:
                return operations.none()

            tree = category_tree if category_tree is not None else cls.get_category_tree(book=book)
            operations = operations.filter(category_id__in=tree.get_branch_ids(category.pk))

        if account is not None:
            operations = operations.filter(Q(account=account) | Q(target_account=account))

        if transfers:
            operations = operations.filter(kind=Operation.Kind.TRANSFER)

        return operations

    @staticmethod
    def summarize_operations(
        operations: QuerySet[Operation], *, account: Account | None = None,
    ) -> OperationSummary:
        """Count every matching row, but sum transfers only for a selected account."""
        amount = Operation.get_amount_expression(account_side=True)
        total_filter = None

        if account is None:
            total_filter = ~Q(kind=Operation.Kind.TRANSFER)

        else:
            amount = Case(
                When(kind=Operation.Kind.TRANSFER, target_account=account, then=F("amount_minor")),
                default=amount, output_field=BigIntegerField(),
            )

        groups = (
            operations.order_by().values("currency_id")
            .annotate(size=Count("*"), total=Sum(amount, filter=total_filter))
            .values_list("currency_id", "size", "total")
        )
        count = 0
        totals: dict[str, int] = {}

        for code, size, total in groups:
            count += size

            if total is not None:
                totals[code] = total

        currencies = Currency.objects.in_bulk(totals)
        return OperationSummary(count, tuple((currencies[code], totals[code]) for code in sorted(totals)))

    @staticmethod
    def _describe_operation(
        operation: Operation, tree: CategoryTree, selected_account: Account | None,
    ) -> OperationDetails:
        account = operation.account
        target = operation.target_account
        category = operation.category
        book_id = operation.book_id

        if account is not None and account.book_id != book_id:
            account = None

        if target is not None and target.book_id != book_id:
            target = None

        if category is not None and category.book_id != book_id:
            category = None

        signed = operation.account_amount_minor if account is not None else 0

        if operation.is_transfer and selected_account is not None and target == selected_account:
            signed = operation.amount_minor

        return OperationDetails(
            operation=operation,
            account=account,
            category=category,
            target_account=target,
            category_path=tree.get_path(category),
            signed_amount_minor=signed,
        )

    @classmethod
    def describe_operations(
        cls, operations: Iterable[Operation], *, account: Account | None = None, category_tree: CategoryTree | None = None,
    ) -> list[OperationDetails]:
        """Resolve journal data with bulk fetches without reordering the operations."""

        if isinstance(operations, QuerySet):
            rows = list(operations.select_related(*_OPERATION_RELATIONS))

        else:
            rows = list(operations)
            prefetch_related_objects(rows, *_OPERATION_RELATIONS)

        if category_tree is None:
            book_ids = {row.book_id for row in rows}
            categories = list(cls._get_categories().filter(book_id__in=book_ids))
            category_tree = CategoryTree(categories)

        return [cls._describe_operation(operation, category_tree, account) for operation in rows]
