"""
Intent Router
=============
Lightweight, deterministic phrase-matching router that classifies a user's
request into either "rag" or "document_summary" without calling an LLM or
querying the database.
"""

import re
from typing import Literal

IntentType = Literal["rag", "document_summary"]

# Specific scope indicators that must keep the request on the RAG pipeline
# (e.g., "Summarize Chapter 4", "Give me an overview of the pricing table").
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
    r"\b(?:full|complete|entire|whole|overall)\s+summary\b",
    r"\bsummary\s+of\s+(?:this|the)\s+(?:entire\s+|whole\s+|full\s+)?(?:document|file|pdf|docx|doc)\b",
    r"\btl;?dr\b",
    r"\bgive\s+me\s+(?:a|the)\s+summary\b",
    r"\bprovide\s+(?:a|the)\s+summary\b",
]

_SCOPED_REGEX = re.compile("|".join(_SCOPED_EXCLUSION_PATTERNS), re.IGNORECASE)
_GLOBAL_SUMMARY_REGEX = re.compile("|".join(_GLOBAL_SUMMARY_PATTERNS), re.IGNORECASE)


def route_user_intent(
    question: str,
    document_id: str | None = None,
) -> IntentType:
    """
    Classify the user's request into "rag" or "document_summary".

    Args:
        question: The user's natural-language query.
        document_id: Active document ID, if any. Without an active document_id,
                     full-document summarization cannot run and routes to "rag".

    Returns:
        "document_summary" or "rag".
    """
    if not document_id or not str(document_id).strip():
        return "rag"

    if not question or not question.strip():
        return "rag"

    clean_q = question.strip()

    # If the user references a specific chapter, section, page, or table,
    # keep it on the RAG pipeline.
    if _SCOPED_REGEX.search(clean_q):
        return "rag"

    if _GLOBAL_SUMMARY_REGEX.search(clean_q):
        return "document_summary"

    return "rag"
