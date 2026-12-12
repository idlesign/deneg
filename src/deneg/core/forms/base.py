from decimal import Decimal
from typing import Any

from django import forms
from django.forms.models import ModelChoiceIteratorValue
from django.utils.translation import gettext_lazy as _
from siteforms.base import SiteformsMixin
from siteforms.composers.base import ALL_FIELDS, FORM
from siteforms.composers.daisyui import Daisyui

from ..models import Account, Book, Category
from ..services.amounts import MoneyAmounts
from ..services.queries import LedgerQueries

class AmountField(forms.DecimalField):
    """Read a decimal number with a comma or point and optional digit grouping."""

    widget = forms.TextInput

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("min_value", 0)
        super().__init__(max_digits=28, **kwargs)

    def to_python(self, value: str | None) -> Decimal | None:
        """Normalize the separators before Django validates the number."""

        if isinstance(value, str):
            value = value.replace(" ", "").replace("\u00a0", "").replace("\u202f", "").replace(",", ".")

        return super().to_python(value)

class CalendarInput(forms.DateInput):
    """Use a calendar control whose submitted date is independent of locale."""

    input_type = "date"

    def __init__(self) -> None:
        super().__init__(format="%Y-%m-%d")

class SearchableSelect(forms.Select):
    """Offer live filtering while keeping the native select as a fallback."""

    def __init__(self, attrs: dict[str, Any] | None = None, choices: Any = ()) -> None:
        super().__init__(attrs={
            "data-filter-select": _("Find in options"),
            "data-filter-empty": _("No matching options."),
            **(attrs or {}),
        }, choices=choices)

class AccountSelect(SearchableSelect):
    """Identify the currency on the option so the editor can narrow transfers."""

    def create_option(
        self, name: str, value: Any, label: str, selected: bool, index: int,
        subindex: int | None = None, attrs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Attach the currency to each real account choice."""
        option = super().create_option(name, value, label, selected, index, subindex, attrs)

        if isinstance(value, ModelChoiceIteratorValue):
            option["attrs"]["data-currency"] = value.instance.currency_id

        return option

class MonetaryAccountField(forms.ModelChoiceField):
    """Label account choices with their currency and a star for the user's accounts."""

    widget = AccountSelect

    def label_from_instance(self, obj: Account) -> str:
        """Show the account's currency and its balance when available."""
        suffix = " ★" if getattr(obj, "linked_to_user", False) else ""
        money = obj.currency_id

        if (balance := getattr(obj, "balance", None)) is not None:
            amount = MoneyAmounts.format_localized_amount(int(balance), obj.currency.minor_digits)
            money = f"{amount}\u00a0{money}"

        return f"{obj.name}{suffix} · {money}"

class CategorySelect(SearchableSelect):
    """Identify the category type so the editor can narrow the options."""

    def create_option(
        self, name: str, value: Any, label: str, selected: bool, index: int,
        subindex: int | None = None, attrs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Attach the income or expense kind to each category choice."""
        option = super().create_option(name, value, label, selected, index, subindex, attrs)

        if isinstance(value, ModelChoiceIteratorValue):
            option["attrs"]["data-category-kind"] = value.instance.kind

        return option

class CategoryField(forms.ModelChoiceField):
    """Show the full paths of the available categories."""

    widget = CategorySelect

    def set_book(self, book: Book, *, user_id: int) -> None:
        """Limit the choices to the book and mark the user's categories."""
        self.user_id = user_id
        self.tree = LedgerQueries.get_category_tree(book=book)
        self.queryset = book.categories.order_by("kind", "name", "pk")

    def label_from_instance(self, obj: Category) -> str:
        """Return the full category path when available."""
        return self.tree.get_path(obj, user_id=self.user_id)

class LedgerComposer(Daisyui):
    """Render ledger fields without duplicating buttons or their surrounding form."""

    opt_render_form_tag = False
    opt_label_colon = False
    opt_size = Daisyui.SIZE_SMALL
    attrs = {
        ALL_FIELDS: {"class": "input w-full"},
        forms.CheckboxInput: {"class": "checkbox"},
        forms.ClearableFileInput: {"class": "file-input file-input-sm w-full"},
        **{widget: {"class": "select w-full"} for widget in (forms.Select, SearchableSelect, AccountSelect, CategorySelect)},
    }
    attrs_feedback = {**Daisyui.attrs_feedback, FORM: {"class": "alert alert-error col-span-full", "role": "alert"}}
    wrappers = {
        **Daisyui.wrappers,
        ALL_FIELDS: """<div class="fieldset min-w-0">{field}</div>""",
        forms.CheckboxInput: """<div class="flex items-center gap-2">{field}</div>""",
    }

class LedgerFormMixin(SiteformsMixin):
    """Render bound forms with the ledger layout and validation feedback."""

    Composer = LedgerComposer

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.is_submitted = self.is_bound

class LedgerForm(LedgerFormMixin, forms.Form):
    """Render a plain Django form in the ledger layout."""
