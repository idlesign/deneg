import sys
from argparse import ArgumentParser
from getpass import GetPassWarning, getpass
from typing import Any
from warnings import catch_warnings, simplefilter

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError, no_translations
from envbox import Environment

from ...services.initialization import LedgerInitialization

class Command(BaseCommand):
    help = "Apply migrations and create the initial book, currency, administrator, and regular user."
    stealth_options = ("if_empty",)

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Choose the currency and initial regular user's username."""
        parser.add_argument("--username", help="Username for the regular user. Prompt if not configured.")
        parser.add_argument(
            "--currency", default=settings.DEFAULT_CURRENCY, help="Currency code. Defaults to DENEG_DEFAULT_CURRENCY or RUB.",
        )

    @no_translations
    def handle(self, *args: Any, **options: Any) -> None:
        """Initialize the ledger without changing existing credentials or privileges."""

        try:
            initialization = LedgerInitialization(currency_code=options["currency"])
            initialization.prepare_storage()
            call_command(
                "migrate", interactive=False, verbosity=options["verbosity"], stdout=self.stdout, stderr=self.stderr,
            )

            if options.get("if_empty") and not initialization.should_initialize():
                return

            initialization.ensure_defaults()

            admin_username = initialization.ADMIN_USERNAME
            admin_password = None

            if initialization.needs_admin():
                admin_password = self._read_password(admin_username, "DENEG_ADMIN_PASSWORD")

            username = options["username"] or Environment().get("DENEG_INIT_USERNAME") or self._read_username()
            user = initialization.prepare_user(username)
            user_password = None

            if user.pk is None:
                user_password = self._read_password(user.username, "DENEG_INIT_PASSWORD")

            initialization.create_users(admin_password=admin_password, user=user, user_password=user_password)

        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from None

        if admin_password is not None:
            self.stdout.write(self.style.SUCCESS(f"Administrator {admin_username} created."))

        if user_password is not None:
            self.stdout.write(self.style.SUCCESS(f"Regular user {user.username} created."))

        else:
            self.stdout.write(f"Regular user {user.username} already exists and was left unchanged.")

    @staticmethod
    def _read_username() -> str:

        if not sys.stdin.isatty():
            raise CommandError("Set DENEG_INIT_USERNAME or pass --username for noninteractive setup.")

        try:
            return input("Username for the regular user: ")

        except (EOFError, KeyboardInterrupt, OSError):
            raise CommandError("Could not read the regular username.") from None

    @staticmethod
    def _read_password(username: str, variable: str) -> str:
        # Envbox loads runtime env files when the settings module is selected.
        if password := Environment().get(variable, ""):
            return password

        if not sys.stdin.isatty():
            raise CommandError(f"Set {variable} or run deneg-bootstrap in an interactive terminal.")

        try:

            with catch_warnings():
                simplefilter("error", GetPassWarning)
                password = getpass(f"Password for {username}: ")
                repeated = getpass(f"Repeat password for {username}: ")

        except (EOFError, GetPassWarning, KeyboardInterrupt, OSError):
            raise CommandError("Could not securely read the password.") from None

        if not password or password != repeated:
            raise CommandError("Enter matching, nonempty passwords.")

        return password
