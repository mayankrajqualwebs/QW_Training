"""
Parallel Map Summarization
==========================
Summarizes token-bounded document batches in parallel using Gemini with
bounded concurrency, exponential backoff + jitter on transient errors (429/503),
per-request timeouts, and strict batch-order preservation.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import os
import random
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types

from app.schemas.summarization import (
    IntermediateMapSummary,
    SummaryBatch,
    SummaryConfig,
)
from app.services.documents.chunking import count_tokens

load_dotenv()
logger = logging.getLogger(__name__)

_MAP_SYSTEM_INSTRUCTION = """
You are a precise document summarization assistant.

Rules:
1. Summarize ONLY the supplied document content.
2. Preserve important facts, definitions, findings, numbers, and technical details.
3. Do NOT invent facts or introduce outside information.
4. Preserve section and page references where useful.
5. Avoid unnecessary repetition and produce a concise, structured intermediate summary.
"""


def _is_transient_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "429",
            "503",
            "504",
            "deadline",
            "rate limit",
            "high demand",
            "unavailable",
            "timeout",
        )
    )


def _summarize_single_batch(
    batch: SummaryBatch,
    config: SummaryConfig,
    model_name: str | None = None,
) -> IntermediateMapSummary:
    """
    Summarize a single SummaryBatch with retry + exponential backoff + jitter
    and multi-model fallback.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing from environment.")

    selected_model = model_name or os.getenv("GEMINI_MODEL")
    if not selected_model:
        raise RuntimeError("GEMINI_MODEL is missing from environment.")

    models_to_try = [selected_model]
    for fallback in ["gemini-2.5-flash", "gemini-2.0-flash"]:
        if fallback not in models_to_try:
            models_to_try.append(fallback)

    prompt = (
        f"Summarize the following document excerpt in approximately "
        f"{config.map_output_target_chars} characters.\n\n"
        f"EXCERPT (Batch {batch.batch_index}):\n{batch.text}"
    )

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=config.request_timeout_ms,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )

    last_error: Exception | None = None
    try:
        for attempt in range(config.retry_attempts):
            for current_model in models_to_try:
                try:
                    response = client.models.generate_content(
                        model=current_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=_MAP_SYSTEM_INSTRUCTION,
                            temperature=0.2,
                            max_output_tokens=600,
                        ),
                    )
                    summary_text = (response.text or "").strip()
                    if not summary_text:
                        raise RuntimeError(
                            f"Batch {batch.batch_index}: Gemini returned an empty summary."
                        )

                    return IntermediateMapSummary(
                        batch_index=batch.batch_index,
                        summary_text=summary_text,
                        token_count=count_tokens(summary_text),
                        model_name=current_model,
                    )
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "Batch %s failed on model %s (attempt %s/%s): %s",
                        batch.batch_index,
                        current_model,
                        attempt + 1,
                        config.retry_attempts,
                        exc,
                    )
                    if not _is_transient_error(exc):
                        raise

            if attempt < config.retry_attempts - 1:
                # Exponential backoff with jitter
                delay = (2 ** attempt) + random.uniform(0.1, 0.8)
                time.sleep(delay)

        raise RuntimeError(
            f"Batch {batch.batch_index} failed after {config.retry_attempts} attempts: {last_error}"
        )
    finally:
        client.close()


def map_summarize_batches(
    batches: list[SummaryBatch],
    config: SummaryConfig | None = None,
    model_name: str | None = None,
) -> list[IntermediateMapSummary]:
    """
    Summarize all batches in parallel with bounded concurrency, preserving
    the original batch_index order in the returned list.
    """
    if not batches:
        return []

    cfg = config or SummaryConfig()
    worker_count = min(cfg.parallel_workers, len(batches))
    results: list[IntermediateMapSummary] = []

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_to_batch = {
            executor.submit(_summarize_single_batch, batch, cfg, model_name): batch.batch_index
            for batch in batches
        }
        for future in as_completed(future_to_batch):
            batch_idx = future_to_batch[future]
            try:
                results.append(future.result())
            except Exception as exc:
                logger.error("Map summarization failed for batch %s: %s", batch_idx, exc)
                raise

    results.sort(key=lambda item: item.batch_index)
    return results
