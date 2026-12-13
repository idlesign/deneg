import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from itertools import chain
from typing import NamedTuple

from django.db.models import Q, QuerySet

from ..models import Account, Book, Category, Operation, User
from .queries import LedgerQueries

_WORD = re.compile(r"[^\W_]+")

class _OperationMatch(NamedTuple):
    """Keep only the history fields needed for ranking."""

    pk: int
    account_id: int
    category_id: int | None
    currency_id: str
    description_key: str
    posted_on: date
    created_at: datetime

@dataclass(frozen=True, slots=True)
class OperationSuggestion:
    """A suggested category or account and examples of descriptions used with it."""

    account: Account
    category: Category | None
    examples: tuple[Operation, ...] = ()

class OperationSuggestions:
    """Find useful default fields in the current book's history."""

    @staticmethod
    def get_operation_accounts(*, book: Book, user: User, include_archived: bool = False) -> QuerySet[Account]:
        """List accounts with linked ones first, excluding archived by default."""
        accounts = book.accounts.select_related("currency")

        if not include_archived:
            accounts = accounts.filter(status=Account.Status.ACTIVE)

        return LedgerQueries.annotate_account_links(accounts, user=user).order_by("-linked_to_user", "name", "pk")

    @staticmethod
    def _get_matching_operations(
        history: QuerySet[Operation], description_key: str, tokens: list[str],
    ) -> QuerySet[Operation]:
        words = set(tokens)

        if not words or (len(words) == 1 and len(tokens[0]) < 3):
            return history.filter(description_key=description_key)

        prefix = tokens[-1]
        minimum = (2 * len(words) + 2) // 3
        overlap = Q()

        for word in sorted(words):
            overlap |= Q(description_key__contains=word)

        candidates = history.filter(overlap)
        best = (0, 0)
        description_keys: set[str] = set()
        candidate_keys = candidates.order_by().values_list("description_key", flat=True).distinct()

        for candidate_key in candidate_keys.iterator(chunk_size=256):
            candidate_words = set(_WORD.findall(candidate_key))
            exact = len(words & candidate_words)
            shared = exact + (
                prefix not in candidate_words and len(prefix) >= 3
                and any(word.startswith(prefix) for word in candidate_words)
            )

            if shared < minimum:
                continue

            # Do not reward a short description over repeated matches with more context.
            quality = (shared, exact)

            if quality > best:
                best = quality
                description_keys.clear()

            if quality == best:
                description_keys.add(candidate_key)

        return candidates.filter(description_key__in=description_keys)

    @staticmethod
    def _rank_suggestion(
        group: list[_OperationMatch], account: Account, selected: Account | None,
    ) -> tuple[bool, bool, int, date, datetime, int]:
        latest = max(group, key=OperationSuggestions._get_recency)
        return (
            selected is not None and account.pk == selected.pk,
            account.linked_to_user,
            len(group),
            *OperationSuggestions._get_recency(latest),
        )

    @staticmethod
    def _get_recency(match: _OperationMatch) -> tuple[date, datetime, int]:
        return match.posted_on, match.created_at, match.pk

    @classmethod
    def _get_description_choices(
        cls, operations: list[_OperationMatch], description_key: str, *, currency_id: str | None,
    ) -> tuple[_OperationMatch, ...]:
        ranked = sorted(
            operations, key=lambda operation: (
                operation.description_key == description_key, operation.currency_id == currency_id, *cls._get_recency(operation),
            ),
            reverse=True,
        )
        seen = set()
        choices = []

        for operation in ranked:
            key = operation.description_key

            if key in seen:
                continue

            seen.add(key)
            choices.append(operation)

            if len(choices) == 3:
                break

        return tuple(choices)

    @classmethod
    def get_operation_suggestions(
        cls,
        *,
        book: Book,
        user: User,
        description: str,
        kind: int | None = None,
        account: Account | None = None,
    ) -> tuple[OperationSuggestion, ...]:
        """Rank matches in both category kinds by default, with their original descriptions."""

        if not (description_key := Operation.normalize_description(description[:512])):
            return ()

        history_accounts = cls.get_operation_accounts(book=book, user=user, include_archived=True)
        accounts = {historical.pk: historical for historical in history_accounts}
        selected = accounts.get(account.pk) if account is not None else None

        if selected is not None and not selected.is_active:
            selected = None

        kinds = (kind,) if kind is not None else (Operation.Kind.INCOME, Operation.Kind.EXPENSE)
        history = Operation.objects.filter(
            Q(category__isnull=True) | Q(category__book=book, category__accepts_operations=True),
            book=book, kind__in=kinds, account_id__in=accounts.keys(), is_reversed=False,
        )

        tokens = _WORD.findall(description_key)
        matches = cls._get_matching_operations(history, description_key, tokens)
        groups: dict[tuple[int, int | None], list[_OperationMatch]] = defaultdict(list)

        for values in matches.values_list(*_OperationMatch._fields).iterator():
            match = _OperationMatch(*values)
            groups[(match.account_id, match.category_id)].append(match)

        choices: dict[tuple[int | None, int | None], list[tuple[int, int | None]]] = defaultdict(list)

        for key in groups:
            account_id, category_id = key
            choices[(category_id, account_id if category_id is None else None)].append(key)

        ranked = []

        for keys in choices.values():
            best = max(keys, key=lambda key: cls._rank_suggestion(groups[key], accounts[key[0]], selected))
            matching, linked, _, *recency = cls._rank_suggestion(groups[best], accounts[best[0]], selected)
            operations = list(chain.from_iterable(groups[key] for key in keys))
            exact = max(
                (operation.posted_on for operation in operations if operation.description_key == description_key),
                default=None,
            )
            count = len(operations)
            strength = (int(linked), count) if exact else (count, int(linked))
            rank = (exact is not None, exact or date.min, matching, *strength, *recency)
            ranked.append((rank, operations, selected or accounts[best[0]]))

        if len(set(tokens)) == 1:
            supported = [item for item in ranked if item[0][0] or len(item[1]) > 1]
            ranked = supported or ranked

        currency_id = selected.currency_id if selected is not None else None
        examples = [
            (account, cls._get_description_choices(operations, description_key, currency_id=currency_id))
            for _, operations, account in sorted(ranked, key=lambda item: item[0], reverse=True)[:5]
        ]
        example_ids = [match.pk for _, group in examples for match in group]
        by_id = history.select_related("category", "currency").in_bulk(example_ids)
        suggestions = []

        for account, group in examples:
            operations = []

            for match in group:
                operation = by_id.get(match.pk)

                # Do not reuse a row that was deleted or moved to another suggestion while ranking.
                if operation is None or (
                    operation.account_id, operation.category_id, operation.currency_id, operation.description_key,
                ) != (match.account_id, match.category_id, match.currency_id, match.description_key):
                    continue

                operation.account = accounts[operation.account_id]
                operations.append(operation)

            if operations:
                suggestions.append(OperationSuggestion(
                    account=account, category=operations[0].category, examples=tuple(operations),
                ))

        return tuple(suggestions)
