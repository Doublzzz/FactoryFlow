"""Portable stdio entry and one-shot original intake; no global configuration changes."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

from factoryflow_mcp.api import Credentials
from factoryflow_mcp.server import create_server

MAX_ORIGINAL_BYTES = 10 * 1024 * 1024


def capture_original(source, expected_sha256=None):
    """Capture a user-selected local file once; remote tools never receive its path."""
    path = Path(os.path.abspath(source))
    name = path.name
    if (
        not 1 <= len(name) <= 180
        or name != name.strip()
        or name.endswith((".", " "))
        or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)
        or re.match(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", name, re.I)
        or path.suffix.lower() not in {".pdf", ".png", ".jpg", ".jpeg"}
    ):
        raise ValueError("INVALID_FILENAME")

    def no_reparse():
        for component in (path, *path.parents):
            info = component.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError("REPARSE_PATH_REJECTED")

    no_reparse()
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_ORIGINAL_BYTES:
        raise ValueError("INVALID_ORIGINAL_SIZE")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino) or getattr(
            opened, "st_file_attributes", 0
        ) & 0x400:
            raise ValueError("ORIGINAL_CHANGED")
        content = stream.read(MAX_ORIGINAL_BYTES + 1)
        after_open = os.fstat(stream.fileno())
    no_reparse()
    after = path.lstat()
    if (
        (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns)
        != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
        or (opened.st_size, opened.st_mtime_ns) != (after_open.st_size, after_open.st_mtime_ns)
        or not 0 < len(content) <= MAX_ORIGINAL_BYTES
        or len(content) != opened.st_size
    ):
        raise ValueError("ORIGINAL_CHANGED")
    digest = hashlib.sha256(content).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("ORIGINAL_DIGEST_MISMATCH")
    return {
        "filename": name,
        "content_base64": base64.b64encode(content).decode("ascii"),
        "expected_sha256": digest,
    }


async def receive_original(data, arguments):
    """One MCP client, one original-receive call, no other business command."""
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-I",
            "-B",
            "-X",
            "utf8",
            str(Path(__file__).resolve()),
            "--intake",
            "--data-root",
            str(data.absolute()),
        ],
    )
    async with Client(params, read_timeout_seconds=135) as client:
        return await client.call_tool("factoryflow_receive_order_original", arguments)


def credentials(data, *, intake=False):
    data = data.absolute()
    if data.resolve() != data:
        raise ValueError("MCP_DATA_PATH_INVALID")
    if (data / "active.json").resolve() != data / "active.json":
        raise ValueError("MCP_DATA_PATH_INVALID")
    identifier = json.loads((data / "active.json").read_text(encoding="utf-8"))["id"]
    if not isinstance(identifier, str) or not re.fullmatch("[a-f0-9]{32}", identifier):
        raise ValueError("MCP_ENVIRONMENT_INVALID")
    root = data / "environments" / identifier
    for path in (
        root,
        root / "owner.json",
        root / "private-state.json",
        root / ("mcp-intake-credentials.json" if intake else "mcp-credentials.json"),
    ):
        if path.resolve() != path.absolute():
            raise ValueError("MCP_DATA_PATH_INVALID")
    owner = json.loads((root / "owner.json").read_text(encoding="utf-8"))
    if owner != {"kind": "factoryflow-business-v1", "id": identifier}:
        raise ValueError("MCP_ENVIRONMENT_INVALID")
    private = json.loads((root / "private-state.json").read_text(encoding="utf-8"))
    filename = "mcp-intake-credentials.json" if intake else "mcp-credentials.json"
    value = json.loads((root / filename).read_text(encoding="utf-8"))
    if value.get("environment_id") != identifier:
        raise ValueError("MCP_ENVIRONMENT_INVALID")
    if intake and (
        value.get("role") != "operator"
        or value.get("purpose") != "order-original-intake"
        or not isinstance(value.get("username"), str)
        or not value["username"].startswith("mcp_intake_")
    ):
        raise ValueError("MCP_INTAKE_CREDENTIAL_INVALID")
    port = private["api_port"]
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("MCP_PORT_INVALID")
    return Credentials(
        f"http://127.0.0.1:{port}", value["username"], value["password"], value["dataset"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--intake", action="store_true")
    parser.add_argument(
        "--receive",
        type=Path,
        help="With --intake: receive this local PDF/PNG/JPEG attachment once via MCP",
    )
    parser.add_argument(
        "--expected-sha256",
        help="With --receive: require the captured file to match this 64-hex SHA-256",
    )
    args = parser.parse_args()
    if args.receive is not None and not args.intake:
        parser.error("--receive requires --intake")
    if args.expected_sha256 is not None and (
        args.receive is None or not re.fullmatch("[a-f0-9]{64}", args.expected_sha256)
    ):
        parser.error("--expected-sha256 requires --receive and a lowercase 64-hex digest")
    credential = credentials(args.data_root, intake=args.intake)
    if args.intake:
        inbox = args.data_root.absolute() / "收单投递"
        if inbox.resolve() != inbox or not inbox.is_dir():
            raise ValueError("MCP_INTAKE_PATH_INVALID")
        if credential.dataset != "synthetic":
            raise ValueError("SYNTHETIC_INTAKE_REQUIRED")
        if args.receive is not None:
            arguments = capture_original(args.receive, args.expected_sha256)
            result = asyncio.run(receive_original(args.data_root, arguments))
            receipt = result.structured_content
            if not isinstance(receipt, dict):
                raise ValueError("MCP_RECEIPT_MISSING")
            print(json.dumps(receipt, ensure_ascii=False))
            if result.is_error or receipt.get("status") != "pending_confirmation":
                raise ValueError("MCP_INTAKE_NOT_PENDING")
            return
        # Keep the seven-tool read-only entry independent of intake dependencies.
        from factoryflow_mcp.intake import create_intake_server

        create_intake_server(credential, inbox).run(transport="stdio")
    else:
        create_server(credential).run(transport="stdio")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print(
            "FactoryFlow MCP unavailable. Start FF and configure this bundle's connection.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
