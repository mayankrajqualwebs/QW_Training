"""
Regression Tests for Two-Stage AI Intent Routing, Sufficiency Evaluation,
Controlled Escalation, and Summary Fallback Guards.

Run with:
    .\\venv\\Scripts\\python.exe test_routing_and_escalation_regression.py
"""

import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.schemas.summarization import FinalDocumentSummary
from app.services import ai_orchestrator
from app.services.documents.sufficiency_evaluator import evaluate_context_sufficiency
from app.services.summarization import intent_router
from app.services.summarization.intent_router import (
    IntentRoutingResult,
    _classify_intent_deterministically,
)


def test_intent_classification_section_4():
    cases = [
        ("provide summary of purpose and scope", "rag", "topic_scope"),
        ("Provide a summary of the purpose and scope", "rag", "topic_scope"),
        ("Summarize the accommodation section", "rag", "topic_scope"),
        ("Explain the reimbursement limits", "rag", "topic_scope"),
        ("What information does this file contain?", "document_summary", "natural_global_summary"),
        ("Summarize this entire document", "document_summary", "explicit_global_summary"),
        ("Give me a complete summary of the document", "document_summary", "explicit_global_summary"),
    ]
    for q, exp_intent, exp_source in cases:
        intent, source, conf = _classify_intent_deterministically(q)
        assert intent == exp_intent, f"{q!r}: expected intent={exp_intent}, got {intent}"
        assert source == exp_source, f"{q!r}: expected source={exp_source}, got {source}"
        assert conf >= 0.9
    print("PASS: Section 4 deterministic intent routing cases (7/7).")


def test_module_consistency():
    # Ensure ai_orchestrator imports the exact same intent_router module
    assert ai_orchestrator.route_intent_with_retrieval.__module__ == intent_router.__name__
    print(f"PASS: Runtime module consistency verified ({intent_router.__file__}).")


def test_sufficiency_and_escalation():
    # 1. Relevant initial chunks -> answer
    res1 = evaluate_context_sufficiency(
        "What is the hotel limit?",
        [{"chunk_index": 0, "text": "Hotel limit is $250/night.", "rerank_score": 0.91}],
        can_expand=True,
    )
    assert res1.recommended_action == "answer"

    # 2. Weak initial retrieval -> broader_retrieval
    res2 = evaluate_context_sufficiency(
        "provide summary of purpose and scope",
        [{"chunk_index": 0, "text": "1. Purpose and scope: defines travel rules.", "rerank_score": 0.007, "similarity": 0.20}],
        can_expand=True,
    )
    assert res2.recommended_action == "broader_retrieval"

    # 3. After broader retrieval, high topic-term coverage -> answer
    res3 = evaluate_context_sufficiency(
        "provide summary of purpose and scope",
        [{"chunk_index": 0, "text": "1. Purpose and scope: defines travel rules.", "rerank_score": 0.007, "similarity": 0.20}],
        can_expand=False,
    )
    assert res3.recommended_action == "answer"

    # 4. Absent evidence after broader retrieval -> insufficient_evidence
    res4 = evaluate_context_sufficiency(
        "What is the CEO's personal phone number?",
        [{"chunk_index": 5, "text": "Meals provided by a conference are not reimbursable.", "rerank_score": 0.0001, "similarity": 0.05}],
        can_expand=False,
    )
    assert res4.recommended_action == "insufficient_evidence"
    print("PASS: Sufficiency evaluation and escalation rules (4/4).")


def test_summary_fallback_does_not_mislabel_or_return_generic_summary():
    # Simulate an escalated RAG query where the cached summary lacks the topic
    routing = IntentRoutingResult(
        intent="rag",
        decision_source="topic_scope",
        confidence=0.95,
        initial_chunks=[{"chunk_index": 0, "text": "Partial text", "rerank_score": 0.2, "similarity": 0.2}],
    )
    cached_summary = FinalDocumentSummary(
        document_id="doc-1",
        summary="This policy covers flights and meals.",
        summary_type="full_document",
        cached=True,
        model="gemini-2.5-flash",
        source_chunks=12,
    )

    with (
        patch("app.services.ai_orchestrator.route_intent_with_retrieval", return_value=routing),
        patch("app.services.ai_orchestrator.search_similar_chunks", return_value=[]),
        patch("app.services.ai_orchestrator.summarize_document", return_value=cached_summary),
        patch(
            "app.services.ai_orchestrator._answer_question_from_summary",
            return_value=("The provided summary does not contain information regarding purpose and scope.", "gemini-2.5-flash", False),
        ),
        patch(
            "app.services.ai_orchestrator.evaluate_context_sufficiency",
            side_effect=[
                # First pass -> broader_retrieval
                evaluate_context_sufficiency("q", [], can_expand=True),
                # Second pass -> document_summary escalation
                type("Eval", (), {"recommended_action": "document_summary", "context_sufficient": False, "reason": "escalated", "metrics": {}})(),
            ],
        ),
    ):
        out = ai_orchestrator.orchestrate_ai_request(
            question="provide summary of purpose and scope",
            project_id="proj-1",
            organization_id="org-1",
            document_id="doc-1",
        )
        resp = out["response"]
        assert resp is not None
        assert resp.intent == "rag", f"Expected intent='rag', got {resp.intent}"
        assert resp.cached is False, "Topic-specific insufficient response must not show Cached"
        assert resp.metadata.get("insufficient_evidence") is True
    print("PASS: Topic-specific summary fallback never returns mislabeled Full Summary / Cached.")


if __name__ == "__main__":
    test_intent_classification_section_4()
    test_module_consistency()
    test_sufficiency_and_escalation()
    test_summary_fallback_does_not_mislabel_or_return_generic_summary()
    print("\nALL REGRESSION TESTS PASSED!")
