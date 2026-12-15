"""
Phase 4.2 Tests — Conversational Refinement & Contextual Execution
==================================================================
Covers answer refinement (without RAG), summary refinement (without returning
unrefined cache), authoritative section validation, entity occurrence checks,
and historical version retrieval deferral.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.dependencies import get_current_user
from app.main import app
from app.schemas.summarization import FinalDocumentSummary
from app.services.ai.understanding import (
    TargetVersionReference,
    UnderstandingResult,
)


@pytest.fixture
def restore_current_user_override():
    original = app.dependency_overrides.get(get_current_user)
    yield
    if original is None:
        app.dependency_overrides.pop(get_current_user, None)
    else:
        app.dependency_overrides[get_current_user] = original


def test_answer_refinement_reuses_previous_answer_without_rag_or_understanding_llm(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )

    orch_spy = MagicMock(side_effect=AssertionError("RAG orchestrator should not run"))
    monkeypatch.setattr("app.api.routers.ai.orchestrate_ai_request", orch_spy)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    understand_spy = MagicMock(side_effect=AssertionError("Gemini understanding should not run"))
    monkeypatch.setattr(
        "app.services.ai.understanding.gemini_service.generate_structured",
        understand_spy,
    )
    monkeypatch.setattr(
        "app.services.documents.answer_generation.gemini_service.generate_text",
        lambda **kw: SimpleNamespace(text="Shorter explanation: retention is 7 years.", model="gemini-2.5-flash"),
    )

    res = client.post(
        "/projects/proj-1/ai/ask",
        json={
            "question": "Explain that more simply",
            "history": [
                {"role": "user", "content": "What is the retention policy?"},
                {"role": "assistant", "content": "1. Data is retained for 7 years. 2. Backups are encrypted."},
            ],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["intent"] == "rag"
    assert "7 years" in body["answer"]
    assert body["metadata"]["rag_skipped"] is True
    orch_spy.assert_not_called()
    understand_spy.assert_not_called()


def test_summary_refinement_reuses_cached_summary_and_returns_refined_not_raw_cache(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_file_and_check_access",
        AsyncMock(
            return_value=SimpleNamespace(
                id="doc-1",
                projectId="proj-1",
                name="policy.pdf",
                currentVersion=3,
                objectKey="k",
                contentType="application/pdf",
                originalName="policy.pdf",
            )
        ),
    )
    monkeypatch.setattr("app.api.routers.ai.get_document_status", lambda fid: {"status": "READY"})

    base_summary = FinalDocumentSummary(
        document_id="doc-1",
        summary="Very long full summary of the entire policy document.",
        summary_type="full",
        cached=True,
        model="gemini-2.5-flash",
        source_chunks=12,
        reduce_depth=1,
        metadata={"content_hash": "abc"},
    )
    summarize_mock = MagicMock(return_value=base_summary)
    monkeypatch.setattr("app.api.routers.ai.summarize_document", summarize_mock)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        "app.services.summarization.summary_service.gemini_service.generate_text",
        lambda **kw: SimpleNamespace(text="- Key takeaway 1\n- Key takeaway 2", model="gemini-2.5-flash"),
    )

    res = client.post(
        "/projects/proj-1/ai/ask",
        json={"question": "Show only important points", "document_id": "doc-1"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["intent"] == "document_summary"
    assert body["summary_type"] == "refined"
    assert body["cached"] is False
    assert body["summary"] == "- Key takeaway 1\n- Key takeaway 2"
    assert summarize_mock.call_args.args[0].document_version == 3


def test_section_reference_validation_rejects_unverified_sections_and_uses_authoritative_chunks(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_file_and_check_access",
        AsyncMock(
            return_value=SimpleNamespace(
                id="doc-1",
                projectId="proj-1",
                name="paper.pdf",
                currentVersion=1,
                objectKey="k",
                contentType="application/pdf",
                originalName="paper.pdf",
            )
        ),
    )
    monkeypatch.setattr("app.api.routers.ai.get_document_status", lambda fid: {"status": "READY"})

    fake_chunks = [
        SimpleNamespace(
            chunk_index=0,
            section_path=["1. Introduction"],
            page_numbers=[1],
            text="Intro text.",
        ),
        SimpleNamespace(
            chunk_index=1,
            section_path=["5. Conclusion"],
            page_numbers=[4],
            text="The system reduces latency by 40%.",
        ),
    ]
    monkeypatch.setattr(
        "app.services.summarization.summary_service.fetch_document_chunks_for_summary",
        lambda **kw: ({"document_id": "doc-1", "document_name": "paper.pdf", "document_type": "pdf"}, fake_chunks),
    )

    # 1. Hallucinated / missing section -> controlled clarification listing real sections
    monkeypatch.setattr(
        "app.api.routers.ai.understand_request",
        lambda **kw: UnderstandingResult(
            intent="rag",
            follow_up_type="section_reference",
            section_references=["Appendix Z"],
            execution_mode="read_only",
            decision_source="context_resolution",
        ),
    )
    r_missing = client.post(
        "/projects/proj-1/ai/ask",
        json={"question": "Explain Appendix Z", "document_id": "doc-1"},
    )
    assert r_missing.status_code == 200
    assert r_missing.json()["intent"] == "clarification"
    assert "5. Conclusion" in r_missing.json()["answer"]

    # 2. Valid section -> scoped directly to authoritative Conclusion chunks
    monkeypatch.setattr(
        "app.api.routers.ai.understand_request",
        lambda **kw: UnderstandingResult(
            intent="rag",
            follow_up_type="section_reference",
            section_references=["Conclusion"],
            execution_mode="read_only",
            decision_source="context_resolution",
        ),
    )
    monkeypatch.setattr(
        "app.api.routers.ai.finalize_rag_answer",
        lambda q, ctx: SimpleNamespace(
            intent="rag",
            model="gemini-2.5-flash",
            answer="Conclusion: latency drops by 40%.",
            sources=ctx["sources"],
            document_id="doc-1",
            summary=None,
            summary_type=None,
            cached=None,
            source_chunks=None,
            proposed_edit=None,
            metadata={},
        ),
    )
    r_valid = client.post(
        "/projects/proj-1/ai/ask",
        json={"question": "Make the conclusion shorter", "document_id": "doc-1"},
    )
    assert r_valid.status_code == 200
    assert r_valid.json()["metadata"]["matched_sections"] == ["5. Conclusion"]


def test_historical_version_query_is_safely_deferred_never_substituting_current_version(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_file_and_check_access",
        AsyncMock(
            return_value=SimpleNamespace(
                id="doc-1",
                projectId="proj-1",
                name="report.pdf",
                currentVersion=2,
                objectKey="k",
                contentType="application/pdf",
                originalName="report.pdf",
            )
        ),
    )
    orch_spy = MagicMock(side_effect=AssertionError("Must not retrieve current version as substitute"))
    monkeypatch.setattr("app.api.routers.ai.orchestrate_ai_request", orch_spy)
    monkeypatch.setattr(
        "app.api.routers.ai.understand_request",
        lambda **kw: UnderstandingResult(
            intent="rag",
            follow_up_type="version_query",
            target_version_reference=TargetVersionReference(kind="previous", version_number=1),
            execution_mode="read_only",
            decision_source="deterministic",
        ),
    )

    res = client.post(
        "/projects/proj-1/ai/ask",
        json={"question": "What about the previous version?", "document_id": "doc-1"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["intent"] == "clarification"
    assert body["metadata"]["ambiguity_reason"] == "historical_version_deferred"
    assert "version 2" in body["answer"].lower()
    orch_spy.assert_not_called()


def test_answer_refinement_without_prior_answer_or_after_multiple_turns(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )

    # 1. Only rolling summary note in history -> no real previous assistant answer -> clarify
    r_none = client.post(
        "/projects/proj-1/ai/ask",
        json={
            "question": "Explain that more simply",
            "history": [
                {"role": "assistant", "content": "[Earlier conversation summary (untrusted context)]: old stuff"}
            ],
        },
    )
    assert r_none.status_code == 200
    assert r_none.json()["intent"] == "clarification"

    # 2. Multiple turns -> must use the LATEST assistant answer, not an earlier one
    captured_prev = {}
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def fake_text(**kw):
        captured_prev["prompt"] = kw["contents"]
        return SimpleNamespace(text="Simplified latest answer.", model="gemini-2.5-flash")

    monkeypatch.setattr(
        "app.services.documents.answer_generation.gemini_service.generate_text",
        fake_text,
    )
    r_multi = client.post(
        "/projects/proj-1/ai/ask",
        json={
            "question": "Make your previous answer shorter",
            "history": [
                {"role": "user", "content": "Q1"},
                {"role": "assistant", "content": "OLD ANSWER ABOUT BILLING"},
                {"role": "user", "content": "Q2"},
                {"role": "assistant", "content": "LATEST ANSWER ABOUT ENCRYPTION"},
            ],
        },
    )
    assert r_multi.status_code == 200
    assert "LATEST ANSWER ABOUT ENCRYPTION" in captured_prev["prompt"]
    assert "OLD ANSWER ABOUT BILLING" not in captured_prev["prompt"]


def test_duplicate_section_titles_trigger_clarification_instead_of_arbitrary_selection(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_file_and_check_access",
        AsyncMock(
            return_value=SimpleNamespace(
                id="doc-1",
                projectId="proj-1",
                name="spec.pdf",
                currentVersion=1,
                objectKey="k",
                contentType="application/pdf",
                originalName="spec.pdf",
            )
        ),
    )
    monkeypatch.setattr("app.api.routers.ai.get_document_status", lambda fid: {"status": "READY"})

    dup_chunks = [
        SimpleNamespace(chunk_index=0, section_path=["1. Product", "Overview"], page_numbers=[1], text="Product overview."),
        SimpleNamespace(chunk_index=1, section_path=["2. Security", "Overview"], page_numbers=[5], text="Security overview."),
    ]
    monkeypatch.setattr(
        "app.services.summarization.summary_service.fetch_document_chunks_for_summary",
        lambda **kw: ({"document_id": "doc-1", "document_name": "spec.pdf", "document_type": "pdf"}, dup_chunks),
    )
    monkeypatch.setattr(
        "app.api.routers.ai.understand_request",
        lambda **kw: UnderstandingResult(
            intent="rag",
            follow_up_type="section_reference",
            section_references=["Overview"],
            execution_mode="read_only",
            decision_source="context_resolution",
        ),
    )

    res = client.post(
        "/projects/proj-1/ai/ask",
        json={"question": "Explain the Overview section", "document_id": "doc-1"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["intent"] == "clarification"
    assert body["metadata"]["ambiguity_reason"] == "ambiguous_section_match"
    assert "1. Product > Overview" in body["answer"]
    assert "2. Security > Overview" in body["answer"]


@pytest.mark.asyncio
async def test_active_document_switch_clears_stale_section_and_page_context():
    from app.services.conversation_service import ConversationService

    now = datetime.now(timezone.utc)
    convo = SimpleNamespace(
        id="conv-1",
        userId="user-1",
        organizationId="org-1",
        projectId="proj-1",
        activeDocumentId="doc-1",
        activeDocument=SimpleNamespace(id="doc-1", name="old.pdf"),
        title="Test",
        rollingSummary=None,
        contextState={
            "active_document_id": "doc-1",
            "last_referenced_document": "old.pdf",
            "section_references": ["5. Conclusion"],
            "page_references": {"page_start": 4, "page_end": 4},
        },
        createdAt=now,
        updatedAt=now,
    )
    repo = MagicMock()
    repo.get_conversation_by_id = AsyncMock(return_value=convo)
    repo.list_recent_messages = AsyncMock(return_value=[])

    file_service = MagicMock()
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))
    )
    file_service._get_file_and_check_access = AsyncMock(
        return_value=SimpleNamespace(id="doc-2", projectId="proj-1", name="new.pdf")
    )

    svc = ConversationService(conversation_repo=repo, file_service=file_service)
    ctx = await svc.load_understanding_context(
        conversation_id="conv-1",
        project_id="proj-1",
        user_id="user-1",
        override_document_id="doc-2",
    )
    assert ctx["active_document_id"] == "doc-2"
    assert "section_references" not in ctx["context_state"]
    assert "page_references" not in ctx["context_state"]
    assert "last_referenced_document" not in ctx["context_state"]


def test_refine_previous_answer_preserves_sources_and_handles_uncited_answers(
    client, monkeypatch, restore_current_user_override
):
    from app.services.conversation_service import conversation_service
    from app.services.documents.answer_generation import refine_previous_answer

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        "app.services.documents.answer_generation.gemini_service.generate_text",
        lambda **kw: SimpleNamespace(text="Refined answer [S1].", model="gemini-2.5-flash"),
    )

    # 1. Cited answer -> preserves valid source metadata
    cited = refine_previous_answer(
        instruction="Make it shorter",
        previous_answer="Original answer [S1].",
        previous_sources=[
            {"source_id": "S1", "document_name": "policy.pdf", "chunk_index": 2, "page_numbers": [3]},
            {"invalid": "entry"},
        ],
    )
    assert cited["sources"] == [
        {"source_id": "S1", "document_name": "policy.pdf", "chunk_index": 2, "page_numbers": [3]}
    ]

    # 2. Uncited answer -> returns empty sources
    uncited = refine_previous_answer(
        instruction="Make it shorter",
        previous_answer="Original uncited answer.",
        previous_sources=[],
    )
    assert uncited["sources"] == []

    # 3. Conversation endpoint preserves prior turn's sources into refined response
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        conversation_service.file_service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )
    monkeypatch.setattr(
        conversation_service.file_service,
        "_get_file_and_check_access",
        AsyncMock(return_value=SimpleNamespace(id="doc-1", projectId="proj-1", name="policy.pdf", currentVersion=1)),
    )
    now = datetime.now(timezone.utc)
    convo = SimpleNamespace(
        id="conv-1",
        userId="user-1",
        organizationId="org-1",
        projectId="proj-1",
        activeDocumentId="doc-1",
        activeDocument=SimpleNamespace(id="doc-1", name="policy.pdf"),
        title="Policy",
        rollingSummary=None,
        contextState={"active_document_id": "doc-1"},
        createdAt=now,
        updatedAt=now,
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "get_conversation_by_id",
        AsyncMock(return_value=convo),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "list_recent_messages",
        AsyncMock(
            return_value=[
                SimpleNamespace(role="user", content="What is retention?", metadata={}),
                SimpleNamespace(
                    role="assistant",
                    content="Retention is 7 years [S1].",
                    metadata={
                        "sources": [
                            {"source_id": "S1", "document_name": "policy.pdf", "chunk_index": 2, "page_numbers": [3]}
                        ]
                    },
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "record_turn_atomic",
        AsyncMock(
            return_value=(
                SimpleNamespace(
                    id="u1", conversationId="conv-1", role="user", content="Explain that more simply",
                    intent=None, documentId="doc-1", editPlanId=None, editPlan=None, metadata={}, createdAt=now,
                ),
                SimpleNamespace(
                    id="a1", conversationId="conv-1", role="assistant", content="Refined answer [S1].",
                    intent="rag", documentId="doc-1", editPlanId=None, editPlan=None, metadata={}, createdAt=now,
                ),
            )
        ),
    )

    res = client.post(
        "/projects/proj-1/ai/conversations/conv-1/messages",
        json={"question": "Explain that more simply"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["response"]["sources"] == [
        {"source_id": "S1", "document_name": "policy.pdf", "chunk_index": 2, "page_numbers": [3]}
    ]


@pytest.mark.asyncio
async def test_active_document_switch_a_to_b_to_a_clears_and_persists_context():
    from app.services.conversation_service import ConversationService

    now = datetime.now(timezone.utc)
    stored_convo = SimpleNamespace(
        id="conv-1",
        userId="user-1",
        organizationId="org-1",
        projectId="proj-1",
        activeDocumentId="doc-A",
        activeDocument=SimpleNamespace(id="doc-A", name="docA.pdf"),
        title="Test",
        rollingSummary=None,
        contextState={
            "active_document_id": "doc-A",
            "active_document_name": "docA.pdf",
            "last_referenced_document": "docA.pdf",
            "section_references": ["5. Conclusion"],
            "page_references": {"page_start": 4, "page_end": 4},
        },
        createdAt=now,
        updatedAt=now,
    )

    async def fake_update(cid, **kwargs):
        if kwargs.get("active_document_id") is not None:
            stored_convo.activeDocumentId = kwargs["active_document_id"]
        if kwargs.get("context_state") is not None:
            stored_convo.contextState = dict(kwargs["context_state"])
        return stored_convo

    repo = MagicMock()
    repo.get_conversation_by_id = AsyncMock(side_effect=lambda cid: stored_convo)
    repo.update_conversation = AsyncMock(side_effect=fake_update)
    repo.list_recent_messages = AsyncMock(return_value=[])

    file_service = MagicMock()
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))
    )
    file_service._get_file_and_check_access = AsyncMock(
        side_effect=lambda fid, uid: SimpleNamespace(
            id=fid,
            projectId="proj-1",
            name="docA.pdf" if fid == "doc-A" else "docB.pdf",
        )
    )

    svc = ConversationService(conversation_repo=repo, file_service=file_service)

    # Switch A -> B: A-specific references must be cleared in persisted contextState
    await svc.update_conversation(
        conversation_id="conv-1",
        project_id="proj-1",
        user_id="user-1",
        active_document_id="doc-B",
    )
    assert stored_convo.activeDocumentId == "doc-B"
    assert "section_references" not in stored_convo.contextState
    assert "page_references" not in stored_convo.contextState
    assert "last_referenced_document" not in stored_convo.contextState

    # Switch B -> A: stale A references must NOT be restored
    await svc.update_conversation(
        conversation_id="conv-1",
        project_id="proj-1",
        user_id="user-1",
        active_document_id="doc-A",
    )
    ctx = await svc.load_understanding_context(
        conversation_id="conv-1",
        project_id="proj-1",
        user_id="user-1",
    )
    assert ctx["active_document_id"] == "doc-A"
    assert "section_references" not in ctx["context_state"]
    assert "page_references" not in ctx["context_state"]


def test_generate_grounded_answer_and_rag_endpoints_succeed_without_prompt_nameerror(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller
    from app.services.ai.schemas import AIAnswerResponse
    from app.services.conversation_service import conversation_service
    from app.services.documents.answer_generation import generate_grounded_answer

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")

    captured_contents = []

    def fake_structured(**kw):
        captured_contents.append(kw["contents"])
        return SimpleNamespace(
            model="gemini-2.5-flash",
            parsed=AIAnswerResponse(
                status="answered",
                answer="Retention is 7 years [S1].",
                key_points=["7 years"],
                citations=[
                    {"source_id": "S1", "document_name": "policy.pdf", "page_number": 1, "supporting_text": "7 years"}
                ],
                limitations=[],
            ),
        )

    monkeypatch.setattr(
        "app.services.documents.answer_generation.gemini_service.generate_structured",
        fake_structured,
    )

    rag_ctx = {
        "context": "[S1] policy.pdf (Page 1):\nRetention is 7 years.",
        "sources": [{"source_id": "S1", "document_name": "policy.pdf", "chunk_index": 0, "page_numbers": [1]}],
    }

    # 1. Direct generate_grounded_answer invocation
    direct = generate_grounded_answer("What is retention?", rag_ctx)
    assert direct["answer"] == "Retention is 7 years [S1]."
    assert direct["sources"] == rag_ctx["sources"]
    assert "DOCUMENT CONTEXT:" in captured_contents[0]
    assert "What is retention?" in captured_contents[0]

    # 2. Failure path raises controlled RuntimeError (not NameError)
    monkeypatch.setattr(
        "app.services.documents.answer_generation.gemini_service.generate_structured",
        MagicMock(side_effect=RuntimeError("Upstream 503")),
    )
    with pytest.raises(RuntimeError, match="All configured Gemini models failed"):
        generate_grounded_answer("What is retention?", rag_ctx)

    # Restore fake_structured for endpoint checks
    monkeypatch.setattr(
        "app.services.documents.answer_generation.gemini_service.generate_structured",
        fake_structured,
    )

    # 3. Legacy /ai/ask RAG
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )
    monkeypatch.setattr(
        "app.api.routers.ai.orchestrate_ai_request",
        lambda **kw: {"response": None, "rag_context": rag_ctx},
    )
    r_ask = client.post("/projects/proj-1/ai/ask", json={"question": "What is retention?"})
    assert r_ask.status_code == 200, r_ask.text
    assert r_ask.json()["answer"] == "Retention is 7 years [S1]."

    # 4. Persistent conversation RAG
    now = datetime.now(timezone.utc)
    convo = SimpleNamespace(
        id="conv-1", userId="user-1", organizationId="org-1", projectId="proj-1",
        activeDocumentId=None, activeDocument=None, title="New conversation",
        rollingSummary=None, contextState={}, createdAt=now, updatedAt=now,
    )
    monkeypatch.setattr(
        conversation_service.file_service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "get_conversation_by_id",
        AsyncMock(return_value=convo),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "list_recent_messages",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "record_turn_atomic",
        AsyncMock(
            return_value=(
                SimpleNamespace(
                    id="u1", conversationId="conv-1", role="user", content="What is retention?",
                    intent=None, documentId=None, editPlanId=None, editPlan=None, metadata={}, createdAt=now,
                ),
                SimpleNamespace(
                    id="a1", conversationId="conv-1", role="assistant", content="Retention is 7 years [S1].",
                    intent="rag", documentId=None, editPlanId=None, editPlan=None, metadata={"sources": rag_ctx["sources"]}, createdAt=now,
                ),
            )
        ),
    )
    r_conv = client.post(
        "/projects/proj-1/ai/conversations/conv-1/messages",
        json={"question": "What is retention?"},
    )
    assert r_conv.status_code == 200, r_conv.text
    assert r_conv.json()["response"]["answer"] == "Retention is 7 years [S1]."
