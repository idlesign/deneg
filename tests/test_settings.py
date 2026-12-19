import subprocess
import sys
from pathlib import Path

import pytest

def run_settings_check(tmp_path: Path, code: str, **environment: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from django.conf import settings\n" + code],
        cwd=tmp_path,
        env={"DJANGO_SETTINGS_MODULE": "deneg.settings", **environment},
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )

def test_development_loads_files_with_process_overrides(tmp_path: Path) -> None:
    (tmp_path / "environment").write_text("production\n")
    (tmp_path / ".env").write_text("DENEG_DB_NAME=from_base\nDENEG_DB_PORT=1111\n")
    (tmp_path / ".env.development").write_text("DENEG_DB_NAME=from_profile\nDENEG_DB_PORT=2222\n")
    (tmp_path / ".env.development.local").write_text("DENEG_DB_NAME=from_local\nDENEG_DEFAULT_CURRENCY=usd\n")

    result = run_settings_check(tmp_path, """
assert settings.DEBUG
assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql"
assert settings.DATABASES["default"]["NAME"] == "from_local"
assert settings.DATABASES["default"]["PORT"] == "3333"
assert settings.DEFAULT_CURRENCY == "USD"
""", DENEG_DB_PORT="3333")

    assert result.returncode == 0, result.stderr

def test_development_defaults_to_a_sqlite_file_without_creating_it(tmp_path: Path) -> None:

    result = run_settings_check(tmp_path, """
from pathlib import Path

database = settings.DATABASES["default"]
assert settings.DEBUG
assert settings.DEFAULT_CURRENCY == "RUB"
assert database["ENGINE"] == "django.db.backends.sqlite3"
assert database["NAME"] == Path.cwd() / "var" / "deneg.sqlite3"
""")

    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "var").exists()

def test_sqlite_filename_takes_precedence_over_postgresql_connection_options(tmp_path: Path) -> None:

    result = run_settings_check(tmp_path, """
from pathlib import Path

database = settings.DATABASES["default"]
assert database["ENGINE"] == "django.db.backends.sqlite3"
assert database["NAME"] == Path.cwd() / "data" / "ledger.sqlite3"
""", DENEG_DB_NAME="data/ledger.sqlite3", DENEG_DB_HOST="postgres.example.test")

    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "data").exists()

def test_empty_database_name_is_rejected(tmp_path: Path) -> None:

    result = run_settings_check(tmp_path, "settings.DATABASES", DENEG_DB_NAME="")

    assert result.returncode != 0
    assert "Set DENEG_DB_NAME to a .sqlite3 path or a PostgreSQL database name." in result.stderr

def test_production_requires_secret_before_starting(tmp_path: Path) -> None:
    (tmp_path / ".env.development").write_text("DENEG_SECRET_KEY=" + "x" * 50 + "\n")

    result = run_settings_check(tmp_path, "settings.DEBUG", PYTHON_ENV="production")

    assert result.returncode != 0
    assert "Set DENEG_SECRET_KEY in the environment or an Envbox file." in result.stderr

def test_production_loads_configuration_without_enabling_debug(tmp_path: Path) -> None:
    (tmp_path / ".env.production").write_text(
        "DENEG_SECRET_KEY=" + "x" * 50 + "\n"
        "DENEG_ALLOWED_HOSTS=ledger.example.test,192.168.10.17,::1\n"
        "DENEG_TLS_CERT=cert.pem\nDENEG_TLS_KEY=key.pem\n"
        "DENEG_DB_NAME=fixture\nDENEG_DB_USER=fixture\nDENEG_DB_PASSWORD=fixture\n"
        "DENEG_DB_HOST=postgres.example.test\nDENEG_STORAGE_DIR=storage\n"
    )

    result = run_settings_check(tmp_path, """
from django.http import HttpRequest

assert not settings.DEBUG
assert settings.CSRF_COOKIE_SECURE and settings.SESSION_COOKIE_SECURE
request = HttpRequest()
request.META["HTTP_HOST"] = "192.168.10.17:8443"
assert request.get_host() == "192.168.10.17:8443"
request.META["HTTP_HOST"] = "[::1]:8443"
assert request.get_host() == "[::1]:8443"
assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql"
assert settings.DATABASES["default"]["HOST"] == "postgres.example.test"
""", PYTHON_ENV="production")

    assert result.returncode == 0, result.stderr

@pytest.mark.parametrize(("configuration", "secure"), [
    pytest.param("", False, id="default-loopback"),
    pytest.param("DENEG_HOST=::1\n", False, id="ipv6-loopback"),
    pytest.param("DENEG_HOST=0.0.0.0\n", True, id="non-loopback"),
    pytest.param("DENEG_TLS_CERT=cert.pem\n", True, id="partial-tls-configuration"),
])
def test_production_only_disables_secure_cookies_for_loopback_http(
    tmp_path: Path, configuration: str, secure: bool,
) -> None:
    (tmp_path / ".env.production").write_text(
        "DENEG_SECRET_KEY=" + "x" * 50 + "\n"
        "DENEG_ALLOWED_HOSTS=localhost\nDENEG_STORAGE_DIR=storage\n"
        + configuration
    )

    result = run_settings_check(tmp_path, f"""
assert settings.SESSION_COOKIE_SECURE is {secure}
assert settings.CSRF_COOKIE_SECURE is {secure}
""", PYTHON_ENV="production")

    assert result.returncode == 0, result.stderr

def test_testing_does_not_load_env_files(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("DENEG_TIME_ZONE=UTC\nDENEG_DB_NAME=not_a_test_database\n")
    (tmp_path / ".env.testing").write_text("DENEG_STORAGE_DIR=not_a_test_directory\n")

    result = run_settings_check(tmp_path, """
from os import environ

assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
assert settings.DATABASES["default"]["NAME"] == ":memory:"
assert settings.TIME_ZONE == "Asia/Novosibirsk"
assert "DENEG_DB_NAME" not in environ
assert "DENEG_STORAGE_DIR" not in environ
""", PYTHON_ENV="testing")

    assert result.returncode == 0, result.stderr
