from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.utils.translation import gettext_lazy as _

from ..models import Book, Currency, User
from .base import LedgerForm, LedgerFormMixin

class BookNameForm(LedgerFormMixin, forms.ModelForm):
    """Rename an existing book."""

    class Meta:
        model = Book
        fields = ("name",)
        labels = {"name": _("Book name")}

class CurrencyForm(LedgerForm):
    """Set a currency's precision and choose its code on creation."""

    code = forms.RegexField(
        r"^[A-Za-z]{3}$", label=_("Currency code"), max_length=3, strip=True,
        error_messages={"invalid": _("Use a three-letter currency code.")},
    )
    minor_digits = forms.IntegerField(label=_("Decimal places"), min_value=0, max_value=6, initial=2)

    def __init__(self, *, currency: Currency | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)

        if currency is not None:
            del self.fields["code"]
            self.initial["minor_digits"] = currency.minor_digits

    def clean_code(self) -> str:
        """Use the same uppercase codes as the importer."""
        return self.cleaned_data["code"].upper()

class GnuCashImportForm(LedgerForm):
    """Choose a file and an active author for the import."""

    MAX_UPLOAD_MIB = 64

    file = forms.FileField(label=_("GnuCash file"))
    actor = forms.ModelChoiceField(
        label=_("Import as"), queryset=User.objects.filter(is_active=True).order_by("username", "pk"),
    )

    def clean_file(self) -> UploadedFile:
        uploaded = self.cleaned_data["file"]

        if uploaded.size > self.MAX_UPLOAD_MIB * 1024**2:
            raise ValidationError(_("The file exceeds the %(limit)d MiB size limit.") % {"limit": self.MAX_UPLOAD_MIB})

        return uploaded
