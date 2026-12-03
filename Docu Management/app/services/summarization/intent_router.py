
"""
Intent Router
=============

Lightweight, deterministic intent router for document Q&A.

Routes:
    - document_summary: Requests for an overview or summary of the
      entire active document.
    - rag: Questions requiring retrieval of relevant document chunks,
      including specific chapters, sections, pages, tables, and topics.

No LLM calls or database queries are performed here.
"""

import re
from typing import Literal


IntentType = Literal["rag", "document_summary"]


# ---------------------------------------------------------------------
# Specific-scope indicators
# ---------------------------------------------------------------------
# These normally indicate that the user wants information from a
# particular part of the document rather than a complete summary.

_SCOPED_PATTERNS = [
    # Chapters
    r"\bchapter\s+[\w\d.]+\b",

    # Sections
    r"\bsection\s+[\w\d.]+\b",

    # Specific pages
    r"\bpage\s+\d+\b",
    r"\bpages\s+\d+\s*(?:-|–|to)\s*\d+\b",

    # Tables, figures and charts
    r"\b(?:this|the|specific)\s+table\b",
    r"\b(?:this|the|specific)\s+figure\b",
    r"\b(?:this|the|specific)\s+chart\b",

    # Paragraphs and appendices
    r"\bparagraph\s+\d+\b",
    r"\bappendix\s+[\w\d.]+\b",

    # Specific topics and content
    r"\bpricing\s+table\b",
    r"\bfindings\s+in\s+(?:chapter|section|page)\b",
]

_SCOPED_REGEX = re.compile(
    "|".join(_SCOPED_PATTERNS),
    re.IGNORECASE,
)


# ---------------------------------------------------------------------
# Global document-summary indicators
# ---------------------------------------------------------------------
# These indicate that the user wants a summary or overview of the
# entire active document.

_GLOBAL_SUMMARY_PATTERNS = [
    # Summary-related words
    r"\bsummary\b",
    r"\bsummari[sz](?:e|ing|ation)?\b",

    # Overview-related words
    r"\boverview\b",
    r"\bsynopsis\b",
    r"\btldr\b",
    r"\btl;dr\b",

    # Explicit document-wide summary phrases
    (
        r"\b(?:full|complete|entire|whole|overall|document[- ]wide)"
        r"\s+(?:document\s+|file\s+)?"
        r"(?:summary|overview|synopsis)\b"
    ),

    (
        r"\b(?:summary|overview|synopsis)\s+of\s+"
        r"(?:this|the)\s+"
        r"(?:(?:entire|whole|full|complete)\s+)?"
        r"(?:document|file|pdf|docx|doc)\b"
    ),

    # Common natural-language requests
    (
        r"\b(?:give|provide|generate|create|write|prepare)"
        r"\s+(?:me\s+)?(?:a|an|the)?\s*"
        r"(?:brief\s+|short\s+|quick\s+|detailed\s+|"
        r"complete\s+|full\s+|overall\s+)?"
        r"(?:summary|overview|synopsis)\b"
    ),

    (
        r"\b(?:summari[sz]e|summari[sz]ing)\s+"
        r"(?:this|the)\s+"
        r"(?:(?:entire|whole|full|complete)\s+)?"
        r"(?:document|file|pdf|docx|doc)\b"
    ),

    # Explicit entire-document requests
    (
        r"\b(?:entire|whole|full|complete)\s+"
        r"(?:document|file|pdf|docx|doc)\b"
    ),
]

_GLOBAL_SUMMARY_REGEX = re.compile(
    "|".join(_GLOBAL_SUMMARY_PATTERNS),
    re.IGNORECASE,
)


# ---------------------------------------------------------------------
# Main router
# ---------------------------------------------------------------------

def route_user_intent(
    question: str,
    document_id: str | None = None,
) -> IntentType:
    """
    Classify a user's request into document_summary or rag.

    Args:
        question:
            User's natural-language question.

        document_id:
            Active document ID. Full-document summarization requires
            an active document.

    Returns:
        "document_summary" for document-wide summary requests.
        "rag" for normal questions and specific-scope requests.
    """

    # Without an active document, full-document summarization
    # cannot be performed.
    if not document_id or not str(document_id).strip():
        return "rag"

    if not question or not question.strip():
        return "rag"

    clean_question = question.strip()

    # Specific references take priority over generic summary wording.
    # Example: "Summarize Chapter 4" -> RAG.
    if _SCOPED_REGEX.search(clean_question):
        return "rag"

    # Global summary or overview request.
    # Examples:
    # "Summary"
    # "Overview"
    # "Provide an overview"
    # "Summarize this entire document"
    if _GLOBAL_SUMMARY_REGEX.search(clean_question):
        return "document_summary"

    # All other questions use retrieval-augmented generation.
    return "rag"
