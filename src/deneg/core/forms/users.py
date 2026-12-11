from typing import Any

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.utils.translation import gettext_lazy as _

from ..models import User
from .base import LedgerFormMixin

class AddUserForm(LedgerFormMixin, UserCreationForm):
    """Create a regular user with a validated password."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name")
        labels = {"username": _("Username")}

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fields["password1"].help_text = ""
        self.fields["password2"].help_text = ""

class EditUserForm(LedgerFormMixin, forms.ModelForm):
    """Edit names and login availability without changing credentials or roles."""

    class Meta:
        model = User
        fields = ("first_name", "last_name", "is_active")
        labels = {"is_active": _("Active account")}
        help_texts = {"is_active": ""}

    def __init__(self, *, allow_deactivation: bool, **kwargs: Any) -> None:
        super().__init__(**kwargs)

        if not allow_deactivation:
            self.fields["is_active"].disabled = True
            self.fields["is_active"].help_text = _("You cannot deactivate your own account.")
