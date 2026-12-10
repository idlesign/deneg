from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _

class CoreConfig(AppConfig):
    """Configure the accounting application."""

    name = "deneg.core"
    verbose_name = _("Ledger")
