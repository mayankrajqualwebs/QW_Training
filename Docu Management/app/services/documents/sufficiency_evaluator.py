
"""
Intent Router
=============

Stage 1 decision service.

Classifies a user's document-related request into:

1. rag
   Specific questions, facts, definitions, sections, pages,
   tables, figures, or targeted document queries.

2. document_summary
   Requests for an overall, full-document, or complete summary.

Decision strategy:
    1. Validate document and query.
    2. Detect deterministic intent.
    3. Use Gemini for ambiguous requests.
    4. Retrieve relevant chunks only for RAG requests.

Important:
    Embedding similarity measures semantic relevance, not user intent.
    Therefore, retrieval confidence must never override intent classification.
"""

from dataclasses import dataclass, field
import json
import logging
import os
import re
from typing import Any, Literal

from google import genai
from google.genai import types

from app.services.documents.search import search_similar_chunks


logger = logging.getLogger(__name__)

IntentType = Literal["rag", "document_summary"]


# ============================================================
# Configuration
# ============================================================

DEFAULT_TOP_K = 5

GEMINI_CONFIDENCE_THRESHOLD = 0.70

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


# ============================================================
# Scoped query patterns
# ============================================================

# These patterns indicate that the user is asking about a
# particular part of the document rather than the entire file.

_SCOPED_PATTERNS = [
    r"\bchapter\s+\d+\b",
    r"\bsection\s+[\w\d.-]+\b",
    r"\b[\w-]+\s+section\b",
    r"\bpage\s+\d+\b",
    r"\bpages\s+\d+\s*(?:-|–|to)\s*\d+\b",
    r"\btable\s+\d+\b",
    r"\bfigure\s+\d+\b",
    r"\bchart\s+\d+\b",
    r"\bparagraph\s+\d+\b",
    r"\bappendix\s+[a-z0-9]+\b",
    r"\bpricing\s+section\b",
    r"\bfindings\s+in\b",
    r"\bin\s+the\s+(?:first|last|specific)\s+page\b",
    r"\bon\s+page\s+\d+\b",
]

_SCOPED_REGEX = re.compile(
    "|".join(_SCOPED_PATTERNS),
    re.IGNORECASE,
)


# ============================================================
# Global document summary patterns
# ============================================================

_GLOBAL_SUMMARY_PATTERNS = [
    # Direct summary requests
    r"\bsummarize\s+(?:this\s+|the\s+)?"
    r"(?:(?:entire|whole|full|complete)\s+)?"
    r"(?:document|file|pdf|docx|doc)\b",

    r"\bsummarise\s+(?:this\s+|the\s+)?"
    r"(?:(?:entire|whole|full|complete)\s+)?"
    r"(?:document|file|pdf|docx|doc)\b",

    # Overall summary
    r"\b(?:full|complete|entire|whole|overall|detailed|comprehensive)"
    r"\s+summary\b",

    r"\bsummary\s+of\s+(?:this\s+|the\s+)?"
    r"(?:(?:entire|whole|full|complete)\s+)?"
    r"(?:document|file|pdf|docx|doc)\b",

    # Overview requests
    r"\b(?:give|provide|generate|create|prepare|make)"
    r"\s+(?:me\s+)?(?:a\s+|the\s+)?"
    r"(?:(?:full|complete|overall|detailed|comprehensive)\s+)?"
    r"(?:summary|overview)\b",

    r"\boverview\s+of\s+(?:this\s+|the\s+)?"
    r"(?:(?:entire|whole|full|complete)\s+)?"
    r"(?:document|file|pdf|docx|doc)\b",

    # Common summary expressions
    r"\btl;?dr\b",

    r"\bsummarize\s+everything\b",
    r"\bsummarise\s+everything\b",

    r"\bmain\s+takeaways\s+of\s+(?:this\s+|the\s+)?document\b",

    r"\bkey\s+takeaways\s+from\s+(?:this\s+|the\s+)?document\b",

    r"\bhelp\s+me\s+understand\s+everything\s+in\s+"
    r"(?:this\s+|the\s+)?(?:document|file|pdf)\b",

    r"\bwhat\s+are\s+the\s+main\s+"
    r"(?:rules|points|topics)\s+covered\s+here\b",

    r"^(?:summary|overview|summarize|summarise|tl;?dr)$",
]

_GLOBAL_SUMMARY_REGEX = re.compile(
    "|".join(_GLOBAL_SUMMARY_PATTERNS),
    re.IGNORECASE,
)


# ============================================================
# Result model
# ============================================================

@dataclass
class IntentRoutingResult:

    intent: IntentType

    decision_source: str

    confidence: float

    initial_chunks: list[dict[str, Any]] = field(
        default_factory=list
    )

    retrieval_performed: bool = False

    retrieval_confidence: float | None = None


# ============================================================
# Query normalization
# ============================================================

def _normalize_question(question: str) -> str:
    """
    Normalize a user question before classification.
    """

    if not question:
        return ""

    clean = question.strip()

    clean = re.sub(r"\s+", " ", clean)

    return clean


# ============================================================
# Deterministic intent detection
# ============================================================

def _detect_deterministic_intent(
    question: str,
) -> tuple[IntentType | None, float, str]:
    """
    Detect clear summary or scoped RAG requests.

    Returns:
        (intent, confidence, decision_source)

    None means that the query is ambiguous and requires
    Gemini classification.
    """

    if not question:
        return "rag", 1.0, "empty_query"

    # Scoped requests take priority.

    if _SCOPED_REGEX.search(question):

        return (
            "rag",
            0.95,
            "scoped_query",
        )

    # Explicit document-wide summary requests.

    if _GLOBAL_SUMMARY_REGEX.search(question):

        return (
            "document_summary",
            0.95,
            "phrase_match",
        )

    return None, 0.0, "ambiguous"


# ============================================================
# Gemini intent classification
# ============================================================

def _classify_intent_with_gemini(
    question: str,
) -> tuple[IntentType, float]:

    """
    Classify ambiguous user requests using Gemini.

    Returns:
        (intent, confidence)

    Safely defaults to RAG if Gemini fails.
    """

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:

        logger.warning(
            "GEMINI_API_KEY missing. Defaulting to RAG."
        )

        return "rag", 0.50

    model_name = os.getenv(
        "GEMINI_MODEL",
        DEFAULT_GEMINI_MODEL,
    )

    prompt = f"""
You are an intent classification system for a document
management platform.

Classify the user's request into exactly one category.

CATEGORY 1: document_summary

Choose this when the user wants:
- A complete summary of the active document.
- An overall overview of the entire document.
- Main takeaways from the complete document.
- A comprehensive summary of the file.
- A high-level explanation covering the document as a whole.

CATEGORY 2: rag

Choose this when the user wants:
- A specific fact or answer.
- An explanation of a particular topic.
- Information from a specific section or page.
- A definition, value, date, person, or policy detail.
- Information about a table, chart, figure, or paragraph.
- A targeted question that can be answered using relevant chunks.

IMPORTANT:
- Do not confuse semantic relevance with user intent.
- If the request is about a specific topic, choose rag.
- If the user explicitly requests an overall document summary,
  choose document_summary.
- When uncertain, choose rag.

USER QUESTION:
{question}

Return ONLY valid JSON:

{{
    "intent": "rag",
    "confidence": 0.95
}}

or

{{
    "intent": "document_summary",
    "confidence": 0.95
}}
"""

    client = None

    try:

        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=10000,
                retry_options=types.HttpRetryOptions(
                    attempts=1
                ),
            ),
        )

        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.0,
                max_output_tokens=100,
            ),
        )

        raw = (response.text or "").strip()

        if not raw:

            raise ValueError(
                "Gemini returned an empty response."
            )

        # Remove Markdown code fences.

        raw = re.sub(
            r"^```(?:json)?\s*|\s*```$",
            "",
            raw,
            flags=re.IGNORECASE,
        ).strip()

        parsed = json.loads(raw)

        intent = parsed.get("intent")

        confidence = float(
            parsed.get("confidence", 0.50)
        )

        if intent not in (
            "rag",
            "document_summary",
        ):

            raise ValueError(
                f"Invalid Gemini intent: {intent}"
            )

        if not 0.0 <= confidence <= 1.0:

            raise ValueError(
                "Gemini confidence is outside valid range."
            )

        # Low-confidence summary decisions are unsafe.
        # Fall back to RAG instead.

        if (
            intent == "document_summary"
            and confidence < GEMINI_CONFIDENCE_THRESHOLD
        ):

            logger.info(
                "Gemini summary confidence too low: %.2f",
                confidence,
            )

            return "rag", confidence

        return intent, confidence

    except Exception as exc:

        logger.warning(
            "Gemini intent classification failed: %s",
            exc,
        )

        return "rag", 0.50

    finally:

        if client is not None:

            try:
                client.close()

            except Exception:
                logger.debug(
                    "Unable to close Gemini client.",
                    exc_info=True,
                )


# ============================================================
# Retrieval confidence
# ============================================================

def _calculate_retrieval_confidence(
    chunks: list[dict[str, Any]],
) -> float:
    """
    Calculate retrieval confidence for diagnostic purposes.

    This score DOES NOT determine intent.

    It can be used by the RAG pipeline to decide whether
    retrieved context is sufficiently relevant.
    """

    if not chunks:
        return 0.0

    try:

        top_score = float(
            chunks[0].get("similarity", 0.0)
        )

        return round(
            max(0.0, min(1.0, top_score)),
            4,
        )

    except (TypeError, ValueError):

        return 0.0


# ============================================================
# Backward-compatible deterministic router
# ============================================================

def route_user_intent(
    question: str,
    document_id: str | None = None,
) -> IntentType:

    """
    Lightweight deterministic router.

    Preserved for backward compatibility.

    No database or Gemini calls.
    """

    if not document_id or not str(document_id).strip():

        return "rag"

    clean_question = _normalize_question(question)

    intent, _, _ = _detect_deterministic_intent(
        clean_question
    )

    return intent or "rag"


# ============================================================
# Main intent router
# ============================================================

def route_intent_with_retrieval(
    question: str,
    document_id: str | None = None,
    organization_id: str | None = None,
    project_id: str | None = None,
    top_k: int = DEFAULT_TOP_K,
) -> IntentRoutingResult:

    """
    Main Stage 1 intent router.

    Flow:

        1. Validate document and query.
        2. Perform deterministic classification.
        3. If ambiguous, classify using Gemini.
        4. If document_summary, skip retrieval.
        5. If rag, retrieve relevant chunks.
        6. Return intent and initial chunks.

    Embedding retrieval never overrides intent classification.
    """

    # --------------------------------------------------------
    # 1. Validate document
    # --------------------------------------------------------

    if not document_id or not str(document_id).strip():

        return IntentRoutingResult(
            intent="rag",
            decision_source="no_document",
            confidence=1.0,
        )

    clean_question = _normalize_question(question)

    # --------------------------------------------------------
    # 2. Validate query
    # --------------------------------------------------------

    if not clean_question:

        return IntentRoutingResult(
            intent="rag",
            decision_source="empty_query",
            confidence=1.0,
        )

    # --------------------------------------------------------
    # 3. Deterministic classification
    # --------------------------------------------------------

    intent, confidence, source = (
        _detect_deterministic_intent(
            clean_question
        )
    )

    if intent is not None:

        # Summary requests do not require chunk retrieval.

        if intent == "document_summary":

            return IntentRoutingResult(
                intent="document_summary",
                decision_source=source,
                confidence=confidence,
                initial_chunks=[],
                retrieval_performed=False,
            )

        # Scoped RAG requests proceed to retrieval.

        if intent == "rag":

            return _retrieve_rag_chunks(
                question=clean_question,
                document_id=document_id,
                organization_id=organization_id,
                project_id=project_id,
                top_k=top_k,
                decision_source=source,
                intent_confidence=confidence,
            )

    # --------------------------------------------------------
    # 4. Gemini fallback
    # --------------------------------------------------------

    fallback_intent, fallback_confidence = (
        _classify_intent_with_gemini(
            clean_question
        )
    )

    # --------------------------------------------------------
    # 5. Route based on Gemini classification
    # --------------------------------------------------------

    if fallback_intent == "document_summary":

        return IntentRoutingResult(
            intent="document_summary",
            decision_source="gemini_fallback",
            confidence=round(
                fallback_confidence,
                4,
            ),
            initial_chunks=[],
            retrieval_performed=False,
        )

    # --------------------------------------------------------
    # 6. RAG retrieval
    # --------------------------------------------------------

    return _retrieve_rag_chunks(
        question=clean_question,
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
        top_k=top_k,
        decision_source="gemini_fallback",
        intent_confidence=fallback_confidence,
    )


# ============================================================
# RAG retrieval helper
# ============================================================

def _retrieve_rag_chunks(
    question: str,
    document_id: str,
    organization_id: str | None,
    project_id: str | None,
    top_k: int,
    decision_source: str,
    intent_confidence: float,
) -> IntentRoutingResult:

    """
    Retrieve relevant document chunks after RAG intent
    has been established.
    """

    try:

        chunks = search_similar_chunks(
            query=question,
            top_k=max(1, min(int(top_k), 20)),
            document_id=document_id,
            organization_id=organization_id,
            project_id=project_id,
        )

        chunks = chunks or []

        retrieval_confidence = (
            _calculate_retrieval_confidence(
                chunks
            )
        )

        return IntentRoutingResult(
            intent="rag",
            decision_source=decision_source,
            confidence=round(
                intent_confidence,
                4,
            ),
            initial_chunks=chunks,
            retrieval_performed=True,
            retrieval_confidence=retrieval_confidence,
        )

    except Exception:

        logger.exception(
            "RAG retrieval failed for document_id=%s",
            document_id,
        )

        # Do not change the classified intent merely because
        # retrieval failed. The caller can handle empty context.

        return IntentRoutingResult(
            intent="rag",
            decision_source=f"{decision_source}_retrieval_failed",
            confidence=round(
                intent_confidence,
                4,
            ),
            initial_chunks=[],
            retrieval_performed=True,
            retrieval_confidence=0.0,
        )
