import asyncio
import base64
import hashlib
from uuid import UUID

import httpx
import pytest
from mcp import Client

from factoryflow_mcp.api import Credentials, ReadError
from factoryflow_mcp.intake import IntakeWorkflow, create_intake_server

CONTENT = b"%PDF-synthetic original"
DIGEST = hashlib.sha256(CONTENT).hexdigest()
SOURCE = "00000000-0000-4000-8000-000000000001"
EXTRACTION = "00000000-0000-4000-8000-000000000002"
CREDS = Credentials("http://127.0.0.1:18123", "synthetic-intake", "secret", "synthetic")


class Upstream:
    def __init__(self, *, failed=False, confirmed=False):
        self.calls = []
        self.failed, self.confirmed = failed, confirmed
        self.extracted = False
        self.lose_upload = False
        self.bad_digest = False
        self.fail_final = False
        self.role = "operator"

    def __call__(self, request):
        self.calls.append(request)
        path = request.url.path
        if path == "/api/v1/auth/login":
            return httpx.Response(200, json={"user": {"role": self.role}, "csrf_token": "csrf"})
        if request.method == "POST":
            assert request.headers["X-CSRF-Token"] == "csrf"
            assert request.headers["Origin"] == CREDS.api_url
            UUID(request.headers["Idempotency-Key"])
        if path == "/api/v1/sources":
            assert request.content == CONTENT
            if self.lose_upload:
                self.lose_upload = False
                raise httpx.ReadError("lost", request=request)
            return httpx.Response(
                200,
                json={
                    "source_id": SOURCE,
                    "original_sha256": "a" * 64 if self.bad_digest else DIGEST,
                },
            )
        if path == f"/api/v1/sources/{SOURCE}":
            if self.fail_final and self.extracted:
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={
                    "source_id": SOURCE,
                    "filename": "sample.pdf",
                    "media_type": "application/pdf",
                    "purpose": "sales_order",
                    "extraction_id": EXTRACTION if self.extracted else None,
                    "extraction_status": ("failed" if self.failed else "ready")
                    if self.extracted
                    else None,
                    "order_id": SOURCE if self.confirmed else None,
                },
            )
        if path == f"/api/v1/sources/{SOURCE}/extractions":
            self.extracted = True
            return httpx.Response(
                200,
                json={"extraction_id": EXTRACTION, "status": "failed" if self.failed else "ready"},
            )
        if path == f"/api/v1/extractions/{EXTRACTION}":
            return httpx.Response(
                200,
                json={
                    "source_id": SOURCE,
                    "extraction_id": EXTRACTION,
                    "original_sha256": DIGEST,
                    "purpose": "sales_order",
                    "status": "failed" if self.failed else "ready",
                    "error_code": "OCR_FAILED" if self.failed else None,
                    "candidate": {
                        "order_number": "SYN-1",
                        "business_date": "",
                        "currency": "CNY",
                        "lines": [
                            {
                                "description": "Synthetic",
                                "quantity": "2.50",
                                "unit": "kg",
                                "source_unit_price": None,
                                "source_amount": None,
                            }
                        ],
                        "warnings": [],
                    },
                },
            )
        raise AssertionError((request.method, path))


def workflow(tmp_path, upstream):
    return IntakeWorkflow(CREDS, tmp_path, transport=httpx.MockTransport(upstream))


def receive(w):
    return w.receive("sample.pdf", base64.b64encode(CONTENT).decode())


def test_pending_and_restart_reuses_extraction_and_keys(tmp_path):
    upstream = Upstream()
    first = receive(workflow(tmp_path, upstream))
    second = receive(workflow(tmp_path, upstream))
    assert first == second
    assert first["status"] == "pending_confirmation"
    assert first["original_sha256"] == DIGEST
    assert first["line_review"][0]["quantity"] == "2.50"
    uploads = [r for r in upstream.calls if r.url.path == "/api/v1/sources"]
    assert uploads[0].headers["Idempotency-Key"] == uploads[1].headers["Idempotency-Key"]
    assert sum(r.url.path.endswith("/extractions") for r in upstream.calls) == 1


@pytest.mark.parametrize(
    "failed,confirmed,status",
    [(True, False, "recognition_failed"), (False, True, "already_confirmed")],
)
def test_terminal_states(tmp_path, failed, confirmed, status):
    upstream = Upstream(failed=failed, confirmed=confirmed)
    assert receive(workflow(tmp_path, upstream))["status"] == status
    if confirmed:
        assert not any(r.url.path.endswith("/extractions") for r in upstream.calls)


def test_response_lost_retry_and_changed_filename_keys(tmp_path):
    upstream = Upstream()
    upstream.lose_upload = True
    with pytest.raises(ReadError):
        receive(workflow(tmp_path, upstream))
    assert receive(workflow(tmp_path, upstream))["status"] == "pending_confirmation"
    uploads = [r for r in upstream.calls if r.url.path == "/api/v1/sources"]
    assert uploads[0].headers["Idempotency-Key"] == uploads[1].headers["Idempotency-Key"]


@pytest.mark.parametrize(
    "name",
    [
        "../a.pdf",
        "C:a.pdf",
        "//server/a.pdf",
        "NUL.pdf",
        "CON.pdf",
        "a.pdf:stream",
        "a\\b.pdf",
        "a.pdf.",
        "a.txt",
        " sample.pdf",
    ],
)
def test_bad_names_before_http(tmp_path, name):
    upstream = Upstream()
    with pytest.raises((ValueError, ReadError)):
        workflow(tmp_path, upstream).receive(name, base64.b64encode(CONTENT).decode())
    assert not upstream.calls


def test_digest_and_final_read_fail_closed(tmp_path):
    upstream = Upstream()
    upstream.bad_digest = True
    with pytest.raises(ReadError, match="INTEGRITY"):
        receive(workflow(tmp_path, upstream))
    upstream.bad_digest = False
    upstream.fail_final = True
    receipt = receive(workflow(tmp_path, upstream))
    assert receipt["status"] == "readback_unknown"
    assert receipt["extraction_id"] == EXTRACTION


def test_local_file_unaltered_and_invalid_base64(tmp_path):
    upstream = Upstream()
    (tmp_path / "sample.pdf").write_bytes(CONTENT)
    assert workflow(tmp_path, upstream).receive("sample.pdf")["status"] == "pending_confirmation"
    with pytest.raises(ValueError):
        workflow(tmp_path, upstream).receive("sample.pdf", "!!")


def test_single_tool_and_inbox_visible(tmp_path):
    upstream = Upstream()
    server = create_intake_server(CREDS, tmp_path, transport=httpx.MockTransport(upstream))

    async def run():
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            assert [t.name for t in tools] == ["factoryflow_receive_order_original"]
            assert str(tmp_path) in tools[0].description
            response = await client.call_tool(
                tools[0].name,
                {"filename": "sample.pdf", "content_base64": base64.b64encode(CONTENT).decode()},
            )
            assert not response.is_error

    asyncio.run(run())


@pytest.mark.parametrize("status", [302, 401, 403, 409, 422, 500])
def test_http_failures_never_report_success(tmp_path, status):
    upstream = Upstream()

    def handler(request):
        if request.url.path == "/api/v1/sources":
            return httpx.Response(status, json={"code": "IDEMPOTENCY_CONFLICT"})
        return upstream(request)

    with pytest.raises(ReadError):
        receive(IntakeWorkflow(CREDS, tmp_path, transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize("role", ["viewer", "admin", None])
def test_dedicated_operator_required(tmp_path, role):
    upstream = Upstream()
    upstream.role = role
    with pytest.raises(ReadError, match="OPERATOR_REQUIRED"):
        receive(workflow(tmp_path, upstream))
    assert len(upstream.calls) == 1


@pytest.mark.parametrize(
    "change",
    [
        "source_id",
        "extraction_id",
        "original_sha256",
        "purpose",
        "status",
        "quantity",
        "unit",
        "warnings",
    ],
)
def test_bad_detail_fails_closed(tmp_path, change):
    upstream = Upstream()

    def handler(request):
        result = upstream(request)
        if request.url.path == f"/api/v1/extractions/{EXTRACTION}":
            data = result.json()
            if change == "quantity":
                data["candidate"]["lines"][0]["quantity"] = 2.5
            elif change == "unit":
                data["candidate"]["lines"][0]["unit"] = "x" * 101
            elif change == "warnings":
                data["candidate"]["warnings"] = [{"code": "arbitrary", "page": 1}]
            elif change == "status":
                data["status"] = "failed"
            elif change == "purpose":
                data["purpose"] = "purchase_order"
            elif change == "original_sha256":
                data[change] = "a" * 64
            else:
                data[change] = "00000000-0000-4000-8000-000000000099"
            return httpx.Response(200, json=data)
        return result

    result = receive(IntakeWorkflow(CREDS, tmp_path, transport=httpx.MockTransport(handler)))
    assert result["status"] == "readback_unknown"
    assert result["error_code"]


def test_lost_extract_response_reuses_committed_run(tmp_path):
    upstream = Upstream()
    lost = False

    def handler(request):
        nonlocal lost
        result = upstream(request)
        if request.url.path.endswith("/extractions") and not lost:
            lost = True
            raise httpx.ReadError("lost after commit", request=request)
        return result

    transport = httpx.MockTransport(handler)
    with pytest.raises(ReadError):
        receive(IntakeWorkflow(CREDS, tmp_path, transport=transport))
    assert (
        receive(IntakeWorkflow(CREDS, tmp_path, transport=transport))["status"]
        == "pending_confirmation"
    )
    assert sum(r.url.path.endswith("/extractions") for r in upstream.calls) == 1


def test_filename_and_content_are_in_upload_key(tmp_path):
    upstream = Upstream()

    receive(workflow(tmp_path, upstream))
    w = workflow(tmp_path, upstream)
    w.receive("renamed.pdf", base64.b64encode(CONTENT).decode())
    uploads = [r for r in upstream.calls if r.url.path == "/api/v1/sources"]
    assert uploads[0].headers["Idempotency-Key"] != uploads[1].headers["Idempotency-Key"]
    a = w._key("source.upload", {"filename": "sample.pdf", "sha256": DIGEST})
    b = w._key("source.upload", {"filename": "sample.pdf", "sha256": "a" * 64})
    assert a != b


def test_reparse_leaf_rejected(tmp_path, monkeypatch):
    import stat
    from pathlib import Path
    from types import SimpleNamespace

    upstream = Upstream()
    target = tmp_path / "sample.pdf"
    target.write_bytes(CONTENT)
    original = Path.lstat

    def reparse(path):
        if path == target:
            return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
        return original(path)

    monkeypatch.setattr(Path, "lstat", reparse)
    with pytest.raises(ValueError, match="REPARSE"):
        workflow(tmp_path, upstream).receive("sample.pdf")
    assert not upstream.calls


def test_same_original_concurrent_keys(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock

    upstream = Upstream()
    lock = Lock()

    def handler(request):
        with lock:
            return upstream(request)

    transport = httpx.MockTransport(handler)

    def invoke(_):
        return receive(IntakeWorkflow(CREDS, tmp_path, transport=transport))

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(invoke, range(2)))
    assert all(r["status"] == "pending_confirmation" for r in results)
    uploads = [r for r in upstream.calls if r.url.path == "/api/v1/sources"]
    assert len({r.headers["Idempotency-Key"] for r in uploads}) == 1
    extracts = [r for r in upstream.calls if r.url.path.endswith("/extractions")]
    assert len({r.headers["Idempotency-Key"] for r in extracts}) == 1


def test_extract_command_failure_not_hidden_by_ready_detail(tmp_path):
    upstream = Upstream()

    def handler(request):
        result = upstream(request)
        if request.url.path.endswith("/extractions"):
            value = result.json()
            value["status"] = "failed"
            return httpx.Response(200, json=value)
        return result

    result = receive(IntakeWorkflow(CREDS, tmp_path, transport=httpx.MockTransport(handler)))
    assert result["status"] == "readback_unknown"
    assert result["error_code"] == "EXTRACTION_INTEGRITY_MISMATCH"


@pytest.mark.parametrize("confirmed", [False, True])
def test_real_api_digest_dedup_preserves_first_filename(tmp_path, confirmed):
    # SourceRepository.add_source conflicts on org/purpose/SHA, retaining first name.
    upstream = Upstream(confirmed=confirmed)
    w = workflow(tmp_path, upstream)
    first = receive(w)
    renamed = w.receive("renamed.pdf", base64.b64encode(CONTENT).decode())
    assert renamed["status"] == first["status"]
    assert renamed["source_id"] == first["source_id"]
    assert renamed["filename"] == "sample.pdf"
    assert renamed["submitted_filename"] == "renamed.pdf"
    assert sum(r.url.path.endswith("/extractions") for r in upstream.calls) == (
        0 if confirmed else 1
    )


def test_real_api_jpeg_alias_retains_jpg_filename(tmp_path):
    upstream = Upstream()
    content = b"\xff\xd8\xffsynthetic"
    digest = hashlib.sha256(content).hexdigest()

    def handler(request):
        if request.url.path == "/api/v1/sources":
            assert request.content == content
            return httpx.Response(200, json={"source_id": SOURCE, "original_sha256": digest})
        result = upstream(request)
        data = result.json()
        if request.url.path == f"/api/v1/sources/{SOURCE}":
            data.update(filename="original.jpg", media_type="image/jpeg")
        if request.url.path == f"/api/v1/extractions/{EXTRACTION}":
            data["original_sha256"] = digest
        return httpx.Response(200, json=data)

    w = IntakeWorkflow(CREDS, tmp_path, transport=httpx.MockTransport(handler))
    receipt = w.receive("renamed.jpeg", base64.b64encode(content).decode())
    assert receipt["status"] == "pending_confirmation"
    assert receipt["filename"] == "original.jpg"
    assert receipt["submitted_filename"] == "renamed.jpeg"


@pytest.mark.parametrize("confirmed", [False, True])
def test_renamed_duplicates_concurrent_and_replayed(tmp_path, confirmed):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock

    upstream = Upstream(confirmed=confirmed)
    lock = Lock()

    def handler(request):
        with lock:
            return upstream(request)

    transport = httpx.MockTransport(handler)

    def invoke(name):
        return IntakeWorkflow(CREDS, tmp_path, transport=transport).receive(
            name, base64.b64encode(CONTENT).decode()
        )

    names = ["sample.pdf", "duplicate.pdf"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(invoke, names))
    replay = invoke("duplicate.pdf")
    assert all(r["source_id"] == SOURCE and r["filename"] == "sample.pdf" for r in results)
    assert replay["submitted_filename"] == "duplicate.pdf"
    expected = "already_confirmed" if confirmed else "pending_confirmation"
    assert all(r["status"] == expected for r in [*results, replay])
    extracts = [r for r in upstream.calls if r.url.path.endswith("/extractions")]
    assert len({r.headers["Idempotency-Key"] for r in extracts}) == (0 if confirmed else 1)


def test_intake_ocr_read_timeout_allows_sync_ocr(tmp_path):
    upstream = Upstream()

    def handler(request):
        if request.url.path.endswith("/extractions"):
            timeout = request.extensions["timeout"]
            assert timeout["read"] == 120
            assert timeout["connect"] <= 15
            assert timeout["write"] <= 15
            assert timeout["pool"] <= 15
        return upstream(request)

    assert (
        receive(IntakeWorkflow(CREDS, tmp_path, transport=httpx.MockTransport(handler)))["status"]
        == "pending_confirmation"
    )


def test_expected_digest_prevents_shared_name_mixup(tmp_path):
    upstream = Upstream()
    (tmp_path / "sample.pdf").write_bytes(CONTENT)
    w = workflow(tmp_path, upstream)
    with pytest.raises(ReadError, match="ORIGINAL_DIGEST_MISMATCH"):
        w.receive("sample.pdf", expected_sha256="a" * 64)
    assert not upstream.calls
    assert w.receive("sample.pdf", expected_sha256=DIGEST)["status"] == "pending_confirmation"
