from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import ip_address
from signal import SIGTERM, default_int_handler, signal
from socket import AF_UNIX, SOCK_DGRAM, socket
from ssl import TLSVersion
from wsgiref.types import WSGIApplication

from cheroot.ssl.builtin import BuiltinSSLAdapter
from cheroot.wsgi import Server

class ServerConfigurationError(ValueError):
    """Report invalid listener or TLS settings."""

class LedgerServer:
    """Validate server settings and manage the listener's lifetime."""

    def __init__(
        self,
        *,
        host: str,
        port: str,
        certificate: str | None,
        key: str | None,
        debug: bool,
        session_cookie_secure: bool,
        csrf_cookie_secure: bool,
    ) -> None:

        try:
            address = ip_address(host)
            port_number = int(port)

        except ValueError as error:
            raise ServerConfigurationError(
                "Set DENEG_HOST to an IP address and DENEG_PORT to a port number.",
            ) from error

        if not 0 <= port_number <= 65535:
            raise ServerConfigurationError("DENEG_PORT must be between 0 and 65535.")

        if bool(certificate) != bool(key):
            raise ServerConfigurationError("Set both DENEG_TLS_CERT and DENEG_TLS_KEY for HTTPS.")

        if not address.is_loopback and (not certificate or debug or not (session_cookie_secure and csrf_cookie_secure)):
            raise ServerConfigurationError("Network access requires HTTPS, DEBUG off, and secure session and CSRF cookies.")

        if not certificate and (session_cookie_secure or csrf_cookie_secure):
            raise ServerConfigurationError("Configure HTTPS when secure session or CSRF cookies are enabled.")

        self._host = address
        self._port = port_number
        self._certificate = certificate
        self._key = key

    @contextmanager
    def listen(self, application: WSGIApplication, *, notify_address: str | None = None) -> Iterator[tuple[Server, str]]:
        """Bind the socket, notify systemd, and release the listener when done."""
        host = self._host
        server = Server((f"{host}", self._port), application)
        previous_handler = signal(SIGTERM, default_int_handler)

        try:
            certificate = self._certificate
            key = self._key

            if certificate and key:
                adapter = BuiltinSSLAdapter(certificate, key, private_key_password="")
                adapter.context.minimum_version = TLSVersion.TLSv1_2
                server.ssl_adapter = adapter

            server.prepare()
            self._notify_systemd(notify_address)
            scheme = "https" if certificate else "http"
            authority = f"[{host}]" if host.version == 6 else f"{host}"
            bound_port = server.socket.getsockname()[1]
            yield server, f"{scheme}://{authority}:{bound_port}/"

        finally:
            signal(SIGTERM, previous_handler)
            server.stop()

    @staticmethod
    def _notify_systemd(address: str | None) -> None:

        if not address:
            return

        target = f"\0{address[1:]}" if address.startswith("@") else address

        with socket(AF_UNIX, SOCK_DGRAM) as notifier:
            notifier.sendto(b"READY=1", target)
