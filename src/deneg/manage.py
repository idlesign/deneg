import sys
from os import environ

from django.core.management import execute_from_command_line

def main(arguments: list[str] | None = None) -> None:
    """Run Django's management commands."""
    environ.setdefault("DJANGO_SETTINGS_MODULE", "deneg.settings")
    execute_from_command_line(arguments)

def bootstrap() -> None:
    """Run the ledger's first-use setup."""
    main(["deneg", "bootstrap", *sys.argv[1:]])

if __name__ == "__main__":
    main()
