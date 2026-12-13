from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from json import dumps, loads
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import QuerySet, Subquery
from django.http import Http404, HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from siteajax.toolbox import AjaxResponse

from ..forms.categories import CategoryForm
from ..forms.operations import TRANSFER_CHOICE, OperationFilterForm, OperationForm, OperationOrder
from ..models import Account, Category, Operation
from ..services.ledger import ChartOfAccounts
from ..services.queries import CategoryNode, LedgerQueries, OperationDetails
from ..services.suggestions import OperationSuggestions
from .base import LedgerView
from .operations import OperationEditorView

_OPERATION_COOKIE = "deneg_operation_defaults"
_OPERATION_COOKIE_SALT = "deneg.operation-defaults"

# Keep the fields used by the row template and its helpers to avoid deferred reads.
_JOURNAL_ROW_FIELDS = (
    "pk", "book_id", "kind", "created_at", "updated_at", "posted_on", "description", "amount_minor", "is_reversed",
    "created_by__username", "currency__minor_digits",
    "account__name", "account__book_id", "account__status",
    "target_account__name", "target_account__book_id", "target_account__status",
    "category__name", "category__book_id", "category__user_id", "category__accepts_operations",
)

@dataclass(frozen=True, slots=True)
class _JournalSelection:
    form: OperationFilterForm
    operations: QuerySet[Operation]
    account: Account | None
    page_size: int
    order: OperationOrder

class CategoryTreeView(OperationEditorView):
    """Enter and browse operations on one page with the category tree."""

    @cached_property
    def selected(self) -> CategoryNode | None:
        """Return the requested branch or reject a category outside this book."""
        category_id = self.kwargs.get("category_id")
        selected = self.category_tree.nodes.get(category_id) if category_id is not None else None

        if category_id is not None and selected is None:
            raise Http404

        return selected

    @cached_property
    def category_parents(self) -> set[int]:
        """Reuse the category tree to identify branches with children."""
        return {node.category.parent_id for node in self.category_tree.nodes.values() if node.depth}

    @cached_property
    def filter_query(self) -> QueryDict:
        """Keep list filters separate from pagination and the operation date."""
        query = self.request.GET.copy()
        query.pop("page", None)
        query.pop("posted_on", None)
        query.pop("operation_category", None)
        query.pop("operation", None)
        return query

    def _get_page_query(self, page_number: int) -> QueryDict:
        query = self.filter_query.copy()

        if page_number != 1:
            query["page"] = f"{page_number}"

        return query

    def _get_list_url(self, *, page_number: int = 1) -> str:
        query = self._get_page_query(page_number)
        path = self.request.path
        return f"{path}?{query.urlencode()}" if query else path

    def get(self, request: HttpRequest, category_id: int | None = None, *, transfers: bool = False) -> HttpResponse:
        """Show the workspace or refresh the parts requested by htmx."""
        partial = self.is_partial()
        ajax_target = request.ajax.target if partial else None

        if partial and ajax_target not in {"operation-dock", "operation-panel", "branch-operations"}:
            response = AjaxResponse(render(request, "deneg/partials/category_results.html", self._get_list_context()))
            response.url = request.get_full_path()
            return response

        accounts = OperationSuggestions.get_operation_accounts(book=self.book, user=request.user)
        defaults = self._get_saved_defaults(accounts) or {"account": accounts.first()}
        form = self._get_operation_form(initial={
            **defaults,
            "posted_on": self._get_operation_date() or timezone.localdate(),
            "category": self._get_operation_category() or defaults.get("category"),
        })

        if ajax_target == "operation-dock":
            return self._render_journal_update(form, refresh_filters=True)

        if ajax_target == "operation-panel":
            return render(request, "deneg/partials/operation_panel.html", self._get_operation_context(form))

        return self._render_workspace(form)

    def post(self, request: HttpRequest, category_id: int | None = None, *, transfers: bool = False) -> HttpResponse:
        """Save an operation, keep the operation defaults and refresh the same list."""
        selection = self._journal_selection
        source = self._get_copy_source(request.POST.get("copy_operation"))
        form = self._get_operation_form(data=request.POST, operation=source.operation if source else None)
        partial = self.is_partial()

        if (operation := self._create_operation(form)) is None:

            if source is not None:
                return self._render_editor(
                    form=form, row=source, return_to=request.get_full_path(),
                    action=reverse("deneg:operation_edit", args=[source.operation.pk]),
                )

            if partial:
                return render(request, "deneg/partials/operation_panel.html", self._get_operation_context(form))

            return self._render_workspace(form)

        defaults = {name: form.cleaned_data.get(name) for name in ("account", "target_account")}
        category = TRANSFER_CHOICE if operation.is_transfer else operation.category_id

        if selection.order == OperationOrder.POSTED:
            operation_page = self._find_operation_page(operation.pk)

        else:
            operation_page = 1 if selection.operations.filter(pk=operation.pk).exists() else None

        if operation_page is None:
            messages.info(request, _("Operation added, but it does not match the current filters."))

        else:
            messages.success(request, _("Operation added."))

        page_number = operation_page or 1

        if partial and (source is None or self._is_journal_request(self._get_list_url())):
            empty = self._get_operation_form(initial={
                **defaults,
                "posted_on": operation.posted_on,
                "category": category,
            })
            response = self._render_journal_update(empty, page_number=page_number, refresh_filters=source is not None)

        else:
            query = self._get_page_query(page_number)
            query["posted_on"] = operation.posted_on.isoformat()
            query["operation_category"] = f"{category}"
            target = f"{request.path}?{query.urlencode()}"

            if partial:
                response = AjaxResponse(HttpResponse())
                response.redirect = target

            else:
                response = redirect(target)

        # The defaults cookie must land on the response the siteajax middleware returns.
        response = getattr(response, "wrapped_response", response)
        self._remember_operation(response, **defaults)
        return response

    def _render_journal_update(
        self, form: OperationForm, *, page_number: int | None = None, refresh_filters: bool = False,
    ) -> HttpResponse:
        context = self._get_list_context(page_number=page_number)
        context.update(self._get_operation_context(form), refresh_filters=refresh_filters)
        response = AjaxResponse(render(self.request, "deneg/partials/operation_update.html", context))
        response.url = context["return_to"]
        return response

    @cached_property
    def _journal_selection(self) -> _JournalSelection:
        """Use the same filtered query for the journal and save feedback."""
        selected = self.selected
        transfers = self.kwargs.get("transfers", False)
        form_data = self.filter_query.copy()
        form_data.setdefault("tolerance", "0")
        form_data.setdefault("sort", OperationOrder.ADDED)
        form_data.setdefault("page_size", f"{OperationFilterForm.default_page_size}")
        filter_form = OperationFilterForm(
            book=self.book, actor=self.request.user, data=form_data if self.filter_query else None, auto_id="filter_%s",
        )
        category = selected.category if selected else None
        page_size = OperationFilterForm.default_page_size
        account = None
        order = OperationOrder.ADDED

        if not filter_form.is_bound or filter_form.is_valid():
            filters = filter_form.cleaned_data.copy() if filter_form.is_bound else {}
            account = filters.get("account")
            page_size = filters.pop("page_size", None) or page_size
            order = OperationOrder(filters.pop("sort", "") or order)
            operations = LedgerQueries.find_operations(
                book=self.book, category=category, transfers=transfers, category_tree=self.category_tree, **filters,
            )
            operations = operations.order_by(f"-{order.value}", "-pk")

        else:
            operations = self.book.operations.none()

        return _JournalSelection(filter_form, operations, account, page_size, order)

    def _get_list_context(self, *, page_number: int | None = None) -> dict[str, Any]:
        selection = self._journal_selection
        selected = self.selected
        transfers = self.kwargs.get("transfers", False)
        operations = selection.operations
        account = selection.account
        request = self.request
        paginator = Paginator(operations, selection.page_size)

        if not transfers or account is not None:
            summary = LedgerQueries.summarize_operations(operations, account=account)
            # Django caches this count; reuse the one collected with the totals.
            paginator.count = summary.count
            journal_totals = summary.totals

        else:
            journal_totals = ()

        page = paginator.get_page(page_number or self._get_requested_page())
        page_operations = page.object_list

        if page.number > 1:
            # Join related rows only after the paginated subquery skips earlier operations.
            page_ids = Subquery(page_operations.values("pk"))
            page_operations = Operation.objects.using(operations.db).filter(pk__in=page_ids).order_by(
                f"-{selection.order.value}", "-pk",
            )

        rows = LedgerQueries.describe_operations(
            page_operations.only(*_JOURNAL_ROW_FIELDS), account=account, category_tree=self.category_tree,
        )
        page_totals: dict[str, int] = defaultdict(int)

        for row in rows:
            operation = row.operation

            if account is not None or not operation.is_transfer:
                page_totals[operation.currency_id] += row.signed_amount_minor

        totals = [(currency, page_totals[currency.code], total) for currency, total in journal_totals]
        links = request.user.account_links.filter(account__book=self.book)
        return {
            "filter_form": selection.form,
            "selected": selected,
            "can_delete_category": (
                selected is not None and selected.category.pk not in self.category_parents and selected.category.is_empty()
            ),
            "transfers": transfers,
            "rows": rows,
            "linked_account_ids": set(links.values_list("account_id", flat=True)) if rows else set(),
            "page": page,
            "page_range": paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1),
            "page_url": request.path,
            "query": self.filter_query,
            "return_to": self._get_list_url(page_number=page.number),
            "totals": totals,
            "partial": self.is_partial(),
        }

    def _render_workspace(self, form: OperationForm) -> HttpResponse:
        context = self._get_list_context()
        nodes = self.category_tree.nodes.values()
        groups = [
            (heading, branch)
            for kind, heading in ((Category.Kind.EXPENSE, _("Expenses")), (Category.Kind.INCOME, _("Income")))
            if (branch := [node for node in nodes if node.category.kind == kind])
        ]
        ancestors = set()
        current = self.selected

        while current and current.category.parent_id and current.category.parent_id not in ancestors:
            ancestors.add(current.category.parent_id)
            current = self.category_tree.nodes.get(current.category.parent_id)

        context.update(
            **self._get_operation_context(form),
            category_groups=groups,
            category_ancestors=ancestors,
            category_parents=self.category_parents,
        )
        template = "deneg/partials/category_update.html" if self.is_partial() else "deneg/categories.html"
        return render(self.request, template, context)

    def _get_operation_form(self, **kwargs: Any) -> OperationForm:
        return OperationForm(book=self.book, actor=self.request.user, category_tree=self.category_tree, **kwargs)

    def _get_copy_source(self, raw_id: str | None) -> OperationDetails | None:
        """Load an eligible original if the editor submitted a copy."""

        if raw_id is None:
            return None

        try:
            operation_id = int(raw_id)

        except ValueError:
            raise Http404 from None

        row = self._get_operation_details(operation_id)

        if not row.operation.can_save_as_new:
            raise Http404

        return row

    def _get_operation_context(self, form: OperationForm) -> dict[str, Any]:
        return {"form": form, "action": self._get_list_url(), "quick_operation": True}

    def _get_operation_category(self) -> int | str | None:
        """Use a just-saved choice before the journal branch's default."""
        selected = self.selected
        choice = self.request.GET.get("operation_category", "")

        if choice == TRANSFER_CHOICE:
            return TRANSFER_CHOICE

        try:
            node = self.category_tree.nodes.get(int(choice))

        except ValueError:
            node = None

        if node is not None and node.category.accepts_operations:
            return node.category.pk

        if self.kwargs.get("transfers"):
            return TRANSFER_CHOICE

        if selected is not None and selected.category.accepts_operations:
            return selected.category.pk

        return None

    def _get_requested_page(self) -> str | int:

        if page := self.request.GET.get("page"):
            return page

        try:
            operation_id = int(self.request.GET.get("operation", ""))

        except ValueError:
            return 1

        return self._find_operation_page(operation_id) or 1

    def _find_operation_page(self, operation_id: int) -> int | None:
        selection = self._journal_selection
        operations = selection.operations
        field = selection.order.value
        sort_value = operations.filter(pk=operation_id).values_list(field, flat=True).first()

        if sort_value is None:
            return None

        # Keep a range bound on the indexed date, removing earlier IDs only at its boundary.
        before = operations.filter(**{f"{field}__gte": sort_value}).exclude(pk__lte=operation_id, **{field: sort_value})
        return before.count() // selection.page_size + 1

    def _get_operation_date(self) -> date | None:
        try:
            return parse_date(self.request.GET.get("posted_on", ""))

        except ValueError:
            return None

    def _get_saved_defaults(self, accounts: QuerySet[Account]) -> dict[str, Any] | None:
        raw = self.request.get_signed_cookie(
            _OPERATION_COOKIE, default="", salt=_OPERATION_COOKIE_SALT, max_age=settings.SESSION_COOKIE_AGE,
        )

        if not raw:
            return None

        try:
            defaults = loads(raw)

        except ValueError:
            return None

        if not isinstance(defaults, dict) or defaults.get("user_id") != self.request.user.pk:
            return None

        account_id = defaults.get("account_id")

        if type(account_id) is not int:
            return None

        if (account := accounts.filter(pk=account_id).first()) is None:
            return None

        initial = {"account": account}
        destination_id = defaults.get("target_account_id")

        if type(destination_id) is int and destination_id != account_id:
            destination = accounts.filter(pk=destination_id, currency_id=account.currency_id).first()

            if destination is not None:
                initial.update(category=TRANSFER_CHOICE, target_account=destination)

        return initial

    def _remember_operation(
        self, response: HttpResponse, *, account: Account, target_account: Account | None,
    ) -> None:
        value = dumps({
            "user_id": self.request.user.pk,
            "account_id": account.pk,
            "target_account_id": target_account.pk if target_account is not None else None,
        }, separators=(",", ":"))
        response.set_signed_cookie(
            _OPERATION_COOKIE, value, salt=_OPERATION_COOKIE_SALT, max_age=settings.SESSION_COOKIE_AGE,
            path=settings.SESSION_COOKIE_PATH, secure=settings.SESSION_COOKIE_SECURE, httponly=True, samesite="Lax",
        )

class CategoryDetailView(LedgerView):
    """Edit a category and its user link independently from its operations."""

    http_method_names = ["get", "head", "post"]
    varies_on_htmx = True

    def get(self, request: HttpRequest, category_id: int | None = None) -> HttpResponse:
        """Show the creation or edit form."""
        return self._show_category(category_id=category_id)

    def post(self, request: HttpRequest, category_id: int | None = None) -> HttpResponse:
        """Save the category or show validation errors."""
        return self._show_category(category_id=category_id, data=request.POST)

    def _get_category(self, category_id: int) -> Category:
        return get_object_or_404(self.book.categories, pk=category_id)

    def _show_category(self, *, category_id: int | None, data: QueryDict | None = None) -> HttpResponse:
        category = None
        initial: dict[str, Any] = {"kind": Category.Kind.EXPENSE}

        if category_id is not None:
            category = self._get_category(category_id)
            initial = {
                "name": category.name, "kind": category.kind, "parent": category.parent_id,
                "user": category.user_id, "accepts_operations": category.accepts_operations,
            }

        elif parent_id := self.request.GET.get("parent"):

            try:
                parent = self._get_category(int(parent_id))

            except ValueError:
                raise Http404 from None

            initial = {"kind": parent.kind, "parent": parent.pk}

        form = CategoryForm(book=self.book, actor=self.request.user, category=category, initial=initial, data=data)

        if data is not None and form.is_valid():
            try:
                saved = ChartOfAccounts.save_category(book=self.book, category=category, **form.cleaned_data)

            except ValidationError as error:
                form.add_error(None, error.messages)

            else:
                target = reverse("deneg:category_branch", args=[saved.pk])

                if self.is_dialog():
                    response = AjaxResponse(HttpResponse())
                    response.set_location(
                        target, target="#branch-operations", swap="innerHTML show:none",
                        push="false" if self.request.ajax.url == self.request.build_absolute_uri(target) else "true",
                    )
                    response.trigger_event(name="deneg:close-action-dialog")
                    return response

                if self.is_partial():
                    response = AjaxResponse(HttpResponse())
                    response.redirect = target
                    return response

                return redirect(target)

        context = {"form": form, "category": category, "dialog": self.is_partial(), "action": self.request.get_full_path()}

        if self.is_partial():
            return render(self.request, "deneg/partials/category_form.html", context)

        return render(self.request, "deneg/category_form.html", context)

class CategoryDeleteView(LedgerView):
    """Confirm and delete an empty category in the active book."""

    http_method_names = ["get", "head", "post"]
    varies_on_htmx = True

    def get(self, request: HttpRequest, category_id: int) -> HttpResponse:
        """Show the confirmation without deleting anything."""
        return self._show_delete(category_id)

    def post(self, request: HttpRequest, category_id: int) -> HttpResponse:
        """Delete the category only after confirmation."""
        return self._show_delete(category_id, confirmed=request.POST.get("confirm") == "yes")

    def _show_delete(self, category_id: int, *, confirmed: bool = False) -> HttpResponse:
        category = get_object_or_404(self.book.categories.select_related("parent"), pk=category_id)
        notice = ""

        if confirmed:

            try:
                ChartOfAccounts.delete_category(book=self.book, category=category)

            except ValidationError as error:
                notice = error.messages[0]

            else:
                messages.success(self.request, _("Category deleted."))
                parent = category.parent
                target = (
                    reverse("deneg:category_branch", args=[parent.pk])
                    if parent is not None and parent.book_id == self.book.pk else reverse("deneg:categories")
                )

                if self.is_dialog():
                    response = AjaxResponse(HttpResponse())
                    response.redirect = target
                    return response

                return redirect(target)

        dialog = self.is_dialog()
        context = {
            "category": category, "dialog": dialog, "confirm_delete": True,
            "can_delete": not notice and category.is_empty(), "notice": notice,
        }
        template = "deneg/partials/category_delete.html" if dialog else "deneg/category_form.html"
        return render(self.request, template, context)
