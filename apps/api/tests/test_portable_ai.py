"""Portable configuration keeps secrets and operations inside its explicit data root."""

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[3]


def load():
    spec = importlib.util.spec_from_file_location(
        "portable_ai_tests", ROOT / "scripts/portable-ai.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("value", ["", "has space", "line\nkey", "x" * 1025, 123])
def test_invalid_key_never_writes_or_restarts(tmp_path, value):
    module = load()
    factory = SimpleNamespace(BASE=tmp_path, stop=Mock(), start=Mock())
    session = module.ConfigurationSession(factory, tmp_path / "app")
    result = session.submit({"action": "key", "key": value})
    assert "errors" in result
    assert not (tmp_path / "private/deepseek-api-key.txt").exists()
    factory.stop.assert_not_called()


def test_public_client_configuration_contains_no_secret(tmp_path):
    module = load()
    config = module.client_configuration(tmp_path / "app", tmp_path / "data")
    server = config["mcpServers"]["factoryflow-readonly"]
    assert server["command"] == str(tmp_path / "app/runtime/mcp/python.exe")
    assert server["args"][-2:] == ["--data-root", str(tmp_path / "data")]
    assert "--order-writer-credentials" not in json.dumps(config)
    assert "password" not in json.dumps(config)
    assert "key" not in json.dumps(config)


def test_unknown_action_does_not_start_services(tmp_path):
    module = load()
    factory = SimpleNamespace(BASE=tmp_path, stop=Mock(), start=Mock())
    session = module.ConfigurationSession(factory, tmp_path / "app")
    assert "errors" in session.submit({"action": "run", "command": "bad"})
    factory.stop.assert_not_called()
    factory.start.assert_not_called()


def configured_factory(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    (base / "active.json").write_text('{"id":"synthetic"}')
    root = base / "environments/synthetic"
    root.mkdir(parents=True)
    return SimpleNamespace(
        BASE=base,
        direct=lambda path: path,
        active=lambda: root,
        maintenance_lock=nullcontext,
        stop=Mock(),
        start=Mock(),
        read=lambda path: json.loads(path.read_text(encoding="utf-8")),
    )


def test_key_saved_outside_app_and_never_returned(tmp_path):
    module = load()
    factory = configured_factory(tmp_path)
    session = module.ConfigurationSession(factory, tmp_path / "app")
    secret = "synthetic-key-never-return"
    result = session.submit({"action": "key", "key": secret})
    assert result["key_configured"] is True
    assert secret not in json.dumps(result)
    assert secret not in json.dumps(session.state())
    assert (factory.BASE / "private/deepseek-api-key.txt").read_text() == secret
    factory.stop.assert_called_once_with(factory.active())
    factory.start.assert_called_once_with(factory.active())
    assert not (tmp_path / "app").exists()
    cleared = session.submit({"action": "clear-key"})
    assert cleared["key_configured"] is False
    assert not (factory.BASE / "private/deepseek-api-key.txt").exists()


def test_unowned_stop_failure_preserves_existing_key(tmp_path):
    module = load()
    factory = configured_factory(tmp_path)
    path = factory.BASE / "private/deepseek-api-key.txt"
    path.parent.mkdir()
    path.write_text("synthetic-previous-key")
    factory.stop.side_effect = ValueError("foreign process")
    result = module.ConfigurationSession(factory, tmp_path / "app").submit(
        {"action": "key", "key": "synthetic-new-key"}
    )
    assert "errors" in result
    assert path.read_text() == "synthetic-previous-key"
    factory.start.assert_not_called()


def test_restart_failure_never_claims_success_or_echoes_secret(tmp_path):
    module = load()
    factory = configured_factory(tmp_path)
    factory.start.side_effect = RuntimeError("synthetic-secret-in-provider-error")
    session = module.ConfigurationSession(factory, tmp_path / "app")
    result = session.submit({"action": "key", "key": "synthetic-key"})
    assert "errors" in result
    assert "provider-error" not in json.dumps(result)
    assert session.state()["key_configured"] is True


@pytest.mark.parametrize("action", [None, [], {}, 3])
def test_malformed_actions_rejected(tmp_path, action):
    session = load().ConfigurationSession(SimpleNamespace(BASE=tmp_path), tmp_path / "app")
    assert "errors" in session.submit({"action": action})


def test_configuration_server_requires_local_origin_and_session_token(tmp_path):
    module = load()
    factory = configured_factory(tmp_path)
    session = module.ConfigurationSession(factory, tmp_path / "app")
    launcher = module.load_module("portable_server_test", ROOT / "scripts/launch-offline.py")
    with launcher.SetupServer(session, ROOT / "scripts/portable-ai.html") as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:

            def request(path, body=None, **headers):
                return opener.open(
                    urllib.request.Request(
                        server.origin + path,
                        data=json.dumps(body).encode() if body is not None else None,
                        headers=headers,
                    ),
                    timeout=3,
                )

            with pytest.raises(urllib.error.HTTPError) as unauthorized:
                request("/state")
            assert unauthorized.value.code == 403
            for origin in ("https://example.invalid", "null"):
                with pytest.raises(urllib.error.HTTPError) as forbidden:
                    request(
                        "/start",
                        {"action": "key", "key": "synthetic-test-key"},
                        **{
                            "Content-Type": "application/json",
                            "Origin": origin,
                            "X-FactoryFlow-Setup": server.token,
                        },
                    )
                assert forbidden.value.code == 403
            factory.stop.assert_not_called()
            with request("/state", **{"X-FactoryFlow-Setup": server.token}) as response:
                assert response.headers["Cache-Control"] == "no-store"
                assert not json.load(response)["key_configured"]
            with request(
                "/start",
                {"action": "key", "key": "synthetic-test-key"},
                **{
                    "Content-Type": "application/json",
                    "Origin": server.origin,
                    "X-FactoryFlow-Setup": server.token,
                },
            ) as response:
                body = response.read().decode()
                assert "synthetic-test-key" not in body
                assert json.loads(body)["key_configured"]
        finally:
            server.shutdown()
            worker.join(timeout=3)
