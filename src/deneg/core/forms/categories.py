from typing import Any, cast

from django import forms
from django.utils.translation import gettext_lazy as _

from ..models import Book, Category, User
from .base import CategoryField, LedgerForm

CATEGORY_KINDS = (Category.Kind.EXPENSE, Category.Kind.INCOME)

class CategoryForm(LedgerForm):
    """Edit a category without changing any of its operations."""

    name = forms.CharField(label=_("Name"), max_length=255)
    kind = forms.TypedChoiceField(label=_("Type"), coerce=int, choices=[(kind.value, kind.label) for kind in CATEGORY_KINDS])
    parent = CategoryField(label=_("Parent category"), queryset=None, required=False, empty_label=_("No parent (top level)"))
    user = forms.ModelChoiceField(
        label=_("User"), queryset=User.objects.order_by("username", "pk"), required=False, empty_label=_("Unassigned"),
    )
    accepts_operations = forms.BooleanField(label=_("Accepts operations"), required=False, initial=True)

    def __init__(self, *, book: Book, actor: User, category: Category | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        parent = cast(CategoryField, self.fields["parent"])
        parent.set_book(book, user_id=actor.pk)
        parent.widget.attrs["data-filter-kind"] = "kind"

        if category is not None:
            self.fields["kind"].disabled = True
            parent.queryset = parent.queryset.filter(kind=category.kind).exclude(pk=category.pk)

    def clean(self) -> dict[str, Any]:
        """Keep the category and its parent in the same income or expense tree."""
        data = super().clean()
        kind = data.get("kind")
        parent = data.get("parent")

        if kind and parent is not None and parent.kind != kind:
            self.add_error("parent", _("The parent category must be of the same type."))

        return data
