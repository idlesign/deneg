from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from ..services.reports import ReportComparison
from .base import AmountField, CalendarInput, LedgerForm

class ReportFilterForm(LedgerForm):
    """Read the report dates, comparison, category name and amount bounds."""

    start = forms.DateField(label=_("From"), required=False, widget=CalendarInput, input_formats=["%Y-%m-%d"])
    end = forms.DateField(label=_("To"), required=False, widget=CalendarInput, input_formats=["%Y-%m-%d"])
    category = forms.CharField(
        label=_("Category"), required=False, strip=False,
        widget=forms.TextInput(attrs={"type": "search", "placeholder": _("Part of the name"), "autocomplete": "off"}),
    )
    amount_from = AmountField(
        label=_("Amount from"), required=False, min_value=None, widget=forms.TextInput(attrs={"inputmode": "decimal"}),
    )
    amount_to = AmountField(
        label=_("Amount to"), required=False, min_value=None, widget=forms.TextInput(attrs={"inputmode": "decimal"}),
    )
    comparison = forms.ChoiceField(label=_("Compare"), required=False, choices=[
        ("", _("No comparison")),
        (ReportComparison.MONTH, _("Same period last month")),
        (ReportComparison.YEAR, _("Same period last year")),
    ])

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(auto_id="report_%s", **kwargs)

    def clean(self) -> dict[str, Any]:
        """Check that the amount bounds describe an inclusive range."""
        data = super().clean()
        amount_from = data.get("amount_from")
        amount_to = data.get("amount_to")

        if amount_from is not None and amount_to is not None and amount_from > amount_to:
            self.add_error("amount_to", _("The upper amount must be at least the lower amount."))

        return data
