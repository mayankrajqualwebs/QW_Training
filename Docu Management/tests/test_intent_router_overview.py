"""Regression tests for deictic document-overview intent classification."""

from __future__ import annotations

import pytest

from app.services.summarization.intent_router import (
    _classify_intent_deterministically,
    route_intent_with_retrieval,
    route_user_intent,
)


@pytest.mark.parametrize(
    "prompt",
    [
        "Great, now can you give me an overview of this?",
        "overview of this",
        "summarize this",
        "summary of this",
        "explain this",
        "Can you give me a quick overview of it?",
    ],
)
def test_deictic_overview_prompts_route_to_document_summary(prompt: str):
    intent, source, confidence = _classify_intent_deterministically(prompt)
    assert intent == "document_summary"
    assert source == "explicit_global_summary"
    assert confidence >= 0.90
    assert route_user_intent(prompt, document_id="doc-123") == "document_summary"


@pytest.mark.parametrize(
    "prompt",
    [
        "What does this algorithm do?",
        "Explain this concept.",
        "Give me an overview of machine learning.",
        "What is in this section?",
        "Summarize the Results and Discussion section.",
    ],
)
def test_topic_and_question_prompts_with_this_stay_rag(prompt: str):
    assert route_user_intent(prompt, document_id="doc-123") == "rag"


def test_overview_without_active_document_preserves_no_document_clarification():
    res = route_intent_with_retrieval(
        "Great, now can you give me an overview of this?",
        document_id=None,
    )
    assert res.intent == "rag"
    assert res.decision_source == "no_document"
