from typing import Any
from urllib.parse import urlsplit

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import Promise, cached_property
from django.utils.translation import gettext_lazy as _
from siteajax.toolbox import AjaxResponse

from ..forms.operations import TRANSFER_CHOICE, OperationForm
from ..models import Account, Operation
from ..services.amounts import MoneyAmounts
from ..services.ledger import Journal
from ..services.queries import CategoryTree, LedgerQueries, OperationDetails
from ..services.suggestions import OperationSuggestions
from .base import LedgerView

class OperationEditorView(LedgerView):
    """Share operation forms and validation across the ledger editor."""

    http_method_names = ["get", "head", "post"]
    varies_on_htmx = True

    @cached_property
    def category_tree(self) -> CategoryTree:
        """Load one category snapshot for the editor and journal."""
        return LedgerQueries.get_category_tree(book=self.book)

    def _get_operation_details(self, operation_id: int) -> OperationDetails:
        operations = self.book.operations.filter(pk=operation_id)
        rows = LedgerQueries.describe_operations(operations, category_tree=self.category_tree)

        if not rows:
            raise Http404

        return rows[0]

    def _create_operation(self, form: OperationForm) -> Operation | None:

        if not form.is_valid():
            return None

        try:
            return Journal.create_operation(book=self.book, actor=self.request.user, **form.get_operation_fields())

        except ValidationError as error:
            form.add_error(None, error)
            return None

    def _render_editor(
        self, *, action: str, form: OperationForm | None = None, return_to: str = "", row: OperationDetails | None = None,
        opening_account: Account | None = None, confirmation: bool = False, read_only: bool = False, notice: str = "",
    ) -> HttpResponse:
        context = {
            "form": form,
            "row": row,
            "account": opening_account,
            "opening_account": opening_account,
            "action": action,
            "return_to": return_to,
            "confirmation": confirmation,
            "read_only": read_only,
            "notice": notice,
            "dialog": confirmation and self.is_dialog(),
        }

        if self.is_partial():
            return render(self.request, "deneg/partials/operation_panel.html", context)

        return render(self.request, "deneg/operation_form.html", context)

    def _finish_operation(self, target: str, notice: str | Promise, *, refresh_journal: bool = False) -> HttpResponse:
        messages.success(self.request, notice)

        if self.is_partial():
            response = AjaxResponse(HttpResponse())

            if refresh_journal and self._is_journal_request(target):
                response.set_location(target, target="#operation-dock", swap="innerHTML", push="false")

                if self.is_dialog():
                    response.trigger_event(name="deneg:close-action-dialog")

            else:
                response.redirect = target

            return response

        return redirect(target)

    def _is_journal_request(self, target: str) -> bool:
        """Check that the operation was submitted from an open journal."""
        ajax = self.request.ajax

        try:
            return (
                ajax.target in {"operation-panel", "action-dialog-content"}
                and urlsplit(ajax.url).path == urlsplit(target).path
            )

        except ValueError:
            return False

class AccountOpeningView(OperationEditorView):
    """Record the amount already on an account at the start of tracking."""

    def get(self, request: HttpRequest, account_id: int) -> HttpResponse:
        """Show the opening balance form for the account."""
        return self._show_opening_balance(account_id=account_id)

    def post(self, request: HttpRequest, account_id: int) -> HttpResponse:
        """Save the opening balance or show validation errors."""
        return self._show_opening_balance(account_id=account_id, data=request.POST)

    def _show_opening_balance(self, *, account_id: int, data: QueryDict | None = None) -> HttpResponse:
        account = get_object_or_404(self.book.accounts.select_related("currency"), pk=account_id, status=Account.Status.ACTIVE)
        form = OperationForm(
            book=self.book, actor=self.request.user, opening_account=account, data=data,
            initial={"posted_on": timezone.localdate()},
        )

        if data is not None and self._create_operation(form) is not None:
            return self._finish_operation(reverse("deneg:account_edit", args=[account.pk]), _("Operation added."))

        return self._render_editor(
            form=form, opening_account=account, action=reverse("deneg:account_opening", args=[account.pk]),
        )

class OperationEditView(OperationEditorView):
    """Edit an existing operation without changing its author."""

    def get(self, request: HttpRequest, operation_id: int) -> HttpResponse:
        """Load the selected operation into the editor."""
        return self._show_edit(operation_id=operation_id)

    def post(self, request: HttpRequest, operation_id: int) -> HttpResponse:
        """Save the corrected operation or show validation errors."""
        return self._show_edit(operation_id=operation_id, data=request.POST)

    @staticmethod
    def _get_edit_initial(row: OperationDetails) -> dict[str, Any]:
        operation = row.operation
        return {
            "posted_on": operation.posted_on,
            "description": operation.description,
            "amount": MoneyAmounts.format_amount_minor(operation.amount_minor, operation.currency.minor_digits, grouped=False),
            "account": row.account,
            "category": TRANSFER_CHOICE if operation.is_transfer else operation.category_id,
            "target_account": row.target_account,
        }

    def _show_edit(self, *, operation_id: int, data: QueryDict | None = None) -> HttpResponse:
        row = self._get_operation_details(operation_id)
        target = self.get_operation_return()
        action = reverse("deneg:operation_edit", args=[operation_id])

        if not row.operation.is_editable:
            return self._render_editor(row=row, return_to=target, action=action, read_only=True)

        form = OperationForm(
            book=self.book, actor=self.request.user, operation=row.operation, initial=self._get_edit_initial(row), data=data,
            category_tree=self.category_tree,
        )

        if data is not None and form.is_valid():
            try:
                Journal.update_operation(book=self.book, operation=row.operation, **form.get_operation_fields())

            except ValidationError as error:
                form.add_error(None, error)

            else:
                return self._finish_operation(target, _("Operation updated."), refresh_journal=True)

        return self._render_editor(form=form, row=row, return_to=target, action=action)

class OperationDescriptionView(LedgerView):
    """Edit only the description of one operation."""

    http_method_names = ["post"]

    def post(self, request: HttpRequest, operation_id: int) -> HttpResponse:
        """Store the description without modifying the amount or accounts."""
        description = request.POST.get("description")

        if description is None:
            return HttpResponseBadRequest()

        operation = get_object_or_404(self.book.operations, pk=operation_id)

        try:
            Journal.update_description(book=self.book, operation=operation, description=description)

        except ValidationError:
            return HttpResponse(status=409)

        return HttpResponse(status=204)

class OperationDeleteView(OperationEditorView):
    """Require confirmation before deleting an operation."""

    def get(self, request: HttpRequest, operation_id: int) -> HttpResponse:
        """Show the operation for confirmation."""
        return self._show_delete(operation_id=operation_id)

    def post(self, request: HttpRequest, operation_id: int) -> HttpResponse:
        """Delete the operation only when the submitted form confirms it."""
        return self._show_delete(operation_id=operation_id, confirmed=request.POST.get("confirm") == "yes")

    def _show_delete(self, *, operation_id: int, confirmed: bool = False) -> HttpResponse:
        row = self._get_operation_details(operation_id)
        target = self.get_operation_return()
        notice = ""

        if confirmed:
            try:
                Journal.delete_operation(book=self.book, operation=row.operation)

            except ValidationError as error:
                notice = error.messages[0]

            else:
                return self._finish_operation(target, _("Operation deleted."), refresh_journal=True)

        return self._render_editor(
            row=row, return_to=target, action=reverse("deneg:operation_delete", args=[operation_id]),
            confirmation=True, notice=notice,
        )

class OperationSuggestionsView(LedgerView):
    """Find defaults from similar operations without changing the ledger."""

    http_method_names = ["post"]

    def post(self, request: HttpRequest) -> HttpResponse:
        """Show matching categories and earlier descriptions together."""
        data = request.POST
        description = data.get("description", "").strip()

        if not description:
            return HttpResponse()

        selected = None

        try:
            selected_id = int(data.get("account", ""))

        except ValueError:
            selected_id = None

        if selected_id is not None and data.get("manual_account") == "yes":
            accounts = OperationSuggestions.get_operation_accounts(book=self.book, user=request.user)
            selected = accounts.filter(pk=selected_id).first()

        by_category = data.get("category") != TRANSFER_CHOICE
        suggestions = OperationSuggestions.get_operation_suggestions(
            book=self.book, user=request.user, description=description,
            kind=None if by_category else Operation.Kind.TRANSFER,
            account=selected,
        )
        tree = LedgerQueries.get_category_tree(book=self.book) if any(item.category for item in suggestions) else None
        choices = [
            (suggestion, tree.get_path(suggestion.category, user_id=request.user.pk) if tree is not None else "")
            for suggestion in suggestions
        ]
        return render(request, "deneg/partials/operation_suggestion.html", {
            "suggested_choices": choices, "selected_account": selected, "by_category": by_category,
        })
