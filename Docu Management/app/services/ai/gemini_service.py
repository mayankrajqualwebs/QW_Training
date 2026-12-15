"""
Centralized Gemini Service
==========================
Thread-safe shared client lifecycle, model fallback, per-request timeout/retry
configuration, structured output validation, usage extraction, and tracing.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
import random
import threading
import time
from typing import Any, Callable, Iterator, Optional, Type, TypeVar
import uuid

from google import genai
from google.genai import types
from pydantic import BaseModel

logger = logging.getLogger(__name__)

TModel = TypeVar("TModel", bound=BaseModel)


@dataclass(frozen=True)
class GeminiUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(frozen=True)
class GeminiTraceRecord:
    request_id: str
    service: str
    operation: str
    model: str
    attempts: int
    fallback_used: bool
    success: bool
    latency_ms: float
    usage: GeminiUsage
    error: str | None = None


@dataclass(frozen=True)
class GeminiGenerationResult:
    text: str
    model: str
    parsed: Any = None
    trace: GeminiTraceRecord | None = None


def extract_usage(response: Any) -> GeminiUsage:
    """Safely extract token counts from a google-genai response or chunk."""
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return GeminiUsage()
    return GeminiUsage(
        input_tokens=getattr(usage, "prompt_token_count", None),
        output_tokens=getattr(usage, "candidates_token_count", None),
        total_tokens=getattr(usage, "total_token_count", None),
    )


def default_is_transient_error(exc: Exception) -> bool:
    """Detect transient 429/503/timeout/connection errors from Gemini."""
    msg = str(exc).upper()
    return any(
        marker in msg
        for marker in (
            "503",
            "429",
            "UNAVAILABLE",
            "RESOURCE_EXHAUSTED",
            "TIMEOUT",
            "TIMED OUT",
            "CONNECTION",
            "INTERNAL",
        )
    )


def default_is_stream_fallback_error(exc: Exception) -> bool:
    """Match the original streaming fallback eligibility (503 / high demand)."""
    msg = str(exc).lower()
    return "503" in msg or "high demand" in msg


class GeminiService:
    """Centralized, thread-safe Gemini client and request-tracing service."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: genai.Client | None = None
        self._client_api_key: str | None = None

    def startup(self, api_key: str | None = None) -> None:
        """Initialize the shared Gemini client during application startup if key is set."""
        resolved_key = api_key or os.getenv("GEMINI_API_KEY")
        if not resolved_key:
            return
        with self._lock:
            if self._client is not None and self._client_api_key == resolved_key:
                return
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:
                    pass
            self._client = genai.Client(api_key=resolved_key)
            self._client_api_key = resolved_key

    def shutdown(self) -> None:
        """Close and clear the shared Gemini client during application shutdown."""
        with self._lock:
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:
                    pass
                self._client = None
                self._client_api_key = None

    def get_client(self, api_key: str | None = None) -> genai.Client:
        """Return a thread-safe shared genai.Client, lazily creating it if needed."""
        resolved_key = api_key or os.getenv("GEMINI_API_KEY")
        if not resolved_key:
            raise RuntimeError("GEMINI_API_KEY is missing from environment.")
        with self._lock:
            if self._client is not None and self._client_api_key == resolved_key:
                return self._client
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:
                    pass
            self._client = genai.Client(api_key=resolved_key)
            self._client_api_key = resolved_key
            return self._client

    @staticmethod
    def resolve_model_chain(
        primary_model: str | None = None,
        fallback_models: tuple[str, ...] = ("gemini-2.5-flash", "gemini-2.0-flash"),
    ) -> list[str]:
        selected = primary_model or os.getenv("GEMINI_MODEL")
        if not selected:
            raise RuntimeError("GEMINI_MODEL is missing from environment.")
        chain = [selected]
        for fb in fallback_models:
            if fb not in chain:
                chain.append(fb)
        return chain

    @staticmethod
    def _build_config(
        *,
        temperature: float = 0.2,
        max_output_tokens: int | None = None,
        system_instruction: str | None = None,
        response_mime_type: str | None = None,
        response_schema: Any = None,
        timeout_ms: int | None = None,
        http_retry_attempts: int = 1,
    ) -> types.GenerateContentConfig:
        kwargs: dict[str, Any] = {"temperature": temperature}
        if max_output_tokens is not None:
            kwargs["max_output_tokens"] = max_output_tokens
        if system_instruction is not None:
            kwargs["system_instruction"] = system_instruction
        if response_mime_type is not None:
            kwargs["response_mime_type"] = response_mime_type
        if response_schema is not None:
            kwargs["response_schema"] = response_schema
        if timeout_ms is not None:
            kwargs["http_options"] = types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=http_retry_attempts),
            )
        return types.GenerateContentConfig(**kwargs)

    @staticmethod
    def _emit_trace(trace: GeminiTraceRecord) -> None:
        logger.info(
            "gemini_call request_id=%s service=%s operation=%s model=%s "
            "attempts=%d fallback_used=%s success=%s latency_ms=%.1f "
            "input_tokens=%s output_tokens=%s total_tokens=%s%s",
            trace.request_id,
            trace.service,
            trace.operation,
            trace.model,
            trace.attempts,
            trace.fallback_used,
            trace.success,
            trace.latency_ms,
            trace.usage.input_tokens,
            trace.usage.output_tokens,
            trace.usage.total_tokens,
            f" error={trace.error}" if trace.error else "",
        )

    def generate_text(
        self,
        *,
        service: str,
        operation: str,
        contents: Any,
        model: str | None = None,
        fallback_models: tuple[str, ...] = (),
        temperature: float = 0.2,
        max_output_tokens: int | None = None,
        system_instruction: str | None = None,
        timeout_ms: int | None = 30000,
        http_retry_attempts: int = 1,
        retry_attempts: int = 1,
        backoff: bool = False,
        is_transient_fn: Callable[[Exception], bool] = default_is_transient_error,
        request_id: str | None = None,
        api_key: str | None = None,
    ) -> GeminiGenerationResult:
        """Execute a traced non-streaming text generation call with optional retries/fallbacks."""
        req_id = request_id or uuid.uuid4().hex[:12]
        models_to_try = self.resolve_model_chain(model, fallback_models)
        client = self.get_client(api_key=api_key)
        config = self._build_config(
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            system_instruction=system_instruction,
            timeout_ms=timeout_ms,
            http_retry_attempts=http_retry_attempts,
        )

        start_ts = time.perf_counter()
        attempts_made = 0
        last_error: Exception | None = None
        primary_model = models_to_try[0]

        for retry_idx in range(max(1, retry_attempts)):
            for current_model in models_to_try:
                attempts_made += 1
                try:
                    response = client.models.generate_content(
                        model=current_model,
                        contents=contents,
                        config=config,
                    )
                    text = (getattr(response, "text", None) or "").strip()
                    if not text:
                        raise RuntimeError("Gemini returned an empty response.")
                    usage = extract_usage(response)
                    trace = GeminiTraceRecord(
                        request_id=req_id,
                        service=service,
                        operation=operation,
                        model=current_model,
                        attempts=attempts_made,
                        fallback_used=(current_model != primary_model),
                        success=True,
                        latency_ms=(time.perf_counter() - start_ts) * 1000.0,
                        usage=usage,
                    )
                    self._emit_trace(trace)
                    return GeminiGenerationResult(
                        text=text,
                        model=current_model,
                        trace=trace,
                    )
                except Exception as exc:
                    last_error = exc
                    if not is_transient_fn(exc):
                        break

            if last_error is not None and not is_transient_fn(last_error):
                break
            if backoff and retry_idx < retry_attempts - 1:
                time.sleep((2 ** retry_idx) + random.uniform(0.1, 0.8))

        trace = GeminiTraceRecord(
            request_id=req_id,
            service=service,
            operation=operation,
            model=primary_model,
            attempts=attempts_made,
            fallback_used=len(models_to_try) > 1 and attempts_made > 1,
            success=False,
            latency_ms=(time.perf_counter() - start_ts) * 1000.0,
            usage=GeminiUsage(),
            error=type(last_error).__name__ if last_error else "UnknownError",
        )
        self._emit_trace(trace)
        assert last_error is not None
        raise last_error

    def generate_structured(
        self,
        *,
        service: str,
        operation: str,
        contents: Any,
        response_schema: Type[TModel],
        model: str | None = None,
        fallback_models: tuple[str, ...] = ("gemini-2.5-flash", "gemini-2.0-flash"),
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        system_instruction: str | None = None,
        timeout_ms: int | None = 30000,
        http_retry_attempts: int = 1,
        retry_attempts: int = 1,
        is_transient_fn: Callable[[Exception], bool] = default_is_transient_error,
        request_id: str | None = None,
        api_key: str | None = None,
    ) -> GeminiGenerationResult:
        """Execute a traced structured JSON generation call validated against response_schema."""
        req_id = request_id or uuid.uuid4().hex[:12]
        models_to_try = self.resolve_model_chain(model, fallback_models)
        client = self.get_client(api_key=api_key)
        config = self._build_config(
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=response_schema,
            timeout_ms=timeout_ms,
            http_retry_attempts=http_retry_attempts,
        )

        start_ts = time.perf_counter()
        attempts_made = 0
        last_error: Exception | None = None
        primary_model = models_to_try[0]

        for _ in range(max(1, retry_attempts)):
            for current_model in models_to_try:
                attempts_made += 1
                try:
                    response = client.models.generate_content(
                        model=current_model,
                        contents=contents,
                        config=config,
                    )
                    parsed_attr = getattr(response, "parsed", None)
                    if parsed_attr is not None:
                        parsed_obj = response_schema.model_validate(parsed_attr)
                        raw_text = ""
                    else:
                        raw_text = (getattr(response, "text", None) or "").strip()
                        if not raw_text:
                            raise RuntimeError("Gemini returned an empty structured response.")
                        parsed_obj = response_schema.model_validate_json(raw_text)

                    usage = extract_usage(response)
                    trace = GeminiTraceRecord(
                        request_id=req_id,
                        service=service,
                        operation=operation,
                        model=current_model,
                        attempts=attempts_made,
                        fallback_used=(current_model != primary_model),
                        success=True,
                        latency_ms=(time.perf_counter() - start_ts) * 1000.0,
                        usage=usage,
                    )
                    self._emit_trace(trace)
                    return GeminiGenerationResult(
                        text=raw_text,
                        model=current_model,
                        parsed=parsed_obj,
                        trace=trace,
                    )
                except Exception as exc:
                    last_error = exc
                    if not is_transient_fn(exc):
                        break

            if last_error is not None and not is_transient_fn(last_error):
                break

        trace = GeminiTraceRecord(
            request_id=req_id,
            service=service,
            operation=operation,
            model=primary_model,
            attempts=attempts_made,
            fallback_used=len(models_to_try) > 1 and attempts_made > 1,
            success=False,
            latency_ms=(time.perf_counter() - start_ts) * 1000.0,
            usage=GeminiUsage(),
            error=type(last_error).__name__ if last_error else "UnknownError",
        )
        self._emit_trace(trace)
        assert last_error is not None
        raise last_error

    def generate_stream(
        self,
        *,
        service: str,
        operation: str,
        contents: Any,
        model: str | None = None,
        fallback_models: tuple[str, ...] = ("gemini-2.5-flash", "gemini-2.0-flash"),
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        system_instruction: str | None = None,
        timeout_ms: int | None = 30000,
        http_retry_attempts: int = 1,
        is_stream_fallback_fn: Callable[[Exception], bool] = default_is_stream_fallback_error,
        request_id: str | None = None,
        api_key: str | None = None,
    ) -> Iterator[str]:
        """Stream text chunks from Gemini with model fallback and traced completion."""
        req_id = request_id or uuid.uuid4().hex[:12]
        models_to_try = self.resolve_model_chain(model, fallback_models)
        client = self.get_client(api_key=api_key)
        config = self._build_config(
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            system_instruction=system_instruction,
            timeout_ms=timeout_ms,
            http_retry_attempts=http_retry_attempts,
        )

        start_ts = time.perf_counter()
        attempts_made = 0
        primary_model = models_to_try[0]
        last_error: Exception | None = None

        for current_model in models_to_try:
            attempts_made += 1
            yielded_any = False
            last_usage = GeminiUsage()
            try:
                stream = client.models.generate_content_stream(
                    model=current_model,
                    contents=contents,
                    config=config,
                )
                for chunk in stream:
                    chunk_usage = extract_usage(chunk)
                    if chunk_usage.total_tokens is not None or chunk_usage.input_tokens is not None:
                        last_usage = chunk_usage
                    text = getattr(chunk, "text", None)
                    if text:
                        yielded_any = True
                        yield text

                trace = GeminiTraceRecord(
                    request_id=req_id,
                    service=service,
                    operation=operation,
                    model=current_model,
                    attempts=attempts_made,
                    fallback_used=(current_model != primary_model),
                    success=True,
                    latency_ms=(time.perf_counter() - start_ts) * 1000.0,
                    usage=last_usage,
                )
                self._emit_trace(trace)
                return
            except Exception as exc:
                last_error = exc
                if yielded_any or not is_stream_fallback_fn(exc):
                    trace = GeminiTraceRecord(
                        request_id=req_id,
                        service=service,
                        operation=operation,
                        model=current_model,
                        attempts=attempts_made,
                        fallback_used=(current_model != primary_model),
                        success=False,
                        latency_ms=(time.perf_counter() - start_ts) * 1000.0,
                        usage=last_usage,
                        error=type(exc).__name__,
                    )
                    self._emit_trace(trace)
                    raise

        trace = GeminiTraceRecord(
            request_id=req_id,
            service=service,
            operation=operation,
            model=primary_model,
            attempts=attempts_made,
            fallback_used=len(models_to_try) > 1 and attempts_made > 1,
            success=False,
            latency_ms=(time.perf_counter() - start_ts) * 1000.0,
            usage=GeminiUsage(),
            error=type(last_error).__name__ if last_error else "UnknownError",
        )
        self._emit_trace(trace)
        if last_error is not None:
            raise last_error


gemini_service = GeminiService()
