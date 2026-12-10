from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from envbox import Environment

type DatabaseConfig = dict[str, str | Path | dict[str, str]]

def get_sqlite_database(name: str | Path) -> DatabaseConfig:
    """Reserve the writer before reading state in a write transaction."""
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": name,
        "OPTIONS": {"transaction_mode": "IMMEDIATE"},
    }

def get_databases(storage_dir: Path, *, postgres_defaults: dict[str, str]) -> dict[str, DatabaseConfig]:
    """Use SQLite for a .sqlite3 name and PostgreSQL otherwise."""
    environment = Environment()
    default_name = storage_dir / "deneg.sqlite3"
    name = environment.get("DENEG_DB_NAME", f"{default_name}")

    if not name.strip():
        raise ImproperlyConfigured("Set DENEG_DB_NAME to a .sqlite3 path or a PostgreSQL database name.")

    if name.endswith(".sqlite3"):
        return {"default": get_sqlite_database(Path(name).expanduser().resolve())}

    database: DatabaseConfig = {"ENGINE": "django.db.backends.postgresql", "NAME": name}

    for key in ("USER", "PASSWORD", "HOST", "PORT"):
        variable = f"DENEG_DB_{key}"
        value = environment.get(variable, postgres_defaults.get(key, ""))

        if key not in postgres_defaults and not value.strip():
            raise ImproperlyConfigured(f"Set {variable} in the environment or an Envbox file.")

        database[key] = value

    return {"default": database}
