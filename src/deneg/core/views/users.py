from django.contrib import messages
from django.contrib.auth.mixins import UserPassesTestMixin
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.debug import sensitive_post_parameters

from ..forms.users import AddUserForm, EditUserForm
from ..models import User
from .base import LedgerView

class SuperuserView(UserPassesTestMixin, LedgerView):
    """Restrict user management to superusers, not merely staff."""

    def test_func(self) -> bool:
        return self.request.user.is_superuser

class UserListView(SuperuserView):
    """Show the user directory."""

    def get(self, request: HttpRequest) -> HttpResponse:
        return render(request, "deneg/users.html", {"members": User.objects.order_by("username", "pk")})

@method_decorator(sensitive_post_parameters("password1", "password2"), name="dispatch")
class UserDetailView(SuperuserView):
    """Add regular users and manage existing users' names and activity."""

    http_method_names = ["get", "head", "post"]

    def get(self, request: HttpRequest, user_id: int | None = None) -> HttpResponse:
        return self._show_form(user_id)

    def post(self, request: HttpRequest, user_id: int | None = None) -> HttpResponse:
        return self._show_form(user_id, data=request.POST)

    def _show_form(self, user_id: int | None, *, data: QueryDict | None = None) -> HttpResponse:
        profile = None
        form: AddUserForm | EditUserForm

        if user_id is None:
            form = AddUserForm(data=data)

        else:
            profile = get_object_or_404(User, pk=user_id)
            form = EditUserForm(instance=profile, data=data, allow_deactivation=profile.pk != self.request.user.pk)

        if data is not None and form.is_valid():

            if profile is None:
                form.save()
                messages.success(self.request, _("User added."))

            else:
                saved = form.save(commit=False)
                saved.save(update_fields=form.changed_data)
                messages.success(self.request, _("User saved."))

            return redirect("deneg:users")

        return render(self.request, "deneg/user_form.html", {"form": form, "profile": profile})
