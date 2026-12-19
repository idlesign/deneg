from ipaddress import ip_address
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

# Django compares IPv6 literals including the brackets from the Host header.
_hosts = (host.strip() for host in _require_env("DENEG_ALLOWED_HOSTS").split(","))
ALLOWED_HOSTS = [f"[{host}]" if host.count(":") > 1 and not host.startswith("[") else host for host in _hosts if host]

if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("DENEG_ALLOWED_HOSTS must name explicit hosts.")

try:
    _loopback = ip_address(_environment.get("DENEG_HOST", "127.0.0.1")).is_loopback

except ValueError:
    _loopback = False

_tls_configured = bool(_environment.get("DENEG_TLS_CERT") or _environment.get("DENEG_TLS_KEY"))
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = _tls_configured or not _loopback

DENEG_STORAGE_DIR = Path(_require_env("DENEG_STORAGE_DIR")).expanduser().resolve()
TIME_ZONE = _environment.get("DENEG_TIME_ZONE", "UTC")
STATIC_ROOT = DENEG_STORAGE_DIR / "staticfiles"
DATABASES = get_databases(DENEG_STORAGE_DIR, postgres_defaults={"PORT": "5432"})
