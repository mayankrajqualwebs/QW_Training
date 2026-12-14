"""Tests for centralized GeminiService (lifecycle, fallback, retries, usage, streaming, concurrency)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

from app.services.ai.gemini_service import GeminiService, GeminiUsage, extract_usage


class _SampleSchema(BaseModel):
    answer: str


def _make_fake_client():
    client = MagicMock()
    client.models = MagicMock()
    return client


def test_startup_and_shutdown_lifecycle(monkeypatch):
    fake_client = _make_fake_client()
    ctor = MagicMock(return_value=fake_client)
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", ctor)

    svc = GeminiService()
    svc.startup(api_key="test-key")
    assert svc.get_client(api_key="test-key") is fake_client
    ctor.assert_called_once_with(api_key="test-key")

    svc.shutdown()
    fake_client.close.assert_called_once()
    assert svc._client is None


def test_generate_text_and_usage_extraction(monkeypatch):
    fake_client = _make_fake_client()
    fake_client.models.generate_content.return_value = SimpleNamespace(
        text="Grounded reply",
        usage_metadata=SimpleNamespace(
            prompt_token_count=120,
            candidates_token_count=35,
            total_token_count=155,
        ),
    )
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", lambda **kw: fake_client)

    svc = GeminiService()
    res = svc.generate_text(
        service="answer_generation",
        operation="test_op",
        contents="Hello",
        model="gemini-2.5-flash",
        timeout_ms=12345,
        api_key="test-key",
    )
    assert res.text == "Grounded reply"
    assert res.model == "gemini-2.5-flash"
    assert res.trace is not None
    assert res.trace.success is True
    assert res.trace.fallback_used is False
    assert res.trace.usage == GeminiUsage(input_tokens=120, output_tokens=35, total_tokens=155)

    call_cfg = fake_client.models.generate_content.call_args.kwargs["config"]
    assert call_cfg.http_options.timeout == 12345


def test_missing_usage_metadata_handled_gracefully():
    assert extract_usage(SimpleNamespace(text="ok")) == GeminiUsage(None, None, None)


def test_generate_structured_and_model_fallback(monkeypatch):
    fake_client = _make_fake_client()

    def side_effect(*, model, contents, config):
        if model == "primary-model":
            raise RuntimeError("503 UNAVAILABLE")
        return SimpleNamespace(
            text='{"answer": "Fallback worked"}',
            parsed=None,
            usage_metadata=None,
        )

    fake_client.models.generate_content.side_effect = side_effect
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", lambda **kw: fake_client)

    svc = GeminiService()
    res = svc.generate_structured(
        service="test",
        operation="structured_fallback",
        contents="Prompt",
        response_schema=_SampleSchema,
        model="primary-model",
        fallback_models=("gemini-2.5-flash",),
        api_key="test-key",
    )
    assert res.parsed == _SampleSchema(answer="Fallback worked")
    assert res.model == "gemini-2.5-flash"
    assert res.trace is not None
    assert res.trace.fallback_used is True
    assert res.trace.attempts == 2


def test_retry_limit_and_non_transient_failure(monkeypatch):
    fake_client = _make_fake_client()
    fake_client.models.generate_content.side_effect = RuntimeError("503 UNAVAILABLE")
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", lambda **kw: fake_client)

    svc = GeminiService()
    with pytest.raises(RuntimeError, match="503"):
        svc.generate_text(
            service="summarization",
            operation="retry_test",
            contents="Prompt",
            model="gemini-2.5-flash",
            fallback_models=(),
            retry_attempts=2,
            backoff=False,
            api_key="test-key",
        )
    assert fake_client.models.generate_content.call_count == 2

    fake_client.models.generate_content.reset_mock()
    fake_client.models.generate_content.side_effect = ValueError("Invalid argument")
    with pytest.raises(ValueError, match="Invalid argument"):
        svc.generate_text(
            service="summarization",
            operation="non_transient",
            contents="Prompt",
            model="gemini-2.5-flash",
            fallback_models=(),
            retry_attempts=3,
            backoff=False,
            api_key="test-key",
        )
    assert fake_client.models.generate_content.call_count == 1


def test_generate_stream_with_fallback(monkeypatch):
    fake_client = _make_fake_client()

    def stream_side_effect(*, model, contents, config):
        if model == "primary-model":
            raise RuntimeError("503 high demand")
        return iter(
            [
                SimpleNamespace(text="Hello "),
                SimpleNamespace(
                    text="World",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=10, candidates_token_count=2, total_token_count=12
                    ),
                ),
            ]
        )

    fake_client.models.generate_content_stream.side_effect = stream_side_effect
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", lambda **kw: fake_client)

    svc = GeminiService()
    chunks = list(
        svc.generate_stream(
            service="answer_generation",
            operation="stream_test",
            contents="Prompt",
            model="primary-model",
            fallback_models=("gemini-2.5-flash",),
            api_key="test-key",
        )
    )
    assert chunks == ["Hello ", "World"]


def test_concurrent_requests_share_client_safely(monkeypatch):
    fake_client = _make_fake_client()
    fake_client.models.generate_content.side_effect = lambda **kw: SimpleNamespace(
        text=f"reply:{kw['contents']}",
        usage_metadata=None,
    )
    ctor = MagicMock(return_value=fake_client)
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", ctor)

    svc = GeminiService()
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                lambda idx: svc.generate_text(
                    service="concurrency",
                    operation="parallel",
                    contents=f"q{idx}",
                    model="gemini-2.5-flash",
                    api_key="test-key",
                ).text,
                range(12),
            )
        )

    assert ctor.call_count == 1
    assert results == [f"reply:q{i}" for i in range(12)]


def test_non_transient_structured_error_stops_without_fallback(monkeypatch, caplog):
    fake_client = _make_fake_client()
    fake_client.models.generate_content.side_effect = PermissionError("401 Unauthorized")
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", lambda **kw: fake_client)

    svc = GeminiService()
    with caplog.at_level("INFO"):
        with pytest.raises(PermissionError, match="401"):
            svc.generate_structured(
                service="answer_generation",
                operation="non_transient_structured",
                contents="Prompt",
                response_schema=_SampleSchema,
                model="primary-model",
                fallback_models=("gemini-2.5-flash", "gemini-2.0-flash"),
                http_retry_attempts=2,
                api_key="test-key",
            )

    assert fake_client.models.generate_content.call_count == 1
    assert any("attempts=1 fallback_used=False success=False" in r.message for r in caplog.records)


def test_stream_post_chunk_failure_does_not_retry_and_pre_yield_non_503_does_not_fallback(
    monkeypatch, caplog
):
    fake_client = _make_fake_client()

    def failing_after_chunk(*, model, contents, config):
        def _gen():
            yield SimpleNamespace(text="Partial ")
            raise RuntimeError("503 stream drop")

        return _gen()

    fake_client.models.generate_content_stream.side_effect = failing_after_chunk
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", lambda **kw: fake_client)

    svc = GeminiService()
    emitted: list[str] = []
    with caplog.at_level("INFO"):
        with pytest.raises(RuntimeError, match="503 stream drop"):
            for chunk in svc.generate_stream(
                service="answer_generation",
                operation="stream_mid_fail",
                contents="Prompt",
                model="primary-model",
                fallback_models=("gemini-2.5-flash",),
                http_retry_attempts=2,
                api_key="test-key",
            ):
                emitted.append(chunk)

    assert emitted == ["Partial "]
    assert fake_client.models.generate_content_stream.call_count == 1
    assert any("attempts=1 fallback_used=False success=False" in r.message for r in caplog.records)

    # Pre-yield non-503/non-high-demand error must not trigger fallback
    fake_client.models.generate_content_stream.reset_mock()
    fake_client.models.generate_content_stream.side_effect = ValueError("400 Bad Request")
    with pytest.raises(ValueError, match="400 Bad Request"):
        list(
            svc.generate_stream(
                service="answer_generation",
                operation="stream_non_503",
                contents="Prompt",
                model="primary-model",
                fallback_models=("gemini-2.5-flash",),
                api_key="test-key",
            )
        )
    assert fake_client.models.generate_content_stream.call_count == 1


def test_http_retry_attempts_config_and_lazy_reinit_after_shutdown(monkeypatch):
    clients = [_make_fake_client(), _make_fake_client()]
    clients[1].models.generate_content.return_value = SimpleNamespace(
        text="Reinitialized", usage_metadata=None
    )
    ctor = MagicMock(side_effect=clients)
    monkeypatch.setattr("app.services.ai.gemini_service.genai.Client", ctor)

    svc = GeminiService()
    svc.startup(api_key="test-key")
    svc.shutdown()
    svc.shutdown()  # Repeated shutdown must not double-close
    clients[0].close.assert_called_once()

    res = svc.generate_text(
        service="test",
        operation="reinit",
        contents="Hi",
        model="gemini-2.5-flash",
        http_retry_attempts=2,
        api_key="test-key",
    )
    assert res.text == "Reinitialized"
    assert ctor.call_count == 2
    cfg = clients[1].models.generate_content.call_args.kwargs["config"]
    assert cfg.http_options.retry_options.attempts == 2
