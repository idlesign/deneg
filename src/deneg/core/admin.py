from typing import Any

from admirarchy.toolbox import AdjacencyList, HierarchicalModelAdmin
from admirarchy.utils import HierarchicalChangeList
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import ValidationError
from django.db.models import Count, QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404

from .forms.categories import CATEGORY_KINDS, AdminCategoryForm
from .models import Category, User
from .services.ledger import ChartOfAccounts

admin.site.register(User, UserAdmin)

class CategoryChangeList(HierarchicalChangeList):
    """Keep the current parent in links without exposing it as a Django lookup."""

    parent_category: Category | None = None

    def get_query_string(self, new_params: dict[str, Any] | None = None, remove: list[str] | None = None) -> str:
        params = dict(new_params or {})

        if self.parent_category is not None:
            params.setdefault(AdjacencyList.PARENT_ID_QS_PARAM, self.parent_category.pk)

        return super().get_query_string(params, remove)

class ScopedCategoryTree(AdjacencyList):
    """Use the current changelist as the state and visibility boundary of the tree."""

    def hook_change_view(
        self, model_admin: HierarchicalModelAdmin, view_args: tuple[Any, ...], view_kwargs: dict[str, Any],
    ) -> None:
        """Keep the validated parent dropdown, not an unrestricted raw account lookup."""

    def hook_get_queryset(self, changelist: CategoryChangeList, request: HttpRequest) -> None:
        """Resolve the requested parent only among the current book's categories."""

        if parent_key := self.get_pid_from_request(changelist, request):

            try:
                parent_id = Category._meta.pk.to_python(parent_key)

            except ValidationError as error:
                raise Http404 from error

            changelist.parent_category = get_object_or_404(changelist.root_queryset, pk=parent_id)

    def hook_filter_queryset(
        self, changelist: CategoryChangeList, query_set: QuerySet[Category],
    ) -> QuerySet[Category]:
        """At each level, show only the children of the selected category."""

        if changelist.query:
            return query_set

        return query_set.filter(parent=changelist.parent_category)

    def hook_get_results(self, changelist: CategoryChangeList) -> None:
        """Populate Admirarchy's folder links from the scoped queryset."""
        rows = list(changelist.result_list)
        child_counts = dict(
            changelist.root_queryset.filter(parent_id__in=[row.pk for row in rows])
            .order_by()
            .values("parent_id")
            .annotate(total=Count("pk"))
            .values_list("parent_id", "total")
        )

        for row in rows:
            setattr(row, self.CHILD_COUNT_MODEL_ATTR, child_counts.get(row.pk, 0))

        if (parent := changelist.parent_category) is not None:
            upper_level = Category(pk=parent.parent_id)
            setattr(upper_level, self.UPPER_LEVEL_MODEL_ATTR, True)
            rows.insert(0, upper_level)

        changelist.result_list = rows

@admin.register(Category)
class CategoryAdmin(HierarchicalModelAdmin):
    """Browse and edit categories without changing accounts or operations."""

    hierarchy = ScopedCategoryTree()
    form = AdminCategoryForm
    fields = ("name", "kind", "parent", "user", "accepts_operations")
    list_display = ("name", "kind", "parent")
    search_fields = ("name",)
    list_select_related = ("parent",)
    show_facets = admin.ShowFacets.NEVER
    actions = None

    def get_queryset(self, request: HttpRequest) -> QuerySet[Category]:
        """Limit both the tree and direct change URLs to the book's categories."""
        return super().get_queryset(request).filter(book=self.form.get_book_or_404(), kind__in=CATEGORY_KINDS)

    def get_changelist(self, request: HttpRequest, **kwargs: Any) -> type[CategoryChangeList]:
        """Use the Admirarchy changelist with request-local navigation state."""
        return CategoryChangeList

    def save_model(self, request: HttpRequest, obj: Category, form: AdminCategoryForm, change: bool) -> None:
        """Make the ledger service the only category writer, including in the admin."""
        saved = ChartOfAccounts.save_category(
            book=self.form.get_book_or_404(),
            name=obj.name,
            kind=obj.kind,
            parent=obj.parent,
            category=obj if change else None,
            accepts_operations=obj.accepts_operations,
            user=obj.user,
        )
        obj.pk = saved.pk
        obj.refresh_from_db(using=saved._state.db)
        obj._state.adding = False

    def changeform_view(
        self, request: HttpRequest, object_id: str | None = None, form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        """Show service validation failures on the submitted form after rollback."""

        try:
            return super().changeform_view(request, object_id, form_url, extra_context)

        except ValidationError as error:
            request._deneg_category_errors = error.messages
            return super().changeform_view(request, object_id, form_url, extra_context)

    def get_form(
        self, request: HttpRequest, obj: Category | None = None, change: bool = False, **kwargs: Any,
    ) -> type[AdminCategoryForm]:
        """Bind service errors as form errors so a rejected POST is rendered, not replayed."""
        model_form = super().get_form(request, obj, change=change, **kwargs)

        if errors := getattr(request, "_deneg_category_errors", None):

            class RejectedCategoryForm(model_form):
                """Preserve submitted values after the accounting service rejected them."""

                def clean(self) -> dict[str, Any]:
                    super().clean()
                    raise ValidationError(errors)

            return RejectedCategoryForm

        return model_form

    def has_delete_permission(self, request: HttpRequest, obj: Category | None = None) -> bool:
        """Do not delete categories through a path that bypasses the ledger service."""
        return False
