from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from ..forms.settings import BookNameForm, GnuCashImportForm
from ..imports.ledger import GnuCashImporter
from ..models import Book
from .base import SuperuserView

class SettingsView(SuperuserView):
    """List the books available for configuration."""

    def get(self, request: HttpRequest) -> HttpResponse:
        return render(request, "deneg/settings.html", {"books": Book.objects.order_by("name", "pk")})

class BookSettingsView(SuperuserView):
    """Rename a book or import a GnuCash file into it."""

    http_method_names = ["get", "head", "post"]

    @cached_property
    def book(self) -> Book:
        return get_object_or_404(Book, pk=self.kwargs["book_id"])

    def get(self, request: HttpRequest, book_id: int) -> HttpResponse:
        return self._render_page()

    def post(self, request: HttpRequest, book_id: int) -> HttpResponse:
        action = request.POST.get("action")

        if action == "rename":
            form = BookNameForm(instance=self.book, data=request.POST)

            if form.is_valid():
                form.save(commit=False).save(update_fields=form.changed_data)
                messages.success(request, _("Book saved."))
                return redirect("deneg:book_settings", book_id=book_id)

            return self._render_page(name_form=form)

        if action != "import":
            return HttpResponseBadRequest()

        return self._import_book(request)

    def _import_book(self, request: HttpRequest) -> HttpResponse:
        form = GnuCashImportForm(data=request.POST, files=request.FILES)

        if form.is_valid():

            try:
                summary = GnuCashImporter.import_gnucash_book(
                    book=self.book, actor=form.cleaned_data["actor"], stream=form.cleaned_data["file"].file,
                )

            except ValidationError as error:
                form.add_error(None, error.messages)

            except OSError:
                form.add_error("file", _("Could not read the GnuCash file."))

            else:
                count = summary.operation_count
                messages.success(request, ngettext(
                    "Imported %(count)d operation.", "Imported %(count)d operations.", count,
                ) % {"count": count})
                return redirect("deneg:book_settings", book_id=self.book.pk)

        return self._render_page(import_form=form)

    def _render_page(
        self, *, name_form: BookNameForm | None = None, import_form: GnuCashImportForm | None = None,
    ) -> HttpResponse:
        return render(self.request, "deneg/book_settings.html", {
            "book": self.book,
            "name_form": name_form if name_form is not None else BookNameForm(instance=self.book),
            "import_form": import_form if import_form is not None else GnuCashImportForm(),
        })
