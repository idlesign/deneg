from django.core.exceptions import ImproperlyConfigured
from envbox import DEVELOPMENT, PRODUCTION, TESTING, get_environment, import_by_environment

from . import base

try:
    _environment = get_environment(default=DEVELOPMENT, detectors=["environ"], use_envfiles=False)

except KeyError:
    _environment = None

if _environment is None or _environment.name not in {DEVELOPMENT, PRODUCTION, TESTING}:
    raise ImproperlyConfigured("Set PYTHON_ENV to development, production or testing.")

if not _environment.is_testing:
    _environment.update_from_envfiles()

DEFAULT_CURRENCY = _environment.get("DENEG_DEFAULT_CURRENCY", "RUB").strip().upper()

globals().update({name: value for name, value in vars(base).items() if name.isupper()})
import_by_environment(_environment, module_name_pattern="env_%s", package_name=__name__)
