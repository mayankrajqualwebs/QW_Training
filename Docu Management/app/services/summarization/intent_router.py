
"""
Intent Router
=============
Stage 1 decision service.

Responsibilities:
- Identify whole-document summary requests.
- Keep topic-specific and location-specific questions on RAG.
- Use Gemini only when deterministic classification is inconclusive.
- Retrieve initial chunks for RAG requests.

Retrieval relevance is evaluated separately by Stage 2.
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

IntentType = Literal["rag", "document_summary", "document_edit"]


# ---------------------------------------------------------------------
# 0. Deterministic document-edit patterns
# ---------------------------------------------------------------------

_INFORMATIONAL_QUESTION_PREFIX_REGEX = re.compile(
    r"^\s*(?:what|how|why|when|where|who|which|whose|whom|does|do|did|is|are|was|were|explain|summarize|describe|tell\s+me)\b",
    re.IGNORECASE,
)

_DOCUMENT_EDIT_PATTERNS = [
    r"(?:^|\b(?:please|can\s+you|could\s+you|would\s+you)\s+)(?:replace|swap|substitute)\s+.+?\s+(?:with|for|to|by)\s+.+",
    r"(?:^|\b(?:please|can\s+you|could\s+you|would\s+you)\s+)(?:change|update|modify|edit)\s+.+?\s+(?:to|into|with)\s+.+",
    r"\binstead\s+of\s+.+?\b(?:put|use|set|write|insert|replace(?:\s+with)?)\b.+",
    r"(?:^|\b(?:please|can\s+you|could\s+you|would\s+you)\s+)(?:put|use|set|insert)\s+.+?\s+instead\s+of\s+.+",
]

_DOCUMENT_EDIT_REGEX = re.compile(
    "|".join(_DOCUMENT_EDIT_PATTERNS),
    re.IGNORECASE,
)


# ---------------------------------------------------------------------
# 1. Deterministic scope patterns
# ---------------------------------------------------------------------

# These indicate that the user wants information from a specific
# location in the document. They take precedence over general wording.
_LOCATION_SCOPE_PATTERNS = [
    r"\bchapter\s+\d+\b",
    r"\bsection\s+[\w\d.]+\b",
    r"\bpage\s+\d+\b",
    r"\bpages\s+\d+\s*(?:-|–|to)\s*\d+\b",
    r"\btable\s+\d+\b",
    r"\bfigure\s+\d+\b",
    r"\bchart\s+\d+\b",
    r"\bparagraph\s+\d+\b",
    r"\bappendix\s+[a-z0-9]+\b",
    r"\bin\s+the\s+(?:table|figure|chart|paragraph)\b",
    r"\baccording\s+to\s+the\s+(?:table|figure|chart)\b",
]

_LOCATION_SCOPE_REGEX = re.compile(
    "|".join(_LOCATION_SCOPE_PATTERNS),
    re.IGNORECASE,
)


# These indicate that the user wants a particular topic, rather than
# a summary of the entire document.
_TOPIC_SCOPE_PATTERNS = [
    # Explicit topic-specific summary/overview/explanation requests
    # (negative lookahead excludes full-document/file/policy/pdf targets)
    r"\b(?:provide|give\s+me)\s+(?:a|an|the)?\s*(?:detailed\s+)?(?:summary|overview)\s+(?:of|for|on|about)\s+(?!(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|policy|pdf|docx|doc)\b)(?:the\s+)?[a-z0-9]",
    r"\bsummary\s+(?:of|for|on|about)\s+(?!(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|policy|pdf|docx|doc)\b)(?:the\s+)?[a-z0-9]",
    r"\boverview\s+(?:of|for|on|about)\s+(?!(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|policy|pdf|docx|doc)\b)(?:the\s+)?[a-z0-9]",
    r"\bsummariz(?:e|ing)\s+(?!(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|policy|pdf|docx|doc)\b)(?:the\s+)?[a-z0-9]",
    r"\bexplain\s+(?!(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|policy|pdf|docx|doc)\b|everything\s+in\b)(?:the\s+)?[a-z0-9]",

    # Common topic-focused phrases
    r"\bfinancial\s+limits?\b",
    r"\breimbursement\s+limits?\b",
    r"\bmajor\s+responsibilities\b",
    r"\bresponsibilities\s+mentioned\b",
    r"\beverything\s+about\s+\w+",
    r"\bdetails?\s+about\s+\w+",
    r"\binformation\s+about\s+\w+",
    r"\brules?\s+about\s+\w+",
    r"\brequirements?\s+for\s+\w+",
    r"\babout\s+accommodation\b",
    r"\bbefore\s+travelling\b",
    r"\bbefore\s+traveling\b",
]

_TOPIC_SCOPE_REGEX = re.compile(
    "|".join(_TOPIC_SCOPE_PATTERNS),
    re.IGNORECASE,
)


# ---------------------------------------------------------------------
# 2. Whole-document summary patterns
# ---------------------------------------------------------------------

# Explicit requests to summarize the whole document.
_EXPLICIT_GLOBAL_SUMMARY_PATTERNS = [
    r"\bsummariz(?:e|ing)\s+(?:this|the)\s+"
    r"(?:entire\s+|whole\s+|full\s+)?"
    r"(?:document|file|policy|pdf|docx|doc)\b",

    r"\b(?:full|complete|entire|whole)\s+"
    r"(?:document|file|policy)\s+summary\b",

    r"\bsummary\s+of\s+(?:this|the)\s+"
    r"(?:entire\s+|whole\s+|full\s+)?"
    r"(?:document|file|policy|pdf|docx|doc)\b",

    r"\boverview\s+of\s+(?:this|the)\s+"
    r"(?:entire\s+|whole\s+|full\s+)?"
    r"(?:document|file|policy)\b",

    r"\bexplain\s+the\s+entire\s+(?:document|file|policy)\b",
    r"\bexplain\s+the\s+whole\s+(?:document|file|policy)\b",
    r"\bexplain\s+everything\s+in\s+(?:this|the)\s+(?:document|file|policy)\b",
]

# Natural-language requests that imply an overall understanding.
# These are intentionally more specific than simply matching words
# such as "important", "main", or "points".
_NATURAL_GLOBAL_SUMMARY_PATTERNS = [
    r"\bwhat\s+is\s+(?:this|the)\s+(?:document|file|policy)\s+about\b",

    r"\bwhat\s+information\s+does\s+"
    r"(?:this|the)\s+(?:document|file)\s+contain\b",

    r"\bwhat\s+are\s+the\s+main\s+things\s+"
    r"i\s+should\s+know\s+from\s+(?:this|the)\s+(?:file|document)\b",

    r"\bmain\s+points\s+covered\s+here\b",
    r"\bimportant\s+points\s+covered\s+here\b",
    r"\bmain\s+rules\s+covered\s+here\b",

    r"\bgive\s+me\s+a\s+general\s+understanding\b",
    r"\bhelp\s+me\s+understand\s+everything\b",
    r"\bhelp\s+me\s+understand\s+the\s+contents\b",

    r"\bwalk\s+me\s+through\s+the\s+important\s+points\s+covered\s+here\b",

    r"\bi\s+don'?t\s+have\s+time\s+to\s+read\s+"
    r"(?:this|the)\s+(?:entire\s+)?(?:file|document)\b",

    r"\bwhat\s+does\s+(?:this|the)\s+(?:document|file|policy)\s+"
    r"explain\s+overall\b",

    r"\bthe\s+bigger\s+picture\b",
    r"\bquick\s+idea\s+of\s+everything\s+covered\b",

    r"\bwhat\s+should\s+i\s+take\s+away\s+"
    r"after\s+reading\s+(?:this|the)\s+(?:document|file)\b",

    r"\bexplain\s+(?:this|the)\s+(?:document|file|policy)\s+"
    r"to\s+me\s+in\s+simple\s+language\b",

    r"\bwhat\s+are\s+the\s+main\s+things\s+covered\s+in\s+"
    r"(?:this|the)\s+(?:document|file|policy)\b",

    r"\bwhat\s+are\s+the\s+main\s+rules\s+of\s+"
    r"(?:this|the)\s+(?:document|file|policy)\b",

    r"\bwhat\s+should\s+i\s+know\s+about\s+"
    r"(?:this|the)\s+(?:document|file|policy)\b",
]

_DEICTIC_GLOBAL_SUMMARY_PATTERNS = [
    r"\b(?:give\s+me\s+|provide\s+)?(?:a\s+|an\s+|the\s+)?(?:full\s+|complete\s+|brief\s+|quick\s+|detailed\s+)?(?:summary|overview)\s+(?:of|for|on|about)\s+(?:this|it)\s*(?:[.!?]+|$)",
    r"\b(?:summariz(?:e|ing)|explain)\s+(?:this|it)\s*(?:[.!?]+|$)",
]

_DEICTIC_GLOBAL_REGEX = re.compile(
    "|".join(_DEICTIC_GLOBAL_SUMMARY_PATTERNS),
    re.IGNORECASE,
)

_EXPLICIT_GLOBAL_REGEX = re.compile(
    "|".join(_EXPLICIT_GLOBAL_SUMMARY_PATTERNS),
    re.IGNORECASE,
)

_NATURAL_GLOBAL_REGEX = re.compile(
    "|".join(_NATURAL_GLOBAL_SUMMARY_PATTERNS),
    re.IGNORECASE,
)


# ---------------------------------------------------------------------
# 3. Result model
# ---------------------------------------------------------------------

@dataclass
class IntentRoutingResult:
    intent: IntentType
    decision_source: str
    confidence: float
    initial_chunks: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------
# 4. Deterministic classification
# ---------------------------------------------------------------------

def _classify_intent_deterministically(
    question: str,
) -> tuple[IntentType | None, str, float]:
    """
    Returns:
        (intent, decision_source, confidence)

    intent=None means deterministic rules could not confidently
    classify the request.
    """

    clean_q = (question or "").strip()

    if not clean_q:
        return "rag", "empty_query", 1.0

    # Explicit edit commands (must precede location scope so "on page 1" stays document_edit).
    if (
        not _INFORMATIONAL_QUESTION_PREFIX_REGEX.match(clean_q)
        and _DOCUMENT_EDIT_REGEX.search(clean_q)
    ):
        return "document_edit", "explicit_document_edit", 0.96

    # Specific page, chapter, section, table, etc. takes precedence for Q&A.
    if _LOCATION_SCOPE_REGEX.search(clean_q):
        return "rag", "location_scope", 0.98

    # Bare deictic whole-document requests ("overview of this", "summarize this")
    # must precede topic_scope so "this"/"it" is not treated as a topic noun.
    if _DEICTIC_GLOBAL_REGEX.search(clean_q):
        return "document_summary", "explicit_global_summary", 0.95

    # A focused topic should remain RAG, even if the question uses
    # broad wording such as "everything" or "important".
    if _TOPIC_SCOPE_REGEX.search(clean_q):
        return "rag", "topic_scope", 0.95

    # Explicit full-document requests.
    if _EXPLICIT_GLOBAL_REGEX.search(clean_q):
        return "document_summary", "explicit_global_summary", 0.98

    # Natural-language whole-document requests.
    if _NATURAL_GLOBAL_REGEX.search(clean_q):
        return "document_summary", "natural_global_summary", 0.95

    # Bare "Summary" / "Overview" / "Provide overview" / "Give me a summary"
    if re.match(
        r"^(?:summary|overview|(?:give\s+me|provide)\s+(?:a|an|the)?\s*(?:detailed\s+)?(?:summary|overview))\.?$",
        clean_q,
        re.IGNORECASE,
    ):
        return "document_summary", "explicit_global_summary", 0.95

    return None, "uncertain", 0.0


def route_user_intent(
    question: str,
    document_id: str | None = None,
) -> IntentType:
    """
    Lightweight deterministic classifier.

    Kept for backward compatibility with existing orchestrator code.
    No database or LLM calls are performed.
    """

    if not document_id or not str(document_id).strip():
        intent, _, _ = _classify_intent_deterministically(question)
        return intent if intent == "document_edit" else "rag"

    intent, _, _ = _classify_intent_deterministically(question)

    # Unknown requests should default to RAG.
    return intent or "rag"


# ---------------------------------------------------------------------
# 5. Gemini fallback
# ---------------------------------------------------------------------

def _classify_intent_with_gemini(
    question: str,
) -> tuple[IntentType, float]:
    """
    Classifies uncertain requests.

    Gemini must only select document_summary when the user clearly
    requests an overall understanding of the entire document.

    Topic-specific requests must remain RAG.
    """

    api_key = os.getenv("GEMINI_API_KEY")
    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    if not api_key:
        return "rag", 0.5

    prompt = f"""
You are an intent classifier for a document question-answering system.

Classify the user's request into exactly one intent:

1. document_summary
   The user wants an overall understanding, overview, or summary
   of the ENTIRE document.

2. document_edit
   The user is instructing the system to modify, replace, change,
   put/use values instead of placeholders, or update text inside a document.

3. rag
   The user wants information about a particular topic, rule, fact,
   amount, person, department, process, requirement, or document location
   (including questions ABOUT editing or what an edit section contains).

IMPORTANT CLASSIFICATION RULES:

- A request about one topic is RAG, even if it uses words like
  "everything", "important", "main", or "major".
- "What are the most important financial limits?" is RAG.
- "Explain everything about accommodation." is RAG.
- "What are the major responsibilities?" is RAG.
- "Give me the important points about page 4." is RAG.
- "What should employees remember before travelling?" is RAG.
- "Explain the entire policy, including its tables." is document_summary.
- Mentioning tables does NOT automatically mean the user wants
  a table-specific answer.
- "What information does this file contain?" is document_summary.
- "What is this document about?" is document_summary.
- When uncertain, prefer RAG. Do not assume a summary is requested.

Question:
{question}

Return ONLY valid JSON:
{{
    "intent": "rag",
    "confidence": 0.0
}}
"""

    client = None

    try:
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=10000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.0,
                max_output_tokens=80,
            ),
        )

        raw = (response.text or "").strip()

        raw = re.sub(
            r"^```(?:json)?\s*|\s*```$",
            "",
            raw,
            flags=re.IGNORECASE,
        ).strip()

        parsed = json.loads(raw)

        intent_value = parsed.get("intent")
        confidence = float(parsed.get("confidence", 0.0))

        if intent_value not in ("rag", "document_summary", "document_edit"):
            return "rag", 0.5

        confidence = max(0.0, min(1.0, confidence))

        # Require high confidence before selecting summary or document_edit.
        if intent_value in ("document_summary", "document_edit") and confidence < 0.80:
            return "rag", confidence

        return intent_value, confidence

    except Exception as exc:
        logger.warning(
            "Gemini intent classification failed; defaulting to RAG: %s",
            exc,
        )
        return "rag", 0.5

    finally:
        if client is not None:
            client.close()


# ---------------------------------------------------------------------
# 6. Stage 1: Intent + initial retrieval
# ---------------------------------------------------------------------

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
    Stage 1:

    1. Check deterministic intent rules.
    2. Use Gemini only if deterministic classification is uncertain.
    3. Return immediately for whole-document summary requests.
    4. Retrieve initial chunks for RAG requests.

    Retrieval relevance is NOT used to determine user intent.
    Stage 2 handles context sufficiency and retrieval escalation.
    """

    clean_q = (question or "").strip()

    if not clean_q:
        return IntentRoutingResult(
            intent="rag",
            decision_source="empty_query",
            confidence=1.0,
            initial_chunks=[],
        )

    # Step 1: Deterministic classification
    intent, decision_source, confidence = (
        _classify_intent_deterministically(clean_q)
    )

    # Step 2: Gemini fallback only when necessary
    if intent is None:
        intent, confidence = _classify_intent_with_gemini(clean_q)
        decision_source = "gemini_fallback"

    logger.info(
        "Intent classified: intent=%s source=%s confidence=%.3f",
        intent,
        decision_source,
        confidence,
    )

    # Document edit commands can run document resolution even without active document_id.
    if intent == "document_edit":
        return IntentRoutingResult(
            intent="document_edit",
            decision_source=decision_source,
            confidence=confidence,
            initial_chunks=[],
        )

    if not document_id or not str(document_id).strip():
        return IntentRoutingResult(
            intent="rag",
            decision_source="no_document",
            confidence=1.0,
            initial_chunks=[],
        )

    # Step 3: Whole-document summary does not need initial RAG retrieval.
    if intent == "document_summary":
        return IntentRoutingResult(
            intent="document_summary",
            decision_source=decision_source,
            confidence=confidence,
            initial_chunks=[],
        )

    # Step 4: Retrieve initial chunks for RAG.
    chunks = search_similar_chunks(
        query=clean_q,
        top_k=top_k,
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
        search_mode=search_mode,
        rerank=rerank,
    )

    return IntentRoutingResult(
        intent="rag",
        decision_source=decision_source,
        confidence=confidence,
        initial_chunks=chunks or [],
    )
