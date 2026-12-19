from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application
from envbox import Environment
from upmyapp_client.toolbox import uma

from ....server import LedgerServer, ServerConfigurationError

class Command(BaseCommand):
    help = "Serve deneg in the foreground with Cheroot."

    def handle(self, *args: Any, **options: Any) -> None:
        """Run one listener until interrupted or stopped."""
        environment = Environment()

        try:
            listener = LedgerServer(
                host=environment.get("DENEG_HOST", "127.0.0.1"),
                port=environment.get("DENEG_PORT", "8000"),
                certificate=environment.get("DENEG_TLS_CERT"),
                key=environment.get("DENEG_TLS_KEY"),
                debug=settings.DEBUG,
                session_cookie_secure=settings.SESSION_COOKIE_SECURE,
                csrf_cookie_secure=settings.CSRF_COOKIE_SECURE,
            )

        except ServerConfigurationError as error:
            raise CommandError(f"{error}") from None

        try:

            with listener.listen(get_wsgi_application()) as (server, url):
                self.stderr.write(f"Listening on {url}")
                uma.systemd_notify_ready()
                server.serve()

        except KeyboardInterrupt:
            pass

        except OSError as error:
            raise CommandError(f"Unable to serve deneg: {error}") from None
