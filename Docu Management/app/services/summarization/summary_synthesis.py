"""
Final Synthesis
===============
Generates the final coherent full-document summary from the reduced
intermediate summaries, document metadata, and section structure.
"""

import logging
import os
import random
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types

from app.schemas.summarization import ReductionResult, SummaryConfig
from app.services.documents.chunking import count_tokens
from app.services.summarization.summary_map import _is_transient_error

load_dotenv()
logger = logging.getLogger(__name__)

_SYNTHESIS_SYSTEM_INSTRUCTION = """
You are an expert technical and business document synthesizer.

Rules:
1. Synthesize a coherent, well-structured full-document summary using ONLY the provided intermediate summaries.
2. Cover the entire document, preserving main topics, important findings, and key technical terminology.
3. Do NOT invent facts or introduce outside information.
4. Eliminate redundant repetition across sections.
5. Keep the output clear, accurate, and within the configured length limit.
"""


def synthesize_final_summary(
    reduction_result: ReductionResult,
    document_name: str,
    document_type: str,
    section_outline: list[str] | None = None,
    config: SummaryConfig | None = None,
    model_name: str | None = None,
) -> tuple[str, str]:
    """
    Generate the final full-document summary from reduced intermediate summaries.

    Returns:
        Tuple of (final_summary_text, model_used).
    """
    cfg = config or SummaryConfig()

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

    outline_str = (
        "\n".join(f"- {s}" for s in section_outline[:30])
        if section_outline
        else "Not available"
    )

    prompt = (
        f"Document Name: {document_name}\n"
        f"Document Type: {document_type}\n"
        f"Section Structure:\n{outline_str}\n\n"
        f"INTERMEDIATE SUMMARIES:\n{reduction_result.reduced_text}\n\n"
        f"Write a comprehensive, well-structured full-document summary."
    )

    prompt_tokens = count_tokens(prompt)
    if prompt_tokens > cfg.max_final_context_tokens:
        raise ValueError(
            f"Final synthesis prompt ({prompt_tokens} tokens) exceeds "
            f"max_final_context_tokens ({cfg.max_final_context_tokens})."
        )

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=cfg.request_timeout_ms,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )

    last_error: Exception | None = None
    try:
        for attempt in range(cfg.retry_attempts):
            for current_model in models_to_try:
                try:
                    response = client.models.generate_content(
                        model=current_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=_SYNTHESIS_SYSTEM_INSTRUCTION,
                            temperature=0.2,
                            max_output_tokens=cfg.final_output_tokens,
                        ),
                    )
                    summary_text = (response.text or "").strip()
                    if not summary_text:
                        raise RuntimeError("Gemini returned an empty final summary.")
                    return summary_text, current_model
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "Final synthesis failed on model %s (attempt %s/%s): %s",
                        current_model,
                        attempt + 1,
                        cfg.retry_attempts,
                        exc,
                    )
                    if not _is_transient_error(exc):
                        raise

            if attempt < cfg.retry_attempts - 1:
                time.sleep((2 ** attempt) + random.uniform(0.1, 0.8))

        raise RuntimeError(
            f"Final synthesis failed after {cfg.retry_attempts} attempts: {last_error}"
        )
    finally:
        client.close()
