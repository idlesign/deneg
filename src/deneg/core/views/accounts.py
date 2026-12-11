from itertools import chain

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext_lazy as _

from ..forms.accounts import AccountForm
from ..models import User
from ..services.ledger import ChartOfAccounts
from ..services.queries import LedgerQueries
from ..services.reports import LedgerReports
from .base import LedgerView

class AccountListView(LedgerView):
    """Show all monetary accounts without using user links as access rules."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the accounts and totals from the same balances."""
        balances = LedgerReports.get_accounts_with_balances(book=self.book)
        accounts = sorted(
            LedgerQueries.annotate_account_links(balances, user=request.user),
            key=lambda account: (account.name.casefold(), account.pk),
        )
        return render(request, "deneg/accounts.html", {
            "accounts": accounts,
            "balance_totals": LedgerReports.summarize_balances(accounts),
        })

class AccountDetailView(LedgerView):
    """Create accounts and edit their details without changing the balance directly."""

    http_method_names = ["get", "head", "post"]

    def get(self, request: HttpRequest, account_id: int | None = None) -> HttpResponse:
        """Show the creation form or the selected account's details."""
        return self._show_account(account_id=account_id)

    def post(self, request: HttpRequest, account_id: int | None = None) -> HttpResponse:
        """Save the account or show validation errors."""
        return self._show_account(account_id=account_id, data=request.POST)

    def _show_account(self, *, account_id: int | None, data: QueryDict | None = None) -> HttpResponse:
        account = None

        if account_id is None:
            actor = self.request.user
            initial = {"currency": settings.DEFAULT_CURRENCY, "users": [] if actor.is_superuser else [actor.pk]}

        else:
            accounts = LedgerReports.get_accounts_with_balances(book=self.book)
            account = get_object_or_404(accounts, pk=account_id)
            initial = {
                "name": account.name, "currency": account.currency_id, "status": account.status,
                "users": list(account.users.all()),
            }

        form = AccountForm(
            initial=initial, data=data, has_operations=account is not None and account.has_operations(),
        )

        if data is not None and form.is_valid():
            fields = form.cleaned_data.copy()

            if account is not None:
                # The UI does not offer these users, but editing visible links must not remove them.
                hidden_users = User.objects.filter(is_superuser=True, accounts=account)
                fields["users"] = chain(fields["users"], hidden_users)

            try:
                saved = ChartOfAccounts.save_account(book=self.book, account=account, **fields)

            except ValidationError as error:
                form.add_error(None, error.messages)

            else:
                messages.success(self.request, _("Account saved."))
                return redirect("deneg:account_edit", account_id=saved.pk)

        return render(self.request, "deneg/account_detail.html", {"form": form, "account": account})
