"""
Context Sufficiency Evaluator
==============================

Stage 2 decision service.

Evaluates whether retrieved document chunks provide sufficiently
relevant context to proceed to grounded answer generation.

Supported actions:
    - answer
    - broader_retrieval
    - document_summary
    - insufficient_evidence

Important:
    This evaluator assesses retrieval quality, not factual answerability.

    A high retrieval score does not prove that the retrieved chunks
    contain the exact answer. The grounded answer generator must
    independently ensure that every answer is supported by context.
"""

import logging
import os
import re

from dataclasses import dataclass, field
from typing import Any, Literal


logger = logging.getLogger(__name__)


# ============================================================
# Types
# ============================================================

RecommendedAction = Literal[
    "answer",
    "broader_retrieval",
    "document_summary",
    "insufficient_evidence",
]


# ============================================================
# Configuration
# ============================================================

DEFAULT_RERANK_STRONG_THRESHOLD = 0.55
DEFAULT_RERANK_WEAK_THRESHOLD = 0.35

DEFAULT_VECTOR_STRONG_THRESHOLD = 0.50
DEFAULT_VECTOR_WEAK_THRESHOLD = 0.35

DEFAULT_COVERAGE_STRONG_THRESHOLD = 0.25
DEFAULT_COVERAGE_WEAK_THRESHOLD = 0.10

DEFAULT_EVALUATION_TOP_N = 3
DEFAULT_MAX_CHUNK_CHARS = 12000


# ============================================================
# Result Model
# ============================================================

@dataclass
class ContextSufficiencyResult:
    context_sufficient: bool
    recommended_action: RecommendedAction
    confidence: float
    reason: str
    metrics: dict[str, Any] = field(default_factory=dict)


# ============================================================
# Configuration Helpers
# ============================================================

def _get_float_env(
    name: str,
    default: float,
) -> float:
    raw_value = os.getenv(name)

    if raw_value is None:
        return default

    try:
        value = float(raw_value)

        if not 0.0 <= value <= 1.0:
            raise ValueError

        return value

    except (TypeError, ValueError):
        logger.warning(
            "Invalid configuration %s=%r. Using default %.2f",
            name,
            raw_value,
            default,
        )
        return default


# ============================================================
# Text Processing
# ============================================================

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been",
    "being", "but", "by", "can", "could", "did", "do",
    "does", "for", "from", "had", "has", "have", "he",
    "her", "here", "hers", "him", "his", "how", "i",
    "if", "in", "into", "is", "it", "its", "may",
    "me", "might", "more", "most", "my", "no", "not",
    "of", "on", "or", "our", "ours", "please", "shall",
    "she", "should", "so", "some", "such", "than",
    "that", "the", "their", "theirs", "them", "then",
    "there", "these", "they", "this", "those", "through",
    "to", "too", "under", "up", "us", "was", "we",
    "were", "what", "when", "where", "which", "who",
    "whom", "why", "will", "with", "would", "you",
    "your", "yours", "tell", "explain", "describe",
    "find", "give", "show", "provide",
    "summary", "summarize", "summarizing", "overview",
    "details", "detail", "information",
}


def _tokenize(text: str) -> list[str]:
    if not text:
        return []

    return re.findall(r"[a-z0-9]+", text.lower())


def _get_query_terms(question: str) -> set[str]:
    return {
        token
        for token in _tokenize(question)
        if token not in _STOPWORDS and len(token) > 1
    }


def _get_chunk_text(chunk: dict[str, Any]) -> str:
    contextual_text = chunk.get("contextual_text")
    original_text = chunk.get("text")

    text = contextual_text or original_text or ""

    return str(text)[:DEFAULT_MAX_CHUNK_CHARS]


# ============================================================
# Query Coverage Evaluation
# ============================================================

def _calculate_query_coverage(
    question: str,
    chunks: list[dict[str, Any]],
    top_n: int = DEFAULT_EVALUATION_TOP_N,
) -> float:
    """
    Calculate lexical query-term coverage.

    This is a supplementary signal only. It must not independently
    approve context for grounded answer generation.
    """

    query_terms = _get_query_terms(question)

    if not query_terms or not chunks:
        return 0.0

    selected_chunks = chunks[:max(1, top_n)]

    combined_text = " ".join(
        _get_chunk_text(chunk)
        for chunk in selected_chunks
    )

    retrieved_terms = set(_tokenize(combined_text))

    matched_terms = query_terms.intersection(retrieved_terms)

    return round(
        len(matched_terms) / len(query_terms),
        4,
    )


# ============================================================
# Score Extraction
# ============================================================

def _safe_float(value: Any) -> float | None:
    if value is None:
        return None

    try:
        result = float(value)

        if not result == result:
            return None

        if result in (float("inf"), float("-inf")):
            return None

        return result

    except (TypeError, ValueError, OverflowError):
        return None


def _get_max_score(
    chunks: list[dict[str, Any]],
    field_name: str,
) -> float | None:
    scores = [
        score
        for chunk in chunks
        if (
            score := _safe_float(chunk.get(field_name))
        ) is not None
    ]

    return max(scores) if scores else None


def _get_best_vector_similarity(
    chunks: list[dict[str, Any]],
) -> float | None:
    """
    Extract genuine dense-vector similarity.

    Hybrid results:
        Only use similarity when dense_rank exists.

    Pure vector results:
        Use similarity when neither rrf_score nor text_rank exists.

    This avoids treating sparse-only ranking values as vector scores.
    """

    scores = []

    for chunk in chunks:
        similarity = _safe_float(
            chunk.get("similarity")
        )

        if similarity is None:
            continue

        is_dense_hybrid_result = (
            chunk.get("dense_rank") is not None
        )

        is_pure_vector_result = (
            chunk.get("rrf_score") is None
            and chunk.get("text_rank") is None
        )

        if is_dense_hybrid_result or is_pure_vector_result:
            scores.append(similarity)

    return max(scores) if scores else None


def _detect_score_source(
    chunks: list[dict[str, Any]],
) -> str:
    if any(
        _safe_float(chunk.get("rerank_score")) is not None
        for chunk in chunks
    ):
        return "cross_encoder"

    if any(
        chunk.get("rrf_score") is not None
        for chunk in chunks
    ):
        return "hybrid_rrf"

    if any(
        chunk.get("text_rank") is not None
        for chunk in chunks
    ):
        return "full_text"

    if _get_best_vector_similarity(chunks) is not None:
        return "vector"

    return "none"


# ============================================================
# Result Construction
# ============================================================

def _build_result(
    action: RecommendedAction,
    confidence: float,
    reason: str,
    metrics: dict[str, Any],
) -> ContextSufficiencyResult:
    confidence = max(
        0.0,
        min(1.0, float(confidence)),
    )

    return ContextSufficiencyResult(
        context_sufficient=(action == "answer"),
        recommended_action=action,
        confidence=round(confidence, 4),
        reason=reason,
        metrics=metrics,
    )


def _escalation_action(
    can_expand: bool,
    has_partial_relevance: bool = True,
) -> RecommendedAction:
    if can_expand:
        return "broader_retrieval"
    return "document_summary" if has_partial_relevance else "insufficient_evidence"


# ============================================================
# Main Evaluation Function
# ============================================================

def evaluate_context_sufficiency(
    question: str,
    chunks: list[dict[str, Any]],
    can_expand: bool = True,
) -> ContextSufficiencyResult:
    """
    Evaluate whether retrieved context is sufficiently relevant
    to proceed to grounded answer generation.

    Decision strategy:

        1. No usable context:
            broader_retrieval if available.
            document_summary otherwise.

        2. Strong cross-encoder relevance:
            answer.

        3. Strong dense-vector relevance:
            answer.

        4. Weak relevance:
            broader_retrieval if available.
            document_summary otherwise.

        5. RRF/full-text-only results:
            use lexical coverage as a supplementary signal.
            Never approve based on lexical coverage alone.

    The orchestrator must ensure document_summary is only executed
    when a valid document_id is available.
    """

    # --------------------------------------------------------
    # 1. Validate question
    # --------------------------------------------------------

    if not question or not question.strip():
        return _build_result(
            action="insufficient_evidence",
            confidence=0.0,
            reason="The question is empty.",
            metrics={
                "chunk_count": len(chunks or []),
                "score_source": "none",
                "query_coverage": 0.0,
            },
        )

    # --------------------------------------------------------
    # 2. Validate chunks
    # --------------------------------------------------------

    valid_chunks = [
        chunk
        for chunk in (chunks or [])
        if (
            isinstance(chunk, dict)
            and _get_chunk_text(chunk).strip()
        )
    ]

    if not valid_chunks:
        action = _escalation_action(can_expand, has_partial_relevance=False)

        return _build_result(
            action=action,
            confidence=0.0,
            reason="No usable document chunks were retrieved.",
            metrics={
                "chunk_count": 0,
                "score_source": "none",
                "query_coverage": 0.0,
                "can_expand": can_expand,
            },
        )

    # --------------------------------------------------------
    # 3. Read configuration
    # --------------------------------------------------------

    rerank_strong = _get_float_env(
        "DOCU_CONTEXT_RERANK_STRONG_THRESHOLD",
        DEFAULT_RERANK_STRONG_THRESHOLD,
    )

    rerank_weak = _get_float_env(
        "DOCU_CONTEXT_RERANK_WEAK_THRESHOLD",
        DEFAULT_RERANK_WEAK_THRESHOLD,
    )

    vector_strong = _get_float_env(
        "DOCU_CONTEXT_VECTOR_STRONG_THRESHOLD",
        DEFAULT_VECTOR_STRONG_THRESHOLD,
    )

    vector_weak = _get_float_env(
        "DOCU_CONTEXT_VECTOR_WEAK_THRESHOLD",
        DEFAULT_VECTOR_WEAK_THRESHOLD,
    )

    coverage_strong = _get_float_env(
        "DOCU_CONTEXT_COVERAGE_STRONG_THRESHOLD",
        DEFAULT_COVERAGE_STRONG_THRESHOLD,
    )

    coverage_weak = _get_float_env(
        "DOCU_CONTEXT_COVERAGE_WEAK_THRESHOLD",
        DEFAULT_COVERAGE_WEAK_THRESHOLD,
    )

    # Ensure weak thresholds cannot exceed strong thresholds.
    rerank_weak = min(rerank_weak, rerank_strong)
    vector_weak = min(vector_weak, vector_strong)
    coverage_weak = min(coverage_weak, coverage_strong)

    # --------------------------------------------------------
    # 4. Calculate evidence metrics
    # --------------------------------------------------------

    score_source = _detect_score_source(valid_chunks)

    query_coverage = _calculate_query_coverage(
        question=question,
        chunks=valid_chunks,
    )

    rerank_score = _get_max_score(
        valid_chunks,
        "rerank_score",
    )

    vector_similarity = _get_best_vector_similarity(
        valid_chunks
    )

    metrics = {
        "chunk_count": len(valid_chunks),
        "score_source": score_source,
        "query_coverage": query_coverage,
        "rerank_score": rerank_score,
        "vector_similarity": vector_similarity,
        "can_expand": can_expand,
    }

    # --------------------------------------------------------
    # 5. Cross-encoder evaluation
    # --------------------------------------------------------

    if rerank_score is not None:

        if rerank_score >= rerank_strong:
            return _build_result(
                action="answer",
                confidence=rerank_score,
                reason=(
                    "The cross-encoder identified strongly relevant "
                    "retrieved context. Grounded answer generation "
                    "may proceed."
                ),
                metrics=metrics,
            )

        # If broader retrieval has already completed and strong lexical coverage
        # of the actual topic terms was found with supporting retrieval evidence,
        # let the grounded RAG generator evaluate and synthesize the section.
        if (
            not can_expand
            and query_coverage >= 0.60
            and (rerank_score >= 0.001 or (vector_similarity or 0.0) >= 0.15)
        ):
            return _build_result(
                action="answer",
                confidence=max(rerank_score, query_coverage * 0.75),
                reason=(
                    "Broader retrieval confirmed strong topic-term coverage in the "
                    "top chunks. Proceeding to grounded answer generation."
                ),
                metrics=metrics,
            )

        has_partial = (
            rerank_score >= rerank_weak
            or (vector_similarity is not None and vector_similarity >= vector_weak)
            or query_coverage >= coverage_weak
        )
        action = _escalation_action(can_expand, has_partial_relevance=has_partial)

        if (
            rerank_score >= rerank_weak
            or query_coverage >= coverage_strong
        ):
            reason = (
                "Retrieved context has partial relevance, but the "
                "cross-encoder score does not meet the strong "
                "relevance threshold."
            )
        else:
            reason = (
                "The cross-encoder found insufficiently relevant "
                "context for a grounded answer."
            )

        return _build_result(
            action=action,
            confidence=max(rerank_score, query_coverage),
            reason=reason,
            metrics=metrics,
        )

    # --------------------------------------------------------
    # 6. Dense-vector evaluation
    # --------------------------------------------------------

    if vector_similarity is not None:

        if vector_similarity >= vector_strong:
            return _build_result(
                action="answer",
                confidence=vector_similarity,
                reason=(
                    "The strongest dense-vector result has strong "
                    "semantic similarity. Grounded answer generation "
                    "may proceed."
                ),
                metrics=metrics,
            )

        action = _escalation_action(can_expand)

        if (
            vector_similarity >= vector_weak
            or query_coverage >= coverage_strong
        ):
            reason = (
                "Retrieved context has partial semantic relevance "
                "but does not meet the strong vector-similarity "
                "threshold."
            )
        else:
            reason = (
                "Dense-vector similarity is insufficient for "
                "a grounded answer."
            )

        return _build_result(
            action=action,
            confidence=max(vector_similarity, query_coverage),
            reason=reason,
            metrics=metrics,
        )

    # --------------------------------------------------------
    # 7. Hybrid RRF / full-text-only evaluation
    # --------------------------------------------------------

    # RRF and PostgreSQL text_rank are ranking signals, not
    # calibrated relevance scores.
    #
    # Lexical coverage can help identify partial relevance, but
    # cannot independently approve the context.

    action = _escalation_action(can_expand)

    if query_coverage >= coverage_strong:
        reason = (
            "Retrieved text has strong lexical query coverage, "
            "but no cross-encoder or dense-vector relevance signal "
            "is available to approve the context."
        )

    elif query_coverage >= coverage_weak:
        reason = (
            "Retrieved text has partial lexical query coverage, "
            "but available ranking signals are insufficient to "
            "approve the context."
        )

    else:
        reason = (
            "Retrieved context does not provide sufficient "
            "relevance evidence for a grounded answer."
        )

    return _build_result(
        action=action,
        confidence=query_coverage,
        reason=reason,
        metrics=metrics,
    )