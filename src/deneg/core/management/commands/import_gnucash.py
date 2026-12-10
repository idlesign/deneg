from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from ...imports.ledger import GnuCashImporter
from ...models import Book, User
from ...services.queries import LedgerQueries

class Command(BaseCommand):
    help = "Preview a GnuCash file or import it into the empty book."

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Require a local file and an explicit author; write only on confirmation."""
        parser.add_argument("file", type=Path)
        parser.add_argument("--user", required=True, help="Username to record as the author of the operations.")
        parser.add_argument("--confirm", action="store_true", help="Write the parsed operations instead of previewing.")

    def handle(self, *args: Any, **options: Any) -> None:
        """Validate the source and only change the ledger with explicit confirmation."""

        try:
            book = LedgerQueries.get_book()

        except Book.DoesNotExist:
            raise CommandError("No book exists. Run deneg-bootstrap first.") from None

        except Book.MultipleObjectsReturned:
            raise CommandError("More than one book exists. Import requires exactly one book.") from None

        actor = User.objects.filter(username=options["user"], is_active=True).first()

        if actor is None:
            raise CommandError("Choose an existing active user.")

        try:

            if options["confirm"]:
                overview = GnuCashImporter.import_gnucash_book(book=book, actor=actor, path=options["file"])

            else:
                overview = GnuCashImporter.inspect_gnucash_import(book=book, path=options["file"])

        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error

        except OSError as error:
            raise CommandError("Could not read the GnuCash file.") from error

        status = "Imported" if options["confirm"] else "Preview only; use --confirm to import"
        self.stdout.write(
            f"{status}. Accounts: {overview.account_count}; "
            f"operations: {overview.operation_count}; skipped: {overview.skipped_count}."
        )
