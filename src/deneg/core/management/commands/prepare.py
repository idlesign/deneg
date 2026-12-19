from argparse import ArgumentParser
from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand

class Command(BaseCommand):
    help = "Prepare the database and static files before starting a new release."

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Enable first-use setup only for a new installation."""
        parser.add_argument("--bootstrap", action="store_true", help="Set up the ledger if there are no users.")

    def handle(self, *args: Any, **options: Any) -> None:
        """Run migrations once, either as part of bootstrap or directly."""
        output = {"verbosity": options["verbosity"], "stdout": self.stdout, "stderr": self.stderr}

        if options["bootstrap"]:
            call_command("bootstrap", if_empty=True, **output)

        else:
            call_command("migrate", interactive=False, **output)

        call_command("collectstatic", interactive=False, **output)
