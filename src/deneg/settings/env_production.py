from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from envbox import Environment

from .sub_database import get_databases

_environment = Environment()

def _require_env(name: str) -> str:
    value = _environment.get(name, "")

    if not value.strip():
        raise ImproperlyConfigured(f"Set {name} in the environment or an Envbox file.")

    return value

SECRET_KEY = _require_env("DENEG_SECRET_KEY")

if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("DENEG_SECRET_KEY must have at least 50 characters.")

ALLOWED_HOSTS = [host.strip() for host in _require_env("DENEG_ALLOWED_HOSTS").split(",") if host.strip()]

if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("DENEG_ALLOWED_HOSTS must name explicit hosts.")

if _environment.get("DENEG_LOCAL_HTTP") == "1":
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False

_storage_dir = Path(_require_env("DENEG_STORAGE_DIR")).expanduser().resolve()
TIME_ZONE = _environment.get("DENEG_TIME_ZONE", "UTC")
STATIC_ROOT = _storage_dir / "staticfiles"
DATABASES = get_databases(_storage_dir, postgres_defaults={"PORT": "5432"})
