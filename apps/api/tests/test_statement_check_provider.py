"""Provider credentials, request bounds and failures, without external model calls."""

import json
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest
from factoryflow.kernel.contracts import BusinessError
from factoryflow.platform.config import Settings
from test_statement_check_analysis import finding, reply
from test_statement_checks import CheckStore


class Response:
    def __init__(self, value):
        self.content = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        assert size <= 1024 * 1024 + 1
        return self.content[:size]


def provider(tmp_path, monkeypatch, *, error=None, body=None):
    from factoryflow.modules.statements.adapters.deepseek_check import DeepSeekStatementCheck

    secret = "synthetic-api-key-only-not-a-real-secret"
    key_file = tmp_path / "private-key.txt"
    key_file.write_text(secret, encoding="utf-8")
    calls = []
    content = (
        body
        if body is not None
        else json.dumps(
            {
                "id": "synthetic-response-id",
                "model": "synthetic-model-v1",
                "choices": [{"finish_reason": "stop", "message": {"content": reply()["content"]}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 30, "total_tokens": 50},
            }
        ).encode()
    )

    class Opener:
        def open(self, request, timeout):
            calls.append((request, timeout))
            if error:
                raise error
            return Response(content)

    monkeypatch.setattr("urllib.request.build_opener", lambda *handlers: Opener())
    return DeepSeekStatementCheck(key_file, "deepseek-flash"), calls, secret


def test_provider_makes_one_fixed_https_json_request_and_never_returns_key(tmp_path, monkeypatch):
    checker, calls, secret = provider(tmp_path, monkeypatch)
    result = checker(CheckStore().context())
    assert len(calls) == 1
    request, timeout = calls[0]
    assert request.full_url == "https://api.deepseek.com/chat/completions" and timeout == 45
    assert request.get_header("Authorization") == f"Bearer {secret}"
    body = json.loads(request.data)
    assert body["response_format"] == {"type": "json_object"}
    assert body["model"] == "deepseek-flash" and body["max_tokens"] == 2500
    assert body["thinking"] == {"type": "disabled"}
    assert "json" in body["messages"][0]["content"].lower()
    assert secret not in json.dumps(result)
    assert result["usage"]["total_tokens"] == 50
    assert result["content"] == reply()["content"]


@pytest.mark.parametrize(
    "status,code",
    [
        (301, "STATEMENT_AI_REDIRECT_REFUSED"),
        (401, "STATEMENT_AI_AUTH_FAILED"),
        (403, "STATEMENT_AI_AUTH_FAILED"),
        (402, "STATEMENT_AI_QUOTA_EXHAUSTED"),
        (429, "STATEMENT_AI_RATE_LIMITED"),
        (404, "STATEMENT_AI_MODEL_UNAVAILABLE"),
        (500, "STATEMENT_AI_UNAVAILABLE"),
    ],
)
def test_provider_sanitizes_http_failures_without_retry(tmp_path, monkeypatch, status, code):
    error = HTTPError(
        "https://api.deepseek.com/chat/completions", status, "private upstream detail", {}, None
    )
    checker, calls, _ = provider(tmp_path, monkeypatch, error=error)
    with pytest.raises(BusinessError) as failure:
        checker(CheckStore().context())
    assert str(failure.value) == code and len(calls) == 1


@pytest.mark.parametrize(
    "error,code",
    [
        (TimeoutError("private"), "STATEMENT_AI_TIMEOUT"),
        (URLError(TimeoutError("private")), "STATEMENT_AI_TIMEOUT"),
        (URLError("private network address"), "STATEMENT_AI_UNAVAILABLE"),
    ],
)
def test_provider_sanitizes_network_failure(tmp_path, monkeypatch, error, code):
    checker, calls, _ = provider(tmp_path, monkeypatch, error=error)
    with pytest.raises(BusinessError, match=code):
        checker(CheckStore().context())
    assert len(calls) == 1


@pytest.mark.parametrize(
    "body",
    [
        b"not JSON",
        b"{}",
        b'{"choices":[]}',
        b"x" * (1024 * 1024 + 1),
        json.dumps(
            {
                "model": "test",
                "choices": [{"finish_reason": "length", "message": {"content": "{}"}}],
            }
        ).encode(),
        json.dumps(
            {"model": "test", "choices": [{"finish_reason": "stop", "message": {"content": "   "}}]}
        ).encode(),
    ],
    ids=["not-json", "missing-choices", "empty-choices", "oversize", "truncated", "blank"],
)
def test_provider_rejects_blank_truncated_or_invalid_responses(tmp_path, monkeypatch, body):
    checker, _, _ = provider(tmp_path, monkeypatch, body=body)
    with pytest.raises(BusinessError, match="STATEMENT_AI_INVALID_RESPONSE"):
        checker(CheckStore().context())


def test_key_not_present_never_sends_a_request(tmp_path, monkeypatch):
    checker, calls, _ = provider(tmp_path, monkeypatch)
    (tmp_path / "private-key.txt").unlink()
    with pytest.raises(BusinessError, match="STATEMENT_AI_NOT_CONFIGURED"):
        checker(CheckStore().context())
    assert calls == []


def test_redirect_handler_never_forwards_credentials():
    from factoryflow.modules.statements.adapters.deepseek_check import NoModelRedirect

    with pytest.raises(BusinessError, match="STATEMENT_AI_REDIRECT_REFUSED"):
        NoModelRedirect().redirect_request(
            None, None, 302, "redirect", {}, "https://other.invalid/"
        )


def test_private_evidence_uses_unique_receipts_and_preserves_raw_proposals(tmp_path):
    from factoryflow.modules.statements.adapters.check_evidence import CheckEvidence

    store, records = CheckStore(), []
    sink = CheckEvidence(tmp_path / "evidence")
    context = store.context()
    service = store.service(provider=lambda facts: reply([finding()]), evidence=sink)
    result = service.analyze(
        store.actor,
        context["statement"]["id"],
        context["feedback"]["id"],
        context["context_digest"],
    )
    record = json.loads(
        (tmp_path / "evidence" / f"{result['run_id']}.json").read_text(encoding="utf-8")
    )
    assert record["raw_content"] == reply()["content"]
    assert record["context"]["context_digest"] == context["context_digest"]
    with pytest.raises(FileExistsError):
        sink(record)
    assert records == []


def test_optional_ai_settings_require_absolute_private_paths_and_evidence(tmp_path):
    settings = Settings(
        "synthetic",
        tmp_path / "objects",
        statement_ai_key_file=tmp_path / "key",
        statement_ai_evidence_root=tmp_path / "runs",
    )
    assert settings.statement_ai_model == "deepseek-flash"
    assert "statement_ai_key_file" not in repr(settings)
    with pytest.raises(ValueError, match="STATEMENT_AI_CONFIGURATION_INVALID"):
        Settings("synthetic", tmp_path, statement_ai_key_file=Path("relative-key"))
    with pytest.raises(ValueError, match="STATEMENT_AI_CONFIGURATION_INVALID"):
        Settings("synthetic", tmp_path, statement_ai_key_file=tmp_path / "key")


def test_provider_error_is_recorded_without_private_upstream_text():
    store, records = CheckStore(), []

    def failure(context):
        raise BusinessError("STATEMENT_AI_AUTH_FAILED", 503)

    current = store.context()
    with pytest.raises(BusinessError, match="STATEMENT_AI_AUTH_FAILED"):
        store.service(provider=failure, evidence=records.append).analyze(
            store.actor,
            current["statement"]["id"],
            current["feedback"]["id"],
            current["context_digest"],
        )
    assert records[0]["error_code"] == "STATEMENT_AI_AUTH_FAILED"
    assert "raw_content" not in records[0]
