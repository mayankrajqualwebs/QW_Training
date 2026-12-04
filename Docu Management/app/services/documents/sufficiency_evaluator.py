
"""
Context Sufficiency Evaluator
==============================

Stage 2 decision service.

Evaluates whether retrieved document chunks provide enough relevant
evidence to answer a user's question.

Responsibilities:
    1. Validate the question and retrieved chunks.
    2. Measure query-term coverage in retrieved context.
    3. Evaluate available retrieval and reranking signals.
    4. Determine whether the current context is sufficient.
    5. Recommend one controlled next action.

Supported actions:
    - answer
    - broader_retrieval
    - document_summary
    - insufficient_evidence

Important:
    Retrieval scores have different meanings and scales.

    rerank_score:
        Cross-encoder sigmoid-transformed relevance score.
        Not a calibrated probability.

    similarity:
        Vector similarity when a dense result is available.
        Never assume it contains a vector score for every search mode.

    rrf_score:
        Reciprocal Rank Fusion score.

    text_rank:
        PostgreSQL full-text search ranking score.

    These scores must not be treated as interchangeable.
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

# Cross-encoder sigmoid score thresholds.
# These are initial heuristics and should be tuned using real queries.
DEFAULT_RERANK_STRONG_THRESHOLD = 0.55
DEFAULT_RERANK_WEAK_THRESHOLD = 0.35

# Vector cosine similarity thresholds.
DEFAULT_VECTOR_STRONG_THRESHOLD = 0.50
DEFAULT_VECTOR_WEAK_THRESHOLD = 0.35

# Query-term coverage thresholds.
DEFAULT_COVERAGE_STRONG_THRESHOLD = 0.25
DEFAULT_COVERAGE_WEAK_THRESHOLD = 0.10

# Number of highest-ranked chunks used for coverage evaluation.
DEFAULT_EVALUATION_TOP_N = 3

# Maximum number of characters inspected per chunk.
DEFAULT_MAX_CHUNK_CHARS = 12000


# ============================================================
# Result Model
# ============================================================

@dataclass
class ContextSufficiencyResult:
    """
    Structured result returned to the AI orchestrator.

    context_sufficient:
        True when the current retrieved context is sufficient
        for grounded answer generation.

    recommended_action:
        The next action the orchestrator should perform.

    confidence:
        Heuristic evaluation score between 0 and 1.
        This is NOT a calibrated probability.

    reason:
        Human-readable explanation of the decision.

    metrics:
        Diagnostic measurements useful for logging and debugging.
    """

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
    """
    Read and validate a floating-point environment setting.
    """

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
}


def _tokenize(text: str) -> list[str]:
    """
    Extract normalized alphanumeric tokens.
    """

    if not text:
        return []

    return re.findall(
        r"[a-z0-9]+",
        text.lower(),
    )


def _get_query_terms(question: str) -> set[str]:
    """
    Extract meaningful query terms.

    Stopwords are removed so that common grammatical words
    do not artificially increase query coverage.
    """

    return {
        token
        for token in _tokenize(question)
        if token not in _STOPWORDS and len(token) > 1
    }


def _get_chunk_text(chunk: dict[str, Any]) -> str:
    """
    Extract searchable text from a retrieved chunk.

    Contextual text is preferred because it may contain
    additional document and section context.
    """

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
    Calculate the proportion of meaningful query terms found
    in the combined text of the highest-ranked chunks.

    This is a lexical coverage heuristic, not a semantic score.

    Example:
        Query terms: reimbursement, limit, travel

        Retrieved text contains:
            reimbursement
            limit

        Coverage = 2 / 3 = 0.6667
    """

    query_terms = _get_query_terms(question)

    if not query_terms or not chunks:
        return 0.0

    selected_chunks = chunks[:max(1, top_n)]

    combined_text = " ".join(
        _get_chunk_text(chunk)
        for chunk in selected_chunks
    )

    retrieved_terms = set(
        _tokenize(combined_text)
    )

    matched_terms = query_terms.intersection(
        retrieved_terms
    )

    return round(
        len(matched_terms) / len(query_terms),
        4,
    )


# ============================================================
# Score Extraction
# ============================================================

def _safe_float(value: Any) -> float | None:
    """
    Safely convert a score to float.
    """

    if value is None:
        return None

    try:
        result = float(value)

        if result != result:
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
    """
    Get the highest valid score for a particular score field.
    """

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
    Extract a genuine dense-vector similarity score.

    In hybrid search, similarity can be an RRF fallback for
    sparse-only chunks in the current search implementation.

    Therefore, only use similarity when:
        - the chunk has a dense_rank (hybrid search), or
        - the chunk has neither rrf_score nor text_rank
          (pure vector search).

    This prevents sparse RRF values from being mistaken
    for cosine similarity.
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
    """
    Identify which retrieval signals are available.
    """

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
    """
    Construct a normalized evaluator result.
    """

    confidence = max(
        0.0,
        min(1.0, float(confidence)),
    )

    sufficient = action == "answer"

    return ContextSufficiencyResult(
        context_sufficient=sufficient,
        recommended_action=action,
        confidence=round(confidence, 4),
        reason=reason,
        metrics=metrics,
    )


# ============================================================
# Main Evaluation Function
# ============================================================

def evaluate_context_sufficiency(
    question: str,
    chunks: list[dict[str, Any]],
    can_expand: bool = True,
) -> ContextSufficiencyResult:
    """
    Evaluate whether retrieved document context is sufficient.

    Args:
        question:
            Original user question.

        chunks:
            Retrieved and optionally reranked document chunks.

        can_expand:
            True if the orchestrator is allowed to perform
            one broader retrieval attempt.

            False means broader retrieval has already been
            attempted. The evaluator must not request it again.

    Returns:
        ContextSufficiencyResult

    Decision strategy:

        1. Empty or unusable context:
            broader_retrieval if can_expand.
            document_summary otherwise.

        2. Strong cross-encoder relevance:
            answer.

        3. Strong dense-vector relevance:
            answer.

        4. Strong lexical coverage:
            answer.

        5. Weak evidence:
            broader_retrieval if can_expand.
            document_summary otherwise.

    Note:
        document_summary is an escalation recommendation.
        The orchestrator is responsible for checking that
        a document_id exists before invoking summarization.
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
    # 2. Validate and normalize chunks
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

        action: RecommendedAction = (
            "broader_retrieval"
            if can_expand
            else "document_summary"
        )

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
                    "The cross-encoder identified sufficiently "
                    "relevant retrieved context."
                ),
                metrics=metrics,
            )

        if (
            rerank_score >= rerank_weak
            or query_coverage >= coverage_strong
        ):

            action = (
                "broader_retrieval"
                if can_expand
                else "document_summary"
            )

            return _build_result(
                action=action,
                confidence=max(
                    rerank_score,
                    query_coverage,
                ),
                reason=(
                    "Retrieved context has partial relevance, "
                    "but the strongest cross-encoder score "
                    "does not meet the sufficient-context threshold."
                ),
                metrics=metrics,
            )

        action = (
            "broader_retrieval"
            if can_expand
            else "document_summary"
        )

        return _build_result(
            action=action,
            confidence=rerank_score,
            reason=(
                "The cross-encoder found insufficiently relevant "
                "context for a grounded answer."
            ),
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
                    "The strongest dense-vector result has "
                    "sufficient semantic similarity."
                ),
                metrics=metrics,
            )

        if (
            vector_similarity >= vector_weak
            or query_coverage >= coverage_strong
        ):

            action = (
                "broader_retrieval"
                if can_expand
                else "document_summary"
            )

            return _build_result(
                action=action,
                confidence=max(
                    vector_similarity,
                    query_coverage,
                ),
                reason=(
                    "Retrieved context has partial semantic "
                    "relevance but does not meet the strong "
                    "vector-similarity threshold."
                ),
                metrics=metrics,
            )

    # --------------------------------------------------------
    # 7. Hybrid or full-text evaluation
    # --------------------------------------------------------

    # RRF and PostgreSQL text_rank are ranking signals,
    # not calibrated relevance probabilities.
    #
    # For these modes, query-term coverage is used as a
    # supplementary lexical evidence signal.

    if query_coverage >= coverage_strong:

        return _build_result(
            action="answer",
            confidence=query_coverage,
            reason=(
                "The retrieved context contains a strong "
                "coverage of the meaningful query terms."
            ),
            metrics=metrics,
        )

    if query_coverage >= coverage_weak:

        action = (
            "broader_retrieval"
            if can_expand
            else "document_summary"
        )

        return _build_result(
            action=action,
            confidence=query_coverage,
            reason=(
                "The retrieved context contains partial query-term "
                "coverage but may not contain enough evidence."
            ),
            metrics=metrics,
        )

    # --------------------------------------------------------
    # 8. Insufficient evidence / escalation
    # --------------------------------------------------------

    if can_expand:

        return _build_result(
            action="broader_retrieval",
            confidence=query_coverage,
            reason=(
                "The retrieved context does not provide enough "
                "relevance evidence. One broader retrieval attempt "
                "is recommended."
            ),
            metrics=metrics,
        )

    return _build_result(
        action="document_summary",
        confidence=query_coverage,
        reason=(
            "The broader retrieval attempt did not provide "
            "sufficient evidence. Full-document summarization "
            "is recommended as the next escalation."
        ),
        metrics=metrics,
    )
