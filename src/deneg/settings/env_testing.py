from .sub_database import get_sqlite_database

SECRET_KEY = "deneg-testing-only-key"
ALLOWED_HOSTS = ["testserver", "localhost"]
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
TIME_ZONE = "Asia/Novosibirsk"
DATABASES = {"default": get_sqlite_database(":memory:")}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
