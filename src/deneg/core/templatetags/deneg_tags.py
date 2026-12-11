from decimal import Decimal

from django.template import Context, Library
from django.urls import reverse
from django.utils.formats import number_format
from django.utils.translation import gettext as _

from ... import VERSION
from ..models import Category, Currency
from ..services.amounts import MoneyAmounts

register = Library()

@register.inclusion_tag("deneg/partials/navigation.html", takes_context=True)
def render_ledger_navigation(context: Context) -> dict[str, list[tuple[str, str, bool, bool]]]:
    """Render the three main pages and highlight the current section."""
    match = context["request"].resolver_match
    current_section = match.route.partition("/")[0] if match else ""
    current_view = match.view_name if match else ""
    routes = (
        ("deneg:categories", _("Operations"), ("categories", "operations")),
        ("deneg:report", _("Summary"), ("report",)),
        ("deneg:accounts", _("Accounts"), ("accounts",)),
    )
    links = [
        (reverse(view_name), label, current_section in sections, current_view == view_name)
        for view_name, label, sections in routes
    ]
    return {"links": links}

@register.simple_tag(name="category_label")
def format_category_label(category: Category, user_id: int | None, path: str | None = None) -> str:
    """Render a category label with the current user's star."""
    return category.get_display_name(user_id, path=path)

@register.filter("amount_number")
def format_amount_number(value: int | None, currency: Currency | None) -> str:
    """Render the localized amount without a currency code."""

    if value is None or currency is None:
        return ""

    return MoneyAmounts.format_localized_amount(value, currency.minor_digits)

@register.filter("amount")
def format_amount(value: int | None, currency: Currency | None) -> str:
    """Render a localized exact amount with its ISO currency code."""
    number = format_amount_number(value, currency)
    return f"{number}\u00a0{currency.code}" if number else ""

@register.filter("input_amount")
def format_input_amount(value: int, currency: Currency) -> str:
    """Render an exact amount for an editor field."""
    return MoneyAmounts.format_amount_minor(value, currency.minor_digits, grouped=False)

@register.simple_tag(name="amount_delta")
def format_amount_delta(current: int, previous: int, currency: Currency) -> str:
    """Show the change from the comparison period."""
    change = current - previous
    sign = "+" if change > 0 else ""
    difference = f"{sign}{format_amount_number(change, currency)}"

    if previous:
        percent = round(Decimal(change * 100) / abs(previous), 1).normalize()
        percent_sign = sign if percent else ""
        difference += f" ({percent_sign}{number_format(percent or 0)}%)"

    return difference

@register.simple_tag(name="deneg_version")
def get_deneg_version() -> str:
    """Return the running application's version."""
    return VERSION
