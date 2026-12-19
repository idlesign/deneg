from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.functional import Promise, cached_property
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from siteajax.toolbox import AjaxResponse
from upmyapp_client import UmaConnectionError, UmaError, UmaRequestError
from upmyapp_client.toolbox import uma

from ..forms.settings import BookNameForm, CurrencyForm, GnuCashImportForm
from ..imports.ledger import GnuCashImporter
from ..models import Book, Currency
from ..services.backups import SQLiteBackups
from ..services.updates import UpdateStatus, get_update_status
from .backups import get_backup_context
from .base import SuperuserView

class SettingsView(SuperuserView):
    """List books and currencies and offer updates on managed installations."""

    http_method_names = ["get", "head", "post"]
    varies_on_htmx = True

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show the current version and update status."""

        if not uma.is_available:
            return self._uma_unavailable()

        try:
            status = get_update_status(request.GET.get("operation", ""))

        except UmaConnectionError:
            return self._uma_unavailable()

        except UmaError:
            return self._render_page(UpdateStatus(), error=_("Could not check for updates."))

        return self._render_page(status)

    def _uma_unavailable(self) -> HttpResponse:

        if self.is_partial():
            # Keep the current panel and its polling timer until UMA responds.
            return HttpResponse(status=204)

        return self._render_page(None)

    def post(self, request: HttpRequest) -> HttpResponse:
        """Ask UMA to check or install without waiting for the result."""
        action = request.POST.get("action")

        if action not in {"check-update", "update"} or not uma.is_available:
            return HttpResponseBadRequest()

        checking = action == "check-update"

        try:
            status = get_update_status()

            if status is None:
                return self._render_page(None) if self.is_partial() else HttpResponseBadRequest()

            if status.pending_id:
                return self._render_page(status)

            if not status.enabled:
                return HttpResponseBadRequest()

            operation = uma.request_update_check() if checking else uma.request_update()

        except UmaError as exc:

            if isinstance(exc, UmaRequestError) and exc.error == "update_disabled":
                return self._render_page(None)

            message = _("Could not check for updates.") if checking else _("Could not request an update.")
            return self._render_page(UpdateStatus(), error=message)

        if not self.is_partial():
            return redirect(reverse("deneg:settings", query={"operation": operation}))

        return self._render_page(UpdateStatus(version=status.version, pending_id=f"{operation}", checking=checking))

    def _render_page(self, status: UpdateStatus | None, *, error: str | Promise = "") -> HttpResponse:
        context = {"update": status, "update_available": status.available if status else None, "update_error": error}

        if self.is_partial():

            if status is None:
                return HttpResponse()

            if self.request.method == "GET" and status.result == "success":
                # The rest of the page and its assets still belong to the previous version.
                response = AjaxResponse(HttpResponse())
                response.refresh = True
                return response

            return render(self.request, "deneg/partials/settings_update.html", context)

        context.update(
            books=Book.objects.order_by("name", "pk"),
            currencies=Currency.objects.order_by("code"),
        )
        context.update(get_backup_context(SQLiteBackups.for_default_database()))
        return render(self.request, "deneg/settings.html", context)

class CurrencyDetailView(SuperuserView):
    """Add a currency or change its precision."""

    http_method_names = ["get", "head", "post"]

    def get(self, request: HttpRequest, code: str | None = None) -> HttpResponse:
        return self._show_form(code)

    def post(self, request: HttpRequest, code: str | None = None) -> HttpResponse:
        return self._show_form(code, data=request.POST)

    def _show_form(self, code: str | None, *, data: QueryDict | None = None) -> HttpResponse:
        currency = get_object_or_404(Currency, pk=code) if code is not None else None
        form = CurrencyForm(currency=currency, data=data)

        if data is not None and form.is_valid():
            digits = form.cleaned_data["minor_digits"]

            if currency is None:
                _currency, created = Currency.objects.get_or_create(
                    code=form.cleaned_data["code"], defaults={"minor_digits": digits},
                )

                if created:
                    messages.success(self.request, _("Currency added."))
                    return redirect("deneg:settings")

                form.add_error("code", _("This currency already exists."))

            else:

                try:
                    currency.set_minor_digits(digits)

                except ValidationError as error:
                    form.add_error("minor_digits", error)

                else:
                    messages.success(self.request, _("Currency saved."))
                    return redirect("deneg:settings")

        return render(self.request, "deneg/currency_form.html", {"form": form, "currency": currency})

class BookSettingsView(SuperuserView):
    """Rename, clear or import data into a book."""

    http_method_names = ["get", "head", "post"]
    varies_on_htmx = True

    @cached_property
    def book(self) -> Book:
        return get_object_or_404(Book, pk=self.kwargs["book_id"])

    def get(self, request: HttpRequest, book_id: int) -> HttpResponse:
        confirm_clear = request.GET.get("action") == "clear"

        if confirm_clear and self.is_dialog():
            return render(request, "deneg/partials/book_clear.html", {"book": self.book, "dialog": True})

        return self._render_page(confirm_clear=confirm_clear)

    def post(self, request: HttpRequest, book_id: int) -> HttpResponse:
        action = request.POST.get("action")

        if action == "rename":
            form = BookNameForm(instance=self.book, data=request.POST)

            if form.is_valid():
                form.save(commit=False).save(update_fields=form.changed_data)
                messages.success(request, _("Book saved."))
                return redirect("deneg:book_settings", book_id=book_id)

            return self._render_page(name_form=form)

        if action == "clear" and request.POST.get("confirm") == "yes":
            return self._clear_book()

        if action != "import":
            return HttpResponseBadRequest()

        return self._import_book(request)

    def _clear_book(self) -> HttpResponse:

        try:
            self.book.clear()

        except ProtectedError:
            messages.error(self.request, _("The book cannot be cleared because its data is used elsewhere."))

        except ValidationError as error:
            messages.error(self.request, error.messages[0])

        else:
            messages.success(self.request, _("Book cleared."))

        target = reverse("deneg:book_settings", args=[self.book.pk])

        if self.is_dialog():
            response = AjaxResponse(HttpResponse())
            response.redirect = target
            return response

        return redirect(target)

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
        confirm_clear: bool = False,
    ) -> HttpResponse:
        return render(self.request, "deneg/book_settings.html", {
            "book": self.book,
            "book_is_empty": self.book.is_empty(),
            "confirm_clear": confirm_clear,
            "name_form": name_form if name_form is not None else BookNameForm(instance=self.book),
            "import_form": import_form if import_form is not None else GnuCashImportForm(),
        })
