from collections.abc import Callable
from unittest.mock import Mock, call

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
    notify_ready = Mock()
    monkeypatch.setattr(server_module, "Server", Mock(return_value=server))
    monkeypatch.setattr(serve, "Environment", lambda: {})
    monkeypatch.setattr(serve.uma, "systemd_notify_ready", notify_ready)

    with pytest.raises(CommandError, match="Address already in use"):
        command_run("serve")

    server.stop.assert_called_once_with()
    notify_ready.assert_not_called()

def test_serve_notifies_systemd_after_binding(command_run: Callable[..., str | None], monkeypatch: pytest.MonkeyPatch) -> None:
    server = Mock()
    server_factory = Mock(return_value=server)
    server.socket.getsockname.return_value = ("127.0.0.2", 8123)
    monkeypatch.setattr(serve.uma, "systemd_notify_ready", server.notify_ready)
    monkeypatch.setattr(server_module, "Server", server_factory)
    monkeypatch.setattr(serve, "Environment", lambda: {"DENEG_HOST": "127.0.0.2", "DENEG_PORT": "8123"})

    command_run("serve")

    server_factory.assert_called_once()
    assert server_factory.call_args.args[0] == ("127.0.0.2", 8123)
    server.assert_has_calls([call.prepare(), call.socket.getsockname(), call.notify_ready(), call.serve(), call.stop()])
