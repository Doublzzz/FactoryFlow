"""Loopback-only setup for the portable bundle; never reads another installation."""

import argparse
import ctypes
import importlib.util
import os
import secrets
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def client_configuration(app, data_root, *, intake=False):
    return {
        "mcpServers": {
            "factoryflow-intake" if intake else "factoryflow-readonly": {
                "command": str(app / "runtime/mcp/python.exe"),
                "args": [
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    str(app / "scripts/launch-mcp.py"),
                    *(["--intake"] if intake else []),
                    "--data-root",
                    str(data_root),
                ],
            }
        }
    }


class ConfigurationSession:
    def __init__(self, factory, app):
        self.factory = factory
        self.app = app

    def state(self):
        factory = self.factory
        existing = (factory.BASE / "active.json").is_file()
        credential_path = (
            factory.direct(factory.active() / "mcp-credentials.json") if existing else None
        )
        connected = credential_path is not None and credential_path.is_file()
        intake_path = (
            factory.direct(factory.active() / "mcp-intake-credentials.json") if existing else None
        )
        intake_value = {}
        if intake_path is not None and intake_path.is_file():
            try:
                intake_value = factory.read(intake_path)
            except ValueError, OSError:
                pass
        intake = (
            isinstance(intake_value, dict)
            and intake_value.get("dataset") == "synthetic"
            and intake_value.get("environment_id") == factory.active().name
            and intake_value.get("role") == "operator"
            and intake_value.get("purpose") == "order-original-intake"
        )
        return {
            "existing": existing,
            "key_configured": (factory.BASE / "private/deepseek-api-key.txt").is_file(),
            "mcp_configured": bool(connected),
            "synthetic": factory.read(credential_path).get("dataset") == "synthetic"
            if connected
            else False,
            "data_directory": str(factory.BASE),
            "intake_configured": intake,
            "intake_synthetic": intake,
            "intake_directory": str(factory.BASE / "收单投递"),
            "intake_client_configuration": client_configuration(self.app, factory.BASE, intake=True)
            if intake
            else None,
            "client_configuration": client_configuration(self.app, factory.BASE)
            if connected
            else None,
        }

    def submit(self, body):
        if not isinstance(body, dict):
            return {"errors": {"form": "请求无效。"}}
        action = body.get("action")
        allowed = {
            "key": {"action", "key"},
            "clear-key": {"action"},
            "mcp": {"action", "synthetic"},
            "intake": {"action", "synthetic"},
        }
        if not isinstance(action, str) or action not in allowed or set(body) - allowed[action]:
            return {"errors": {"form": "请求无效。"}}
        if action == "key":
            key = body.get("key")
            if (
                not isinstance(key, str)
                or not key
                or len(key) > 1024
                or any(char.isspace() or not 33 <= ord(char) <= 126 for char in key)
            ):
                return {"errors": {"key": "请填写完整 Key，不要带空格或换行。"}}
        if action in {"mcp", "intake"} and type(body.get("synthetic", False)) is not bool:
            return {"errors": {"form": "数据类型无效。"}}
        if action == "intake" and body.get("synthetic") is not True:
            return {
                "errors": {"form": "收订单原件连接目前仅供合成数据测试，请先勾选合成测试数据。"}
            }
        factory = self.factory
        try:
            with factory.maintenance_lock():
                if not (factory.BASE / "active.json").exists():
                    return {"errors": {"form": "请先双击“启动 FF”完成首次设置。"}}
                root = factory.active()
                if action in {"key", "clear-key"}:
                    # Stop only processes verified by this data root before replacing configuration.
                    factory.stop(root)
                    path = factory.direct(factory.BASE / "private/deepseek-api-key.txt")
                    if action == "key":
                        path.parent.mkdir(parents=True, exist_ok=True)
                        temporary = factory.direct(path.with_suffix(".tmp"))
                        temporary.write_text(key, encoding="utf-8")
                        temporary.replace(path)
                    else:
                        path.unlink(missing_ok=True)
                    factory.start(root)
                    message = (
                        "Key 已保存，本包已重启。尚未向模型发送数据或验证 Key 有效性。"
                        if action == "key"
                        else "Key 已清除，本包已重启。"
                    )
                elif action == "intake":
                    credential_path = factory.direct(root / "mcp-intake-credentials.json")
                    if credential_path.is_file():
                        credential = factory.read(credential_path)
                        if (
                            credential.get("environment_id") != root.name
                            or credential.get("role") != "operator"
                            or credential.get("purpose") != "order-original-intake"
                            or not isinstance(credential.get("username"), str)
                            or not credential["username"].startswith("mcp_intake_")
                            or not isinstance(credential.get("password"), str)
                            or not credential["password"]
                        ):
                            raise ValueError("MCP intake credential differs")
                    else:
                        credential = None
                    inbox = factory.direct(factory.BASE / "收单投递")
                    inbox.mkdir(exist_ok=True)
                    factory.start(root)
                    if credential is None:
                        username = "mcp_intake_" + secrets.token_hex(6)
                        password = secrets.token_urlsafe(32)
                        runtime = factory.build_services(factory.environment(root)[0])
                        try:
                            runtime.identity.add_user(
                                runtime.identity.local_admin(), username, password, "operator"
                            )
                        finally:
                            runtime.close()
                        credential = {
                            "environment_id": root.name,
                            "username": username,
                            "password": password,
                            "role": "operator",
                            "purpose": "order-original-intake",
                        }
                    credential["dataset"] = (
                        "synthetic" if body.get("synthetic", False) else "unspecified"
                    )
                    factory.save(credential_path, credential)
                    factory.save(
                        factory.direct(factory.BASE / "mcp-intake-client.json"),
                        client_configuration(self.app, factory.BASE, intake=True),
                    )
                    message = "收订单原件连接已准备好。复制配置后重连客户端；收单后回 FF 核对确认。"
                else:
                    factory.start(root)
                    credential_path = factory.direct(root / "mcp-credentials.json")
                    if credential_path.is_file():
                        credential = factory.read(credential_path)
                        if credential.get("environment_id") != root.name:
                            raise ValueError("MCP credential environment differs")
                    else:
                        username = "mcp_viewer_" + secrets.token_hex(6)
                        password = secrets.token_urlsafe(32)
                        runtime = factory.build_services(factory.environment(root)[0])
                        try:
                            runtime.identity.add_user(
                                runtime.identity.local_admin(), username, password, "viewer"
                            )
                        finally:
                            runtime.close()
                        credential = {
                            "environment_id": root.name,
                            "username": username,
                            "password": password,
                        }
                    credential["dataset"] = (
                        "synthetic" if body.get("synthetic", False) else "unspecified"
                    )
                    factory.save(credential_path, credential)
                    factory.save(
                        factory.BASE / "mcp-client.json",
                        client_configuration(self.app, factory.BASE),
                    )
                    message = "只读连接已准备好。复制下方配置到客户端；已有连接需更新路径并重连。"
            return self.state() | {"message": message}
        except Exception:
            # No traceback, credential, database URL or provider response reaches the page.
            return {
                "errors": {
                    "form": "配置未全部完成，文件已保留。请查看本包运行状态；"
                    "若已保存 Key，可先停止再启动 FF。"
                }
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    launcher = load_module("portable_launcher", HERE / "launch-offline.py")
    app = HERE.parent
    launcher.preflight(app, args.data_root)
    installer = load_module("portable_installer", HERE / "install-offline.py")
    manifest = installer.verify(app)
    if not manifest.get("mcp_dependencies"):
        raise ValueError("此包未包含 MCP，请使用完整的 FF + MCP 包。")
    factory = load_module("portable_factory", HERE / "factory-local.py")
    factory.BASE = factory.direct(args.data_root)
    factory.path_encoding()
    session = ConfigurationSession(factory, app)
    with launcher.SetupServer(session, HERE / "portable-ai.html") as server:
        launcher.open_window(factory, server.origin + "/#" + server.token)
        while time.monotonic() - server.last_request < 900:
            server.handle_request()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(
                None,
                "配置页未能启动。请检查完整解压目录与运行状态，保留现有文件。",
                "FactoryFlow 配置",
                0x10,
            )
        raise SystemExit(1) from None
