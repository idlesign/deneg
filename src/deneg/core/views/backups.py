from sqlite3 import Error as SQLiteError

from django.contrib import messages
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _

from ..services.backups import BackupState, SQLiteBackups
from .base import SuperuserView

def get_backup_context(backups: SQLiteBackups | None) -> dict[str, object]:
    """Read the admin block without starting a backup."""

    if backups is None:
        return {"can_backup": False}

    context: dict[str, object] = {"can_backup": True}

    try:
        job = backups.get_job()
        files = backups.list_files()

    except (OSError, SQLiteError):
        context["backup_error"] = _("Could not read the backup status.")
        return context

    context["backup_files"] = files

    if job is not None:
        context["backup_pending"] = job.state == BackupState.RUNNING

        if job.state == BackupState.FAILED:
            context["backup_error"] = _("Could not create a backup.")

    return context

def require_sqlite_backups() -> SQLiteBackups:
    """Reject backup requests for databases that do not support this feature."""
    backups = SQLiteBackups.for_default_database()

    if backups is None:
        raise Http404

    return backups

class BackupView(SuperuserView):
    """Start a background backup and return its status fragment."""

    http_method_names = ["get", "head", "post"]
    varies_on_htmx = True

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show backup progress and the list of completed copies."""
        backups = require_sqlite_backups()

        if not self.is_partial():
            return redirect("deneg:settings")

        context = get_backup_context(backups)
        return render(request, "deneg/partials/settings_backups.html", context)

    def post(self, request: HttpRequest) -> HttpResponse:
        """Request a backup without holding the HTTP connection open."""
        backups = require_sqlite_backups()
        error = ""

        try:
            backups.request_backup()

        except (OSError, SQLiteError, RuntimeError):
            error = _("Could not start a backup.")

        if not self.is_partial():

            if error:
                messages.error(request, error)

            return redirect("deneg:settings")

        context = get_backup_context(backups)

        if error:
            context["backup_error"] = error

        return render(request, "deneg/partials/settings_backups.html", context)

class BackupDownloadView(SuperuserView):
    """Stream a completed SQLite snapshot to an administrator."""

    def get(self, request: HttpRequest, name: str) -> FileResponse:
        """Download a snapshot from the private backup directory."""
        backups = require_sqlite_backups()

        try:
            source = backups.open_backup(name)

        except OSError as error:
            raise Http404 from error

        return FileResponse(source, as_attachment=True, filename=name, content_type="application/vnd.sqlite3")
