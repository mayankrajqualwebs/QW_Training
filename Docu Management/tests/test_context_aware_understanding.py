"""
Phase 4.1 Tests — Context Forwarding & Structured Understanding
===============================================================
Covers contextState sanitization, deterministic repeat-edit & version checks,
Gemini structured follow-up resolution, stale/deleted document handling, and
project authorization enforcement.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.ai.understanding import (
    ReferenceResolutionItem,
    TargetVersionReference,
    _GeminiUnderstandingOutput,
    _sanitize_context_state,
    understand_request,
)
from app.services.conversation_service import ConversationService
from app.services.exceptions import ForbiddenError, NotFoundError


def test_followup_with_active_doc_and_last_referenced_doc(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    captured_prompts = []

    def fake_generate(**kwargs):
        captured_prompts.append(kwargs["contents"])
        return SimpleNamespace(
            model="gemini-2.5-flash",
            parsed=_GeminiUnderstandingOutput(
                intent="rag",
                follow_up_type="document_reference",
                target_document_reference="policy.pdf",
                resolved_query="What does policy.pdf say about retention?",
                reference_resolutions=[
                    ReferenceResolutionItem(reference="that document", resolved_to="policy.pdf")
                ],
                execution_mode="read_only",
            ),
        )

    monkeypatch.setattr("app.services.ai.understanding.gemini_service.generate_structured", fake_generate)

    # 1. With active document
    r1 = understand_request(
        question="What does it say about retention?",
        document_id="doc-1",
        active_document_name="contract.pdf",
        history=[{"role": "user", "content": "Open contract.pdf"}],
    )
    assert r1.decision_source == "context_resolution"
    assert r1.target_document_reference == "policy.pdf"
    assert r1.reference_resolution == {"that document": "policy.pdf"}

    # 2. Using last_referenced_document in context_state when no history is passed
    r2 = understand_request(
        question="What does that document say about retention?",
        document_id=None,
        context_state={"last_referenced_document": "policy.pdf", "last_intent": "rag"},
    )
    assert r2.follow_up_type == "document_reference"
    assert "last_referenced_document: policy.pdf" in captured_prompts[-1]


def test_previous_section_and_entity_reference_resolution(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    captured_prompts = []

    def fake_generate(**kwargs):
        captured_prompts.append(kwargs["contents"])
        return SimpleNamespace(
            model="gemini-2.5-flash",
            parsed=_GeminiUnderstandingOutput(
                intent="document_edit",
                follow_up_type="document_edit_follow_up",
                entities=["Alice Smith", "Bob"],
                section_references=["Results and Discussion"],
                replacements=[{"old_text": "Alice Smith", "new_text": "Bob"}],
                reference_resolutions=[
                    ReferenceResolutionItem(reference="his name", resolved_to="Alice Smith")
                ],
                execution_mode="propose_edit",
            ),
        )

    monkeypatch.setattr("app.services.ai.understanding.gemini_service.generate_structured", fake_generate)

    res = understand_request(
        question="Change his name to Bob in the previous section",
        document_id="doc-1",
        active_document_name="paper.pdf",
        context_state={
            "last_entities": ["Alice Smith"],
            "section_references": ["Results and Discussion"],
        },
    )
    assert res.intent == "document_edit"
    assert res.execution_mode == "propose_edit"
    assert res.follow_up_type == "document_edit_follow_up"
    assert res.entities == ["Alice Smith", "Bob"]
    assert res.section_references == ["Results and Discussion"]
    assert res.reference_resolution == {"his name": "Alice Smith"}
    assert "last_entities: ['Alice Smith']" in captured_prompts[0]
    assert "section_references: ['Results and Discussion']" in captured_prompts[0]


def test_repeat_edit_status_safety_executed_pending_cancelled_expired_failed_none(monkeypatch):
    gemini_spy = MagicMock()
    monkeypatch.setattr("app.services.ai.understanding.gemini_service.generate_structured", gemini_spy)

    # 1. EXECUTED -> may reuse last_executed_replacements to create a NEW proposal (never auto-executes)
    r_exec = understand_request(
        question="Repeat that edit",
        document_id="doc-2",
        active_document_name="doc2.pdf",
        context_state={
            "last_edit_status": "EXECUTED",
            "last_proposed_replacements": {"Draft": "Final"},
            "last_executed_replacements": {"Alpha": "Beta"},
        },
    )
    assert r_exec.intent == "document_edit"
    assert r_exec.execution_mode == "propose_edit"
    assert r_exec.follow_up_type == "repeat_edit"
    assert r_exec.decision_source == "context_resolution"
    assert r_exec.replacements[0].old_text == "Alpha"
    assert r_exec.replacements[0].new_text == "Beta"

    # 2. PENDING / PROPOSED -> do NOT silently create another proposal; clarify existing pending edit
    r_pend = understand_request(
        question="Apply the same change",
        document_id="doc-1",
        active_document_name="doc1.pdf",
        pending_plan_summary={"document_name": "doc1.pdf", "replacements": {"Old Co": "New Co"}},
        context_state={
            "last_edit_status": "PROPOSED",
            "last_proposed_replacements": {"Old Co": "New Co"},
        },
    )
    assert r_pend.intent == "clarification"
    assert r_pend.execution_mode == "clarify"
    assert r_pend.ambiguity_reason == "pending_edit_exists"
    assert r_pend.replacements == []

    # 3. CANCELLED / EXPIRED / FAILED -> do NOT automatically reuse old replacements
    for bad_status in ("CANCELLED", "EXPIRED", "FAILED"):
        r_bad = understand_request(
            question="Apply the same change",
            document_id="doc-1",
            active_document_name="doc1.pdf",
            context_state={
                "last_edit_status": bad_status,
                "last_proposed_replacements": {"Old Co": "New Co"},
                "last_executed_replacements": {"Prior": "Value"},
            },
        )
        assert r_bad.intent == "clarification"
        assert r_bad.execution_mode == "clarify"
        assert r_bad.ambiguity_reason == "prior_edit_not_executed"
        assert bad_status.lower() in (r_bad.clarification_question or "").lower()
        assert r_bad.replacements == []

    # 4. No previous edit -> ask which change the user means
    r_none = understand_request(
        question="Do the same thing to another document",
        document_id="doc-3",
        active_document_name="doc3.pdf",
        context_state={},
    )
    assert r_none.intent == "clarification"
    assert r_none.execution_mode == "clarify"
    assert r_none.ambiguity_reason == "no_prior_edit"
    assert r_none.replacements == []

    gemini_spy.assert_not_called()


def test_previous_version_unavailable_returns_clarification(monkeypatch):
    gemini_spy = MagicMock()
    monkeypatch.setattr("app.services.ai.understanding.gemini_service.generate_structured", gemini_spy)

    res = understand_request(
        question="What about the previous version?",
        document_id="doc-1",
        active_document_name="report.pdf",
        current_version=1,
    )
    assert res.intent == "clarification"
    assert res.execution_mode == "clarify"
    assert res.follow_up_type == "version_query"
    assert res.ambiguity_reason == "unavailable_version"
    assert res.target_version_reference == TargetVersionReference(kind="previous", version_number=None)
    gemini_spy.assert_not_called()


def test_malformed_and_oversized_context_state_is_safely_bounded():
    assert _sanitize_context_state(None) == {}
    assert _sanitize_context_state("not-a-dict") == {}  # type: ignore[arg-type]

    oversized = {
        "active_document_id": "secret-db-id",
        "pending_edit_plan_id": "secret-plan-id",
        "last_referenced_document": "A" * 500,
        "last_entities": [f"Entity-{i}-" + ("x" * 150) for i in range(25)],
        "section_references": [f"Sec-{i}" for i in range(15)],
        "last_proposed_replacements": {f"k{i}": f"v{i}" for i in range(20)},
        "last_version_number": -5,
    }
    clean = _sanitize_context_state(oversized)
    assert "active_document_id" not in clean
    assert "pending_edit_plan_id" not in clean
    assert len(clean["last_referenced_document"]) == 200
    assert len(clean["last_entities"]) == 10
    assert all(len(e) == 80 for e in clean["last_entities"])
    assert len(clean["section_references"]) == 5
    assert len(clean["last_proposed_replacements"]) == 10
    assert "last_version_number" not in clean


@pytest.mark.asyncio
async def test_stale_deleted_document_and_authorization_cannot_be_bypassed():
    now = datetime.now(timezone.utc)
    convo = SimpleNamespace(
        id="conv-1",
        userId="user-1",
        organizationId="org-1",
        projectId="proj-1",
        activeDocumentId="deleted-doc-id",
        activeDocument=None,
        title="Test",
        rollingSummary=None,
        contextState={"active_document_id": "deleted-doc-id", "last_referenced_document": "old.pdf"},
        createdAt=now,
        updatedAt=now,
    )

    repo = MagicMock()
    repo.get_conversation_by_id = AsyncMock(return_value=convo)
    repo.list_recent_messages = AsyncMock(return_value=[])

    # 1. Deleted document -> active_file_model safely resolves to None
    file_service = MagicMock()
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))
    )
    file_service._get_file_and_check_access = AsyncMock(side_effect=NotFoundError("File not found"))

    svc = ConversationService(conversation_repo=repo, file_service=file_service)
    ctx = await svc.load_understanding_context(
        conversation_id="conv-1", project_id="proj-1", user_id="user-1"
    )
    assert ctx["active_file_model"] is None
    assert ctx["active_document_id"] is None

    # 2. Unauthorized project -> raises ForbiddenError regardless of contextState
    file_service._get_project_and_check_access = AsyncMock(
        side_effect=ForbiddenError("Access denied")
    )
    with pytest.raises(ForbiddenError):
        await svc.load_understanding_context(
            conversation_id="conv-1", project_id="proj-1", user_id="user-1"
        )
