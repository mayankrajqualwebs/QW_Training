"""
Step-level test for Phase 1: Intent Router.
Run with:
    .\\venv\\Scripts\\python.exe test_summary_intent_router.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.summarization.intent_router import route_user_intent


def main():
    print("=" * 60)
    print("TEST: Phase 1 - Intent Router")
    print("=" * 60)

    cases = [
        ("Summarize this document", "doc-1", "document_summary"),
        ("Give me a summary of the entire file", "doc-1", "document_summary"),
        ("Provide a full summary of this PDF", "doc-1", "document_summary"),
        ("Give me the TL;DR of this document", "doc-1", "document_summary"),
        ("What is the summary of findings in Chapter 4?", "doc-1", "rag"),
        ("Give me an overview of the pricing table", "doc-1", "rag"),
        ("Summarize the OCR section", "doc-1", "rag"),
        ("What is OCR?", "doc-1", "rag"),
        ("Summarize this document", None, "rag"),
    ]

    for question, doc_id, expected in cases:
        got = route_user_intent(question, doc_id)
        print(f"  [{got:16s}] <- {question!r} (doc_id={doc_id})")
        assert got == expected, f"Expected {expected}, got {got}"

    print("PASS: All Intent Router cases passed!")


if __name__ == "__main__":
    main()
