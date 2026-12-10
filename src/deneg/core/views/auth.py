from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_http_methods
from sitegate.decorators import redirect_signedin, signin_view
from sitegate.signin_flows.classic import ClassicSignin

class DenegSignin(ClassicSignin):
    """Sign in with a username and start in the category workspace."""

    def get_redirect_to(self, request: HttpRequest) -> str:
        """Return the category workspace regardless of any supplied return parameters."""
        return reverse("deneg:categories")

class AuthViews:
    """Group SiteGate sign-in and the protected sign-out endpoint."""

    @staticmethod
    @require_http_methods(["GET", "HEAD", "POST"])
    @csrf_protect
    @redirect_signedin("deneg:categories")
    @signin_view(
        flow=DenegSignin,
        template="deneg/partials/signin_form.html",
        widget_attrs={"class": "input input-sm w-full"},
    )
    def sign_in(request: HttpRequest) -> HttpResponse:
        """Render the sign-in form or its validation errors."""
        return render(request, "deneg/signin.html")

    @staticmethod
    @require_POST
    @csrf_protect
    @login_required
    def sign_out(request: HttpRequest) -> HttpResponse:
        """End the authenticated session after a valid POST."""
        logout(request)
        return redirect("deneg:signin")
