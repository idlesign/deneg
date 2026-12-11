from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.utils.translation import gettext_lazy as _

from ..models import Book, User
from .base import LedgerForm, LedgerFormMixin

class BookNameForm(LedgerFormMixin, forms.ModelForm):
    """Rename an existing book."""

    class Meta:
        model = Book
        fields = ("name",)
        labels = {"name": _("Book name")}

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
