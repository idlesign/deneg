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
    help = "Apply migrations and create the initial book, currency, and regular user."

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Choose the currency and initial regular user's username."""
        parser.add_argument("--username", default="user", help="Username for the regular user. Defaults to user.")
        parser.add_argument(
            "--currency", default=settings.DEFAULT_CURRENCY, help="Currency code. Defaults to DENEG_DEFAULT_CURRENCY or RUB.",
        )

    @no_translations
    def handle(self, *args: Any, **options: Any) -> None:
        """Initialize the ledger without changing an existing user's password or privileges."""

        try:
            initialization = LedgerInitialization(username=options["username"], currency_code=options["currency"])
            initialization.prepare_storage()
            call_command(
                "migrate", interactive=False, verbosity=options["verbosity"], stdout=self.stdout, stderr=self.stderr,
            )
            initialization.ensure_defaults()

            if initialization.has_user():
                self.stdout.write("The user already exists and was left unchanged.")
                return

            initialization.create_user(password=self._read_password())

        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from None

        self.stdout.write(self.style.SUCCESS("Regular user created."))

    @staticmethod
    def _read_password() -> str:
        # Envbox loads runtime env files when the settings module is selected.
        if password := Environment().get("DENEG_INIT_PASSWORD", ""):
            return password

        if not sys.stdin.isatty():
            raise CommandError("Set DENEG_INIT_PASSWORD or run deneg-bootstrap in an interactive terminal.")

        try:

            with catch_warnings():
                simplefilter("error", GetPassWarning)
                password = getpass("Password: ")
                repeated = getpass("Repeat password: ")

        except (EOFError, GetPassWarning, KeyboardInterrupt, OSError):
            raise CommandError("Could not securely read the password.") from None

        if not password or password != repeated:
            raise CommandError("Enter matching, nonempty passwords.")

        return password
