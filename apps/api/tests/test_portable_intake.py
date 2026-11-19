"""Dedicated portable intake setup never upgrades or exposes the read-only account."""

import base64
import hashlib
import importlib.util
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[3]


def load(name="portable-ai"):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def factory_at(tmp_path):
    base = tmp_path / "data"
    root = base / "environments" / ("a" * 32)
    root.mkdir(parents=True)
    (base / "active.json").write_text(json.dumps({"id": root.name}))
    runtime = SimpleNamespace(
        identity=SimpleNamespace(add_user=Mock(), local_admin=Mock()), close=Mock()
    )
    factory = SimpleNamespace(
        BASE=base,
        active=lambda: root,
        direct=lambda p: p,
        maintenance_lock=nullcontext,
        start=Mock(),
        stop=Mock(),
        environment=lambda p: ("synthetic-config",),
        build_services=Mock(return_value=runtime),
        read=lambda p: json.loads(p.read_text(encoding="utf-8")),
        save=lambda p, v: p.write_text(json.dumps(v), encoding="utf-8"),
    )
    return factory, runtime


def test_intake_is_explicit_dedicated_operator_and_reuses_environment(tmp_path):
    module = load()
    factory, runtime = factory_at(tmp_path)
    readonly = factory.active() / "mcp-credentials.json"
    readonly.write_text(
        json.dumps(
            {
                "environment_id": factory.active().name,
                "username": "viewer",
                "password": "private-viewer",
                "dataset": "unspecified",
            }
        )
    )
    before = readonly.read_bytes()
    session = module.ConfigurationSession(factory, tmp_path / "app")
    assert not session.state()["intake_configured"]
    assert not (factory.BASE / "收单投递").exists()
    result = session.submit({"action": "intake", "synthetic": True})
    assert "errors" not in result
    assert result["intake_configured"] and result["intake_synthetic"]
    args = runtime.identity.add_user.call_args.args
    assert args[1].startswith("mcp_intake_") and args[3] == "operator"
    private = factory.read(factory.active() / "mcp-intake-credentials.json")
    assert private["role"] == "operator"
    assert private["purpose"] == "order-original-intake"
    assert private["password"] not in json.dumps(result)
    assert "private-viewer" not in json.dumps(result)
    config = factory.read(factory.BASE / "mcp-intake-client.json")
    server = config["mcpServers"]["factoryflow-intake"]
    assert "--intake" in server["args"]
    assert "password" not in json.dumps(config)
    assert (factory.BASE / "收单投递").is_dir()
    assert not (factory.BASE / "mcp-client.json").exists()
    assert readonly.read_bytes() == before
    private_before = (factory.active() / "mcp-intake-credentials.json").read_bytes()
    config_before = (factory.BASE / "mcp-intake-client.json").read_bytes()
    assert "errors" in session.submit({"action": "intake", "synthetic": False})
    assert (factory.active() / "mcp-intake-credentials.json").read_bytes() == private_before
    assert (factory.BASE / "mcp-intake-client.json").read_bytes() == config_before
    assert session.state()["intake_synthetic"]
    assert "errors" not in session.submit({"action": "intake", "synthetic": True})
    runtime.identity.add_user.assert_called_once()


@pytest.mark.parametrize(
    "field,value", [("environment_id", "foreign"), ("role", "admin"), ("purpose", "readonly")]
)
def test_intake_rejects_foreign_or_wrong_role_credentials(tmp_path, field, value):
    factory, runtime = factory_at(tmp_path)
    credential = {
        "environment_id": factory.active().name,
        "role": "operator",
        "purpose": "order-original-intake",
        "username": "mcp_intake_test",
        "password": "private",
        "dataset": "synthetic",
    }
    credential[field] = value
    factory.save(factory.active() / "mcp-intake-credentials.json", credential)
    result = (
        load()
        .ConfigurationSession(factory, tmp_path / "app")
        .submit({"action": "intake", "synthetic": True})
    )
    assert "errors" in result
    runtime.identity.add_user.assert_not_called()
    assert not (factory.BASE / "mcp-intake-client.json").exists()


def test_intake_mkdir_failure_is_sanitized_and_does_not_create_user(tmp_path):
    factory, runtime = factory_at(tmp_path)
    (factory.BASE / "收单投递").write_text("blocked")
    result = (
        load()
        .ConfigurationSession(factory, tmp_path / "app")
        .submit({"action": "intake", "synthetic": True})
    )
    assert "errors" in result
    runtime.identity.add_user.assert_not_called()
    assert not (factory.active() / "mcp-intake-credentials.json").exists()


def test_readonly_setup_remains_viewer_and_does_not_provision_intake(tmp_path):
    factory, runtime = factory_at(tmp_path)
    result = load().ConfigurationSession(factory, tmp_path / "app").submit({"action": "mcp"})
    assert "errors" not in result
    assert runtime.identity.add_user.call_args.args[3] == "viewer"
    assert "factoryflow-readonly" in result["client_configuration"]["mcpServers"]
    assert not result["intake_configured"]
    assert not (factory.BASE / "收单投递").exists()
    assert not (factory.BASE / "mcp-intake-client.json").exists()


@pytest.mark.parametrize("malformed", ["not-json", "[]", '{"role":"operator"}'])
def test_malformed_private_intake_configuration_is_sanitized(tmp_path, malformed):
    factory, runtime = factory_at(tmp_path)
    (factory.active() / "mcp-intake-credentials.json").write_text(malformed)
    assert not load().ConfigurationSession(factory, tmp_path / "app").state()["intake_configured"]
    result = (
        load()
        .ConfigurationSession(factory, tmp_path / "app")
        .submit({"action": "intake", "synthetic": True})
    )
    assert "errors" in result
    assert "not-json" not in json.dumps(result)
    runtime.identity.add_user.assert_not_called()
    factory.start.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [{"action": "intake", "synthetic": "yes"}, {"action": "intake", "role": "admin"}, [], None],
)
def test_intake_malformed_input_does_not_start(tmp_path, body):
    factory, _ = factory_at(tmp_path)
    assert "errors" in load().ConfigurationSession(factory, tmp_path / "app").submit(body)
    factory.start.assert_not_called()


def launch_environment(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "apps/mcp/src"))
    # Root API venv has no MCP transport runtime; these tests cover launcher wiring.
    monkeypatch.setitem(
        sys.modules, "factoryflow_mcp.server", SimpleNamespace(create_server=Mock())
    )
    module = load("launch-mcp")
    factory, _ = factory_at(tmp_path)
    root = factory.active()
    factory.save(root / "owner.json", {"kind": "factoryflow-business-v1", "id": root.name})
    factory.save(root / "private-state.json", {"api_port": 54377, "database": "never-return"})
    factory.save(
        root / "mcp-intake-credentials.json",
        {
            "environment_id": root.name,
            "role": "operator",
            "purpose": "order-original-intake",
            "username": "mcp_intake_test",
            "password": "synthetic-private",
            "dataset": "synthetic",
        },
    )
    factory.save(
        root / "mcp-credentials.json",
        {
            "environment_id": root.name,
            "username": "readonly",
            "password": "viewer-private",
            "dataset": "unspecified",
        },
    )
    return module, factory


def test_launcher_intake_and_readonly_credentials_are_independent(tmp_path, monkeypatch):
    module, factory = launch_environment(tmp_path, monkeypatch)
    readonly = module.credentials(factory.BASE)
    intake = module.credentials(factory.BASE, intake=True)
    assert readonly.username == "readonly" and readonly.dataset == "unspecified"
    assert intake.username == "mcp_intake_test" and intake.dataset == "synthetic"
    assert "synthetic-private" not in repr(intake)
    assert "never-return" not in repr(intake)
    factory.save(factory.active() / "owner.json", {"kind": "foreign", "id": factory.active().name})
    with pytest.raises(ValueError, match="MCP_ENVIRONMENT_INVALID"):
        module.credentials(factory.BASE, intake=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("role", "viewer"),
        ("purpose", "readonly"),
        ("environment_id", "b" * 32),
        ("username", "admin"),
    ],
)
def test_launcher_rejects_intake_credential_mismatch(tmp_path, monkeypatch, field, value):
    module, factory = launch_environment(tmp_path, monkeypatch)
    path = factory.active() / "mcp-intake-credentials.json"
    credential = factory.read(path)
    credential[field] = value
    factory.save(path, credential)
    with pytest.raises(ValueError):
        module.credentials(factory.BASE, intake=True)
    assert module.credentials(factory.BASE).username == "readonly"


def test_launcher_selects_only_intake_and_requires_existing_inbox(tmp_path, monkeypatch):
    module, factory = launch_environment(tmp_path, monkeypatch)
    create = Mock()
    monkeypatch.setitem(
        sys.modules, "factoryflow_mcp.intake", SimpleNamespace(create_intake_server=create)
    )
    monkeypatch.setattr(module, "create_server", Mock())
    monkeypatch.setattr(
        sys, "argv", ["launch-mcp.py", "--intake", "--data-root", str(factory.BASE)]
    )
    with pytest.raises(ValueError, match="MCP_INTAKE_PATH_INVALID"):
        module.main()
    create.assert_not_called()
    inbox = factory.BASE / "收单投递"
    inbox.mkdir()
    module.main()
    assert create.call_args.args[1] == inbox
    create.return_value.run.assert_called_once_with(transport="stdio")
    module.create_server.assert_not_called()


def test_launcher_rejects_symlinked_inbox(tmp_path, monkeypatch):
    module, factory = launch_environment(tmp_path, monkeypatch)
    elsewhere = tmp_path / "foreign"
    elsewhere.mkdir()
    try:
        (factory.BASE / "收单投递").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("Windows symlink privilege unavailable")
    monkeypatch.setitem(
        sys.modules, "factoryflow_mcp.intake", SimpleNamespace(create_intake_server=Mock())
    )
    monkeypatch.setattr(
        sys, "argv", ["launch-mcp.py", "--intake", "--data-root", str(factory.BASE)]
    )
    with pytest.raises(ValueError, match="MCP_INTAKE_PATH_INVALID"):
        module.main()


@pytest.mark.parametrize("body", [{"action": "intake"}, {"action": "intake", "synthetic": False}])
def test_unchecked_intake_does_not_create_anything(tmp_path, body):
    factory, runtime = factory_at(tmp_path)
    result = load().ConfigurationSession(factory, tmp_path / "app").submit(body)
    assert "errors" in result
    assert not (factory.BASE / "收单投递").exists()
    assert not (factory.active() / "mcp-intake-credentials.json").exists()
    runtime.identity.add_user.assert_not_called()
    factory.start.assert_not_called()


@pytest.mark.parametrize(
    "filename", ["bad.exe", "NUL.pdf", "order.pdf ", "", "--intake", "nested/order.png"]
)
def test_receive_rejects_unsafe_basename(tmp_path, monkeypatch, filename):
    module, factory = launch_environment(tmp_path, monkeypatch)
    monkeypatch.setattr(
        sys,
        "argv",
        ["launch-mcp.py", "--data-root", str(factory.BASE), "--intake", "--receive", filename],
    )
    with pytest.raises((ValueError, SystemExit)):
        module.main()
    module.create_server.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ["--receive", "order.pdf"],
        ["--expected-sha256", "a" * 64],
        ["--intake", "--receive", "order.pdf", "--expected-sha256", "bad"],
    ],
)
def test_receive_requires_intake_and_valid_optional_digest(tmp_path, monkeypatch, args):
    module, factory = launch_environment(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "argv", ["launch-mcp.py", "--data-root", str(factory.BASE), *args])
    with pytest.raises((ValueError, SystemExit)):
        module.main()
    module.create_server.assert_not_called()


@pytest.mark.parametrize(
    "status,is_error",
    [
        ("pending_confirmation", False),
        ("recognition_failed", False),
        ("pending_confirmation", True),
    ],
)
def test_one_shot_uses_one_real_client_call_and_prints_actual_receipt(
    tmp_path, monkeypatch, capsys, status, is_error
):
    module, factory = launch_environment(tmp_path, monkeypatch)
    (factory.BASE / "收单投递").mkdir()
    original = tmp_path / "合成订单.pdf"
    original.write_bytes(b"%PDF-1.4 synthetic exact original")
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    receipt = {"status": status, "dataset": "synthetic", "source_id": "actual-source"}
    calls = []

    class Client:
        def __init__(self, params, **kwargs):
            calls.append((params, kwargs))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return SimpleNamespace(is_error=is_error, structured_content=receipt)

    monkeypatch.setitem(sys.modules, "mcp", SimpleNamespace(Client=Client))
    monkeypatch.setitem(
        sys.modules, "mcp.client.stdio", SimpleNamespace(StdioServerParameters=SimpleNamespace)
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "launch-mcp.py",
            "--data-root",
            str(factory.BASE),
            "--intake",
            "--receive",
            str(original),
            "--expected-sha256",
            digest,
        ],
    )
    if is_error or status != "pending_confirmation":
        with pytest.raises(ValueError):
            module.main()
    else:
        module.main()
    assert json.loads(capsys.readouterr().out) == receipt
    params, options = calls[0]
    assert params.command == sys.executable
    assert "--intake" in params.args and "--receive" not in params.args
    assert params.args[-2:] == ["--data-root", str(factory.BASE)]
    assert options == {"read_timeout_seconds": 135}
    assert calls[1:] == [
        (
            "factoryflow_receive_order_original",
            {
                "filename": "合成订单.pdf",
                "expected_sha256": digest,
                "content_base64": base64.b64encode(original.read_bytes()).decode("ascii"),
            },
        )
    ]
    module.create_server.assert_not_called()


@pytest.mark.parametrize("kind", ["directory", "empty", "oversize", "digest"])
def test_local_attachment_capture_rejects_invalid_files(tmp_path, monkeypatch, kind):
    module, _ = launch_environment(tmp_path, monkeypatch)
    path = tmp_path / "test.pdf"
    if kind == "directory":
        path.mkdir()
    elif kind == "empty":
        path.write_bytes(b"")
    elif kind == "oversize":
        with path.open("wb") as stream:
            stream.truncate(module.MAX_ORIGINAL_BYTES + 1)
    else:
        path.write_bytes(b"%PDF-synthetic")
    with pytest.raises(ValueError):
        module.capture_original(path, "a" * 64 if kind == "digest" else None)


def test_local_attachment_capture_accepts_relative_path_without_copy(tmp_path, monkeypatch):
    module, _ = launch_environment(tmp_path, monkeypatch)
    path = tmp_path / "order.pdf"
    content = b"%PDF-synthetic captured bytes"
    path.write_bytes(content)
    monkeypatch.chdir(tmp_path)
    assert module.capture_original(Path("order.pdf")) == {
        "filename": "order.pdf",
        "content_base64": base64.b64encode(content).decode("ascii"),
        "expected_sha256": hashlib.sha256(content).hexdigest(),
    }
    assert path.read_bytes() == content


def test_one_shot_missing_structured_receipt_prints_nothing(tmp_path, monkeypatch, capsys):
    module, factory = launch_environment(tmp_path, monkeypatch)
    (factory.BASE / "收单投递").mkdir()
    path = tmp_path / "order.pdf"
    path.write_bytes(b"%PDF-synthetic")

    async def failed(*args):
        return SimpleNamespace(
            is_error=True,
            structured_content=None,
            content=["private provider error must not print"],
        )

    monkeypatch.setattr(module, "receive_original", failed)
    monkeypatch.setattr(
        sys,
        "argv",
        ["launch-mcp.py", "--data-root", str(factory.BASE), "--intake", "--receive", str(path)],
    )
    with pytest.raises(ValueError, match="MCP_RECEIPT_MISSING"):
        module.main()
    assert not capsys.readouterr().out
