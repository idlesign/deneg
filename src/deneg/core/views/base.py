from typing import Any
from urllib.parse import urlsplit

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import HttpRequest, HttpResponse
from django.urls import Resolver404, resolve, reverse
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django.utils.functional import cached_property
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from ..models import Book
from ..services.queries import LedgerQueries

class LedgerView(LoginRequiredMixin, View):
    """Keep ledger pages private and share the selected book within the request."""

    http_method_names = ["get", "head"]
    varies_on_htmx = False

    @cached_property
    def book(self) -> Book:
        """Return the active book for this request."""
        return LedgerQueries.get_book()

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        """Apply cache headers only to requests handled by the ledger view."""
        response = super().dispatch(request, *args, **kwargs)
        # Headers must land on the response the siteajax middleware returns, not on its wrapper.
        response = getattr(response, "wrapped_response", response)

        if request.user.is_authenticated and request.method.lower() in self.http_method_names:
            add_never_cache_headers(response)

            if self.varies_on_htmx:
                patch_vary_headers(response, ("HX-Request", "HX-Target"))

        return response

    def is_partial(self) -> bool:
        """Distinguish htmx updates from navigation or history restoration."""
        return self.request.ajax.for_fragment

    def is_dialog(self) -> bool:
        """Return whether the request is updating the shared action dialog."""
        return self.is_partial() and self.request.ajax.target == "action-dialog-content"

    def get_operation_return(self) -> str:
        """Return only to an internal ledger page, retaining its filters."""
        request = self.request
        data = request.POST if request.method == "POST" else request.GET
        target = data.get("return_to")

        if target and target.startswith("/") and url_has_allowed_host_and_scheme(target, allowed_hosts=set()):
            parsed = urlsplit(target)

            try:
                match = resolve(parsed.path)

            except Resolver404:
                pass

            else:

                if match.view_name in {"deneg:categories", "deneg:category_branch", "deneg:transfers"} and not parsed.fragment:
                    return target

        return reverse("deneg:categories")

class SuperuserView(UserPassesTestMixin, LedgerView):
    """Keep administration pages private to superusers."""

    def test_func(self) -> bool:
        return self.request.user.is_superuser
