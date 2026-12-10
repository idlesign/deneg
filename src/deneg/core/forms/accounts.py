from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from ..models import Account, Currency, User
from .base import LedgerComposer, LedgerForm, SearchableSelect

class AccountComposer(LedgerComposer):
    """Show linked users as a checkbox group rather than a multi-select."""

    attrs = {**LedgerComposer.attrs, "users": {"class": "checkbox checkbox-sm"}}

class LinkedUserCheckboxes(forms.CheckboxSelectMultiple):
    """Keep the group layout separate from the individual checkboxes."""

    template_name = "deneg/widgets/linked_users.html"

class LinkedUsersField(forms.ModelMultipleChoiceField):
    """Use display names where available, keeping usernames as a fallback."""

    widget = LinkedUserCheckboxes

    def label_from_instance(self, obj: User) -> str:
        """Display the full name or username."""
        return obj.get_full_name() or obj.get_username()

class AccountForm(LedgerForm):
    """Edit account details and grouping links, never the derived balance."""

    Composer = AccountComposer

    name = forms.CharField(label=_("Name"), max_length=255)
    currency = forms.ModelChoiceField(
        label=_("Currency"), queryset=Currency.objects.order_by("code"), empty_label=None, widget=SearchableSelect,
    )
    status = forms.ChoiceField(label=_("Status"), choices=Account.Status.choices, initial=Account.Status.ACTIVE)
    users = LinkedUsersField(
        label=_("Linked users"), queryset=User.objects.filter(is_superuser=False).order_by("username", "pk"),
        error_messages={"required": _("Select at least one linked user.")},
    )

    def __init__(self, *, has_operations: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fields["currency"].disabled = has_operations
