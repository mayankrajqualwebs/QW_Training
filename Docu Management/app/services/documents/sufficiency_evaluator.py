"""
Context Sufficiency Evaluator
=============================
Stage 2 decision service: evaluates whether the retrieved and reranked
chunks contain sufficient evidence to answer the user's question, or whether
to expand retrieval, escalate to full-document Map-Reduce, or report
insufficient evidence.
"""

from dataclasses import dataclass, field
import json
import logging
import os
import re
from typing import Any, Literal

from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

SufficiencyAction = Literal[
    "answer",
    "broader_retrieval",
    "document_summary",
    "insufficient_evidence",
]

_ALLOWED_ACTIONS = {
    "answer",
    "broader_retrieval",
    "document_summary",
    "insufficient_evidence",
}


@dataclass
class SufficiencyEvaluation:
    context_sufficient: bool
    recommended_action: SufficiencyAction
    missing_information: list[str] = field(default_factory=list)
    reason: str = ""


def _format_chunks_for_eval(chunks: list[dict[str, Any]], max_chars: int = 8000) -> str:
    parts: list[str] = []
    total = 0
    for idx, ch in enumerate(chunks, start=1):
        text = (ch.get("text") or "").strip()
        if not text:
            continue
        score = ch.get("rerank_score", ch.get("similarity", 0.0))
        header = f"[Chunk {ch.get('chunk_index', idx)} | Pages: {ch.get('page_numbers', [])} | Score: {score:.3f}]"
        block = f"{header}\n{text}"
        if total + len(block) > max_chars:
            break
        parts.append(block)
        total += len(block) + 2
    return "\n\n".join(parts)


def evaluate_context_sufficiency(
    question: str,
    chunks: list[dict[str, Any]],
    can_expand: bool = True,
    model_name: str | None = None,
) -> SufficiencyEvaluation:
    """
    Evaluate whether `chunks` contain enough evidence to answer `question`.
    Falls back safely on timeout or invalid JSON.
    """
    if not chunks:
        return SufficiencyEvaluation(
            context_sufficient=False,
            recommended_action="broader_retrieval" if can_expand else "insufficient_evidence",
            missing_information=["No relevant chunks were retrieved."],
            reason="Retrieval returned zero chunks.",
        )

    api_key = os.getenv("GEMINI_API_KEY")
    selected_model = model_name or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    if not api_key:
        return SufficiencyEvaluation(
            context_sufficient=True,
            recommended_action="answer",
            reason="GEMINI_API_KEY missing; defaulting to answer.",
        )

    evidence_text = _format_chunks_for_eval(chunks)
    allowed_note = (
        '"answer", "broader_retrieval", "document_summary", "insufficient_evidence"'
        if can_expand
        else '"answer", "document_summary", "insufficient_evidence" (broader_retrieval already exhausted)'
    )

    prompt = (
        "Evaluate whether the retrieved document chunks are sufficient to answer the user's question.\n"
        "Distinguish carefully between:\n"
        "- answer: chunks contain enough evidence to answer accurately.\n"
        "- broader_retrieval: answer may exist elsewhere in the document, need more chunks.\n"
        "- document_summary: user needs document-wide synthesis across all sections.\n"
        "- insufficient_evidence: document content cannot support an answer.\n\n"
        f"Allowed recommended_action values: {allowed_note}\n\n"
        f"USER QUESTION:\n{question}\n\n"
        f"RETRIEVED CHUNKS ({len(chunks)}):\n{evidence_text}\n\n"
        "Respond ONLY with valid JSON:\n"
        '{"context_sufficient": true/false, "recommended_action": "...", '
        '"missing_information": ["..."], "reason": "..."}'
    )

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=15000,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    try:
        resp = client.models.generate_content(
            model=selected_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.0,
                max_output_tokens=250,
            ),
        )
        raw = (resp.text or "").strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
        parsed = json.loads(raw)

        action = parsed.get("recommended_action", "answer")
        if action not in _ALLOWED_ACTIONS:
            action = "answer"
        if action == "broader_retrieval" and not can_expand:
            action = "insufficient_evidence"

        return SufficiencyEvaluation(
            context_sufficient=bool(parsed.get("context_sufficient", action == "answer")),
            recommended_action=action,
            missing_information=list(parsed.get("missing_information") or []),
            reason=str(parsed.get("reason") or ""),
        )
    except Exception as exc:
        logger.warning("Sufficiency evaluator failed, falling back to answer: %s", exc)
        return SufficiencyEvaluation(
            context_sufficient=True,
            recommended_action="answer",
            reason="Evaluator fallback due to transient error.",
        )
    finally:
        client.close()
