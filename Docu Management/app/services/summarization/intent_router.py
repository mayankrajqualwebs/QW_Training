"""
Intent Router
=============
Stage 1 decision service: classifies a user's request into "rag" or
"document_summary" using deterministic phrase matching, existing embedding
retrieval confidence, and a lightweight Gemini fallback for uncertain cases.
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

# Specific scope indicators that must keep the request on the RAG pipeline
_SCOPED_EXCLUSION_PATTERNS = [
    r"\bchapter\s+\d+\b",
    r"\bsection\s+[\w\d.]+\b",
    r"\b[\w-]+\s+section\b",
    r"\bpage\s+\d+\b",
    r"\bpages\s+\d+\s*[-–to]+\s*\d+\b",
    r"\btable\b",
    r"\bfigure\b",
    r"\bchart\b",
    r"\bparagraph\b",
    r"\bappendix\b",
    r"\bpricing\b",
    r"\bfindings\s+in\b",
]

# Global document-level summary phrases
_GLOBAL_SUMMARY_PATTERNS = [
    r"\bsummariz(?:e|ing)\s+(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|pdf|docx|doc)\b",
    r"\b(?:full|complete|entire|whole|overall|detailed)\s+summary\b",
    r"\bsummary\s+of\s+(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|pdf|docx|doc)\b",
    r"\boverview\s+of\s+(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|pdf|docx|doc)\b",
    r"^(?:summary|overview)$",
    r"\bprovide\s+(?:a|the|an)?\s*(?:detailed\s+)?(?:summary|overview)\b",
    r"\btl;?dr\b",
    r"\bgive\s+me\s+(?:a|the)\s+(?:summary|overview)\b",
    r"\bhelp\s+me\s+understand\s+everything\s+in\s+(?:this|the)\s+(?:document|file|pdf)\b",
    r"\bwhat\s+are\s+the\s+main\s+(?:rules|points|topics)\s+covered\s+here\b",
]

_SCOPED_REGEX = re.compile("|".join(_SCOPED_EXCLUSION_PATTERNS), re.IGNORECASE)
_GLOBAL_SUMMARY_REGEX = re.compile("|".join(_GLOBAL_SUMMARY_PATTERNS), re.IGNORECASE)


@dataclass
class IntentRoutingResult:
    intent: IntentType
    decision_source: str
    confidence: float
    initial_chunks: list[dict[str, Any]] = field(default_factory=list)


def route_user_intent(
    question: str,
    document_id: str | None = None,
) -> IntentType:
    """
    Lightweight deterministic phrase-matching router (no DB or LLM calls).
    Preserved for fast checks and backward compatibility.
    """
    if not document_id or not str(document_id).strip():
        return "rag"

    if not question or not question.strip():
        return "rag"

    clean_q = question.strip()

    if _SCOPED_REGEX.search(clean_q):
        return "rag"

    if _GLOBAL_SUMMARY_REGEX.search(clean_q):
        return "document_summary"

    return "rag"


def _classify_intent_with_gemini(question: str) -> tuple[IntentType, float]:
    """
    Lightweight Gemini fallback classifier for uncertain queries.
    Returns (intent, confidence), defaulting safely to ("rag", 0.5) on error.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    if not api_key:
        return "rag", 0.5

    prompt = (
        "Classify the user's question about a document into one of two intents:\n"
        '- "document_summary": asks for an overall summary, full overview, or main takeaways of the entire document.\n'
        '- "rag": asks a specific question, fact, definition, or about a specific section/topic.\n\n'
        f"Question: {question}\n\n"
        'Respond ONLY with valid JSON: {"intent": "rag" or "document_summary", "confidence": 0.0 to 1.0}'
    )

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=10000,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    try:
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=60),
        )
        raw = (resp.text or "").strip()
        # Strip markdown code fences if present
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
        parsed = json.loads(raw)
        intent_val = parsed.get("intent")
        conf_val = float(parsed.get("confidence", 0.7))
        if intent_val in ("rag", "document_summary"):
            return intent_val, max(0.0, min(1.0, conf_val))
    except Exception as exc:
        logger.warning("Gemini intent fallback failed, defaulting to rag: %s", exc)
    finally:
        client.close()

    return "rag", 0.5


def route_intent_with_retrieval(
    question: str,
    document_id: str | None = None,
    organization_id: str | None = None,
    project_id: str | None = None,
    top_k: int = 5,
    search_mode: str = "hybrid",
    rerank: bool = True,
) -> IntentRoutingResult:
    """
    Stage 1 Intent Router:
    1. Fast phrase check for unambiguous global summary requests.
    2. Vector + hybrid search using existing search_similar_chunks() (retaining chunks).
    3. Retrieval confidence evaluation.
    4. Lightweight Gemini fallback only when intent remains uncertain.
    """
    if not document_id or not str(document_id).strip():
        return IntentRoutingResult(
            intent="rag",
            decision_source="no_document",
            confidence=1.0,
            initial_chunks=[],
        )

    clean_q = (question or "").strip()
    if not clean_q:
        return IntentRoutingResult(
            intent="rag",
            decision_source="empty_query",
            confidence=1.0,
            initial_chunks=[],
        )

    # 1. Fast deterministic phrase match
    if not _SCOPED_REGEX.search(clean_q) and _GLOBAL_SUMMARY_REGEX.search(clean_q):
        return IntentRoutingResult(
            intent="document_summary",
            decision_source="phrase_match",
            confidence=0.95,
            initial_chunks=[],
        )

    # 2. Reuse existing embedding + hybrid search + reranking
    chunks = search_similar_chunks(
        query=clean_q,
        top_k=top_k,
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
    )

    # 3. Evaluate retrieval confidence
    if chunks:
        top_score = float(chunks[0].get("rerank_score") or 0.0)
        second_score = float(chunks[1].get("similarity", 0.0)) if len(chunks) > 1 else 0.0
        score_gap = top_score - second_score

        if top_score >= 0.45 or score_gap >= 0.15:
            return IntentRoutingResult(
                intent="rag",
                decision_source="embedding_retrieval",
                confidence=round(min(0.99, max(0.75, top_score)), 4),
                initial_chunks=chunks,
            )

    # 4. Uncertain case -> lightweight Gemini intent classifier
    fallback_intent, fallback_conf = _classify_intent_with_gemini(clean_q)
    return IntentRoutingResult(
        intent=fallback_intent,
        decision_source="gemini_fallback",
        confidence=round(fallback_conf, 4),
        initial_chunks=chunks,
    )
