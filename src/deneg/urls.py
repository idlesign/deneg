from django.urls import include, path
from django.views.generic import RedirectView

from .core.views.accounts import AccountDetailView, AccountListView
from .core.views.auth import AuthViews
from .core.views.backups import BackupDownloadView, BackupView
from .core.views.categories import CategoryDeleteView, CategoryDetailView, CategoryTreeView
from .core.views.operations import (
    AccountOpeningView, OperationSuggestionsView, OperationDeleteView, OperationDescriptionView, OperationEditView,
)
from .core.views.report import ReportView
from .core.views.settings import BookSettingsView, CurrencyDetailView, SettingsView
from .core.views.users import UserDetailView, UserListView

app_name = "deneg"

urlpatterns = [
    path("", include(([
        path("", RedirectView.as_view(pattern_name="deneg:categories"), name="home"),
        path("signin/", AuthViews.sign_in, name="signin"),
        path("signout/", AuthViews.sign_out, name="signout"),
        path("operations/", include([
            path("suggestions/", OperationSuggestionsView.as_view(), name="operation_suggestions"),
            path("<int:operation_id>/", include([
                path("edit/", OperationEditView.as_view(), name="operation_edit"),
                path("description/", OperationDescriptionView.as_view(), name="operation_description"),
                path("delete/", OperationDeleteView.as_view(), name="operation_delete"),
            ])),
        ])),
        path("categories/", include([
            path("", CategoryTreeView.as_view(), name="categories"),
            path("transfers/", CategoryTreeView.as_view(), {"transfers": True}, name="transfers"),
            path("new/", CategoryDetailView.as_view(), name="category_create"),
            path("<int:category_id>/", include([
                path("", CategoryTreeView.as_view(), name="category_branch"),
                path("edit/", CategoryDetailView.as_view(), name="category_edit"),
                path("delete/", CategoryDeleteView.as_view(), name="category_delete"),
            ])),
        ])),
        path("accounts/", include([
            path("", AccountListView.as_view(), name="accounts"),
            path("new/", AccountDetailView.as_view(), name="account_create"),
            path("<int:account_id>/", include([
                path("", AccountDetailView.as_view(), name="account_edit"),
                path("opening/", AccountOpeningView.as_view(), name="account_opening"),
            ])),
        ])),
        path("report/", ReportView.as_view(), name="report"),
        path("settings/", include([
            path("", SettingsView.as_view(), name="settings"),
            path("backups/", include([
                path("", BackupView.as_view(), name="backups"),
                path("<str:name>/", BackupDownloadView.as_view(), name="backup_download"),
            ])),
            path("books/<int:book_id>/", BookSettingsView.as_view(), name="book_settings"),
            path("currencies/", include([
                path("new/", CurrencyDetailView.as_view(), name="currency_create"),
                path("<str:code>/", CurrencyDetailView.as_view(), name="currency_edit"),
            ])),
        ])),
        path("users/", include([
            path("", UserListView.as_view(), name="users"),
            path("new/", UserDetailView.as_view(), name="user_create"),
            path("<int:user_id>/edit/", UserDetailView.as_view(), name="user_edit"),
        ])),
    ], app_name))),
]
