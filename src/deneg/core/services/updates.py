from dataclasses import dataclass

from django.utils.translation import gettext as _
from upmyapp_client import RequestState, UmaError
from upmyapp_client.toolbox import uma

from ... import VERSION

@dataclass(frozen=True)
class UpdateStatus:
    """The update panel follows one UMA request at a time."""

    version: str = VERSION
    enabled: bool = False
    pending_id: str = ""
    checking: bool = False
    result: str = ""
    available: str | None = None
    detail: str = ""

def get_update_status(operation: str = "") -> UpdateStatus | None:
    """Read the requested operation unless updates are explicitly disabled."""
    diagnostics = uma.get_diagnostics()
    restrictions = diagnostics["restrictions"]["update"]

    if "update_disabled" in restrictions:
        return None

    version = diagnostics["version_installed"] or VERSION
    operations = diagnostics["operations"]
    latest = next(iter(operations), None)

    if "operation_recovery_required" in restrictions:
        detail = _("Manual recovery required.")

        if latest and (message := latest["result"]["msg"]):
            detail = f"{detail} {message}"

        return UpdateStatus(version=version, result="failed", detail=detail)

    if "update_invalid_policy" in restrictions:
        return UpdateStatus(version=version, result="failed", detail=_("Invalid UMA policy."))

    current = latest

    if operation:
        current = next((item for item in operations if item["id"] == operation), None)

        if current is None:
            raise UmaError("Unknown operation")

    enabled = not restrictions

    if not current or current["action"] not in {"update", "update_check"}:
        return UpdateStatus(version=version, enabled=enabled)

    state = RequestState(current)
    checking = current["action"] == "update_check"

    if state.is_running:
        return UpdateStatus(version=version, pending_id=current["id"], checking=checking)

    if state.is_failed:
        return UpdateStatus(
            version=version, enabled=enabled, checking=checking, result="failed", detail=f"{state.stage}: {state.msg}",
        )

    if state.is_cancelled:
        return UpdateStatus(version=version, enabled=enabled, result="cancelled")

    if state.is_successful and (checking or not state.version_new):
        return UpdateStatus(version=version, enabled=enabled, result="checked", available=state.version_new)

    return UpdateStatus(version=version, enabled=enabled, result="success" if state.is_successful else "")
