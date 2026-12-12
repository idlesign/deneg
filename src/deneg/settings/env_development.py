from pathlib import Path

from envbox import Environment

from .sub_database import get_databases

_environment = Environment()
DENEG_STORAGE_DIR = Path(_environment.get("DENEG_STORAGE_DIR", "var")).expanduser().resolve()

DEBUG = True
SECRET_KEY = "deneg-development-only-key"
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
TIME_ZONE = _environment.get("DENEG_TIME_ZONE", "Asia/Novosibirsk")
STATIC_ROOT = DENEG_STORAGE_DIR / "staticfiles"

DATABASES = get_databases(DENEG_STORAGE_DIR, postgres_defaults={
    "USER": "deneg",
    "PASSWORD": "deneg",
    "HOST": "127.0.0.1",
    "PORT": "54328",
})
