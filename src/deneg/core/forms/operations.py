from enum import StrEnum
from fractions import Fraction
from functools import cache
from typing import Any

from django import forms
from django.forms.models import ModelChoiceIteratorValue
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from ..models import Account, Book, Category, Operation, User
from ..services.amounts import MoneyAmounts
from ..services.queries import CategoryTree, LedgerQueries
from ..services.reports import LedgerReports
from ..services.suggestions import OperationSuggestions
from .base import AmountField, CalendarInput, LedgerComposer, LedgerForm, MonetaryAccountField, SearchableSelect

TRANSFER_CHOICE = "transfer"
_OPERATION_KINDS = {Category.Kind.EXPENSE: Operation.Kind.EXPENSE, Category.Kind.INCOME: Operation.Kind.INCOME}
_AMOUNT_HINT = _("Enter a number or use +, −, × and ÷.")

class OperationComposer(LedgerComposer):
    """Keep the editor compact and expose separate areas for optional fields."""

    wrappers = {
        **LedgerComposer.wrappers,
        "amount": """<div class="fieldset min-w-0 col-span-2 @xl:col-span-1">{field}</div>""",
        "posted_on": """<div class="fieldset min-w-0 col-span-2 @xl:col-span-1">{field}</div>""",
        "account": """<div class="fieldset min-w-0 col-span-2 order-last">{field}</div>""",
        "category": """<div class="fieldset min-w-0 col-span-full @xl:col-span-2">{field}</div>""",
        "target_account": """<div class="fieldset min-w-0 col-span-2 order-last" data-operation-target>{field}</div>""",
        "description": (
            """<div class="fieldset relative min-w-0 col-span-full order-last" data-operation-description>{field}"""
            """<div data-operation-suggestions class="absolute inset-x-0 top-full z-20 max-h-56 overflow-y-auto """
            """rounded-box border border-base-content/30 bg-base-100 shadow-sm" aria-live="polite" hidden></div></div>"""
        ),
    }

class OperationForm(LedgerForm):
    """Validate a quick operation or edit without writing any ledger rows."""

    Composer = OperationComposer
    field_order = ["posted_on", "amount", "description", "category", "account", "target_account"]

    amount = forms.CharField(label=_("Amount"), max_length=256, strip=False, widget=forms.TextInput(attrs={
        "autocomplete": "off", "placeholder": "0", "spellcheck": "false", "title": _AMOUNT_HINT,
    }))
    description = forms.CharField(
        label=_("Description"), required=False, strip=False, widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    category = forms.ChoiceField(label=_("Category"), required=False, widget=SearchableSelect)
    account = MonetaryAccountField(label=_("Account"), queryset=None, required=False)
    target_account = MonetaryAccountField(label=_("Destination account"), queryset=None, required=False)
    posted_on = forms.DateField(label=_("Date"), widget=CalendarInput, input_formats=["%Y-%m-%d"])

    def __init__(
        self, *, book: Book, actor: User, operation: Operation | None = None,
        opening_account: Account | None = None, category_tree: CategoryTree | None = None, **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._opening_account = opening_account
        self._is_opening = opening_account is not None or (operation is not None and operation.kind == Operation.Kind.OPENING)
        self._categories: dict[str, Category] = {}

        if self._is_opening:
            del self.fields["category"], self.fields["target_account"]

        if opening_account is not None:
            del self.fields["account"]

        else:
            self._set_account_fields(book=book, actor=actor)

            if not self._is_opening:
                tree = category_tree if category_tree is not None else LedgerQueries.get_category_tree(book=book)
                nodes = [node for node in tree.nodes.values() if node.category.accepts_operations]
                self._categories = {f"{node.category.pk}": node.category for node in nodes}
                self.fields["category"].choices = [
                    ("", _("Choose a category")), (TRANSFER_CHOICE, _("Transfer")),
                    *((f"{node.category.pk}", node.category.get_display_name(actor.pk, path=node.path)) for node in nodes),
                ]

        if not self._is_opening:
            self.fields["description"].widget.attrs["data-operation-suggestions-url"] = reverse("deneg:operation_suggestions")

    def _set_account_fields(self, *, book: Book, actor: User) -> None:
        accounts = OperationSuggestions.get_operation_accounts(book=book, user=actor)
        account_field = self.fields["account"]
        account_field.queryset = accounts

        # Django validates against the queryset, but both selects need the same balances only when rendered.
        @cache
        def get_choices() -> list[tuple[str | ModelChoiceIteratorValue, str]]:
            available = list(accounts)
            balances = LedgerReports.get_account_balances(book=book, account_ids=(account.pk for account in available))
            iterator = account_field.iterator(account_field)
            choices = [("", account_field.empty_label)] if account_field.empty_label is not None else []

            for account in available:
                account.balance = balances[account.pk]
                choices.append(iterator.choice(account))

            return choices

        account_field.choices = get_choices

        if not self._is_opening:
            target_field = self.fields["target_account"]
            target_field.queryset = accounts
            target_field.choices = get_choices

    def clean_amount(self) -> Fraction:
        """Evaluate the form expression before rounding to the chosen currency."""

        try:
            return MoneyAmounts.calculate_amount(self.cleaned_data["amount"])

        except (ValueError, ZeroDivisionError) as error:
            raise forms.ValidationError(_AMOUNT_HINT, code="invalid") from error

    def clean(self) -> dict[str, Any]:
        """Resolve the category or transfer and convert the submitted number."""
        data = super().clean()

        if self._is_opening:
            data["kind"] = Operation.Kind.OPENING

            if self._opening_account is not None:
                data["account"] = self._opening_account

        account = data.get("account")
        choice = data.get("category")
        data["category"] = None

        if account is None and not self.has_error("account"):
            self.add_error("account", _("Choose an account."))

        if choice == TRANSFER_CHOICE:
            data["kind"] = Operation.Kind.TRANSFER
            target = data.get("target_account")

            if target is None and not self.has_error("target_account"):
                self.add_error("target_account", _("Choose a destination account."))

            elif target is not None and account is not None:

                if target.pk == account.pk:
                    self.add_error("target_account", _("Choose distinct accounts for the transfer."))

                elif target.currency_id != account.currency_id:
                    self.add_error("target_account", _("Transfer accounts must have the same currency."))

        else:
            data["target_account"] = None

            if not self._is_opening:

                if (category := self._categories.get(choice)) is not None:
                    data["category"] = category
                    data["kind"] = _OPERATION_KINDS[category.kind]

                elif not self.has_error("category"):
                    self.add_error("category", _("Choose a category for an income or expense."))

        if account is not None and "amount" in data:
            minor_digits = account.currency.minor_digits
            data["amount_minor"] = MoneyAmounts.round_to_minor_units(data["amount"], minor_digits=minor_digits)

        return data

    def get_operation_fields(self) -> dict[str, Any]:
        """Return the validated service arguments for creating or updating an operation."""
        return {
            name: self.cleaned_data.get(name)
            for name in ("kind", "posted_on", "description", "amount_minor", "account", "target_account", "category")
        }

class OperationFilterComposer(LedgerComposer):
    """Keep the text search wide and the other criteria compact."""

    wrappers = {
        **LedgerComposer.wrappers,
        "description": """<div class="fieldset min-w-0 col-span-2 md:col-span-4">{field}</div>""",
        "account": """<div class="fieldset min-w-0 md:col-span-2">{field}</div>""",
    }

class OperationOrder(StrEnum):
    """Date fields that can be used to order the journal."""

    ADDED = "created_at"
    POSTED = "posted_on"

class OperationFilterForm(LedgerForm):
    """Read filters, ordering and a page size from a restorable GET request."""

    Composer = OperationFilterComposer
    default_page_size = 20

    description = forms.CharField(label=_("Description"), required=False, max_length=512, widget=forms.TextInput)
    amount = AmountField(label=_("Amount"), required=False)
    tolerance = AmountField(label=_("Tolerance ±"), required=False, initial=0)
    start = forms.DateField(label=_("From"), required=False, widget=CalendarInput, input_formats=["%Y-%m-%d"])
    end = forms.DateField(label=_("To"), required=False, widget=CalendarInput, input_formats=["%Y-%m-%d"])
    account = MonetaryAccountField(label=_("Account"), queryset=None, required=False, empty_label=_("All accounts"))
    sort = forms.ChoiceField(
        label=_("Sort by"), required=False, initial=OperationOrder.ADDED,
        choices=[(OperationOrder.ADDED, _("Date added")), (OperationOrder.POSTED, _("Operation date"))],
    )
    page_size = forms.IntegerField(
        label=_("Rows per page"), min_value=1, max_value=100, required=False, initial=default_page_size,
    )

    def __init__(self, *, book: Book, actor: User, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fields["account"].queryset = OperationSuggestions.get_operation_accounts(
            book=book, user=actor, include_archived=True,
        )

    def clean(self) -> dict[str, Any]:
        """Validate the inclusive date range."""
        data = super().clean()
        start = data.get("start")
        end = data.get("end")

        if start and end and start > end:
            self.add_error("end", _("The end date must not precede the start date."))

        return data
