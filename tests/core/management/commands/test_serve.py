from collections.abc import Callable
from unittest.mock import MagicMock, Mock

import pytest
from django.core.management.base import CommandError

from deneg import server as server_module
from deneg.core.management.commands import serve

@pytest.mark.parametrize(("environment", "message"), [
    pytest.param({"DENEG_HOST": "0.0.0.0"}, "Network access requires HTTPS", id="plaintext-network"),
    pytest.param(
        {"DENEG_HOST": "::", "DENEG_TLS_CERT": "cert.pem", "DENEG_TLS_KEY": "key.pem"},
        "secure session and CSRF cookies", id="insecure-cookies-on-network",
    ),
    pytest.param({"DENEG_TLS_CERT": "cert.pem"}, "Set both DENEG_TLS_CERT and DENEG_TLS_KEY", id="missing-key"),
])
def test_serve_rejects_unsafe_configuration(
    command_run: Callable[..., str | None], environment: dict[str, str], message: str, monkeypatch: pytest.MonkeyPatch,
) -> None:

    for name in ("DENEG_HOST", "DENEG_PORT", "DENEG_TLS_CERT", "DENEG_TLS_KEY"):
        monkeypatch.delenv(name, raising=False)

    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(CommandError, match=message):
        command_run("serve")

def test_serve_reports_a_bind_failure(command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch) -> None:
    server = Mock()
    server.prepare.side_effect = OSError("Address already in use")
    notify_socket = Mock()
    monkeypatch.setattr(server_module, "Server", Mock(return_value=server))
    monkeypatch.setattr(serve, "Environment", lambda: {})
    monkeypatch.setattr(server_module, "socket", notify_socket)
    monkeypatch.setenv("NOTIFY_SOCKET", "/run/systemd/notify")

    with pytest.raises(CommandError, match="Address already in use"):
        command_run("serve")

    server.stop.assert_called_once_with()
    notify_socket.assert_not_called()

def test_serve_notifies_systemd_after_binding(command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch) -> None:
    server = Mock()
    server_factory = Mock(return_value=server)
    server.socket.getsockname.return_value = ("127.0.0.2", 8123)
    notify_socket = MagicMock()
    notifier = notify_socket.return_value.__enter__.return_value

    def send_ready(message: bytes, address: str) -> None:
        server.prepare.assert_called_once_with()
        server.serve.assert_not_called()
        assert message == b"READY=1"
        assert address == "\0deneg-notify"

    notifier.sendto.side_effect = send_ready
    monkeypatch.setattr(server_module, "Server", server_factory)
    monkeypatch.setattr(serve, "Environment", lambda: {"DENEG_HOST": "127.0.0.2", "DENEG_PORT": "8123"})
    monkeypatch.setattr(server_module, "socket", notify_socket)
    monkeypatch.setenv("NOTIFY_SOCKET", "@deneg-notify")

    command_run("serve")

    server_factory.assert_called_once()
    assert server_factory.call_args.args[0] == ("127.0.0.2", 8123)
    notifier.sendto.assert_called_once()
    server.serve.assert_called_once_with()
    server.stop.assert_called_once_with()
