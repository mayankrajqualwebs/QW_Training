"""
Phase 3 Tests — Persistent Conversational AI
============================================
Covers conversation CRUD, tenant/user isolation, pagination, rolling context
compaction, simulated page-refresh follow-up restoration, and backward
compatibility of /projects/{project_id}/ai/ask.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.dependencies import get_current_user
from app.main import app
from app.services.ai.understanding import UnderstandingResult
from app.services.conversation_service import (
    ROLLING_SUMMARY_TRIGGER_COUNT,
    ConversationService,
)
from app.services.exceptions import NotFoundError


@pytest.fixture
def restore_current_user_override():
    original = app.dependency_overrides.get(get_current_user)
    yield
    if original is None:
        app.dependency_overrides.pop(get_current_user, None)
    else:
        app.dependency_overrides[get_current_user] = original


def _make_convo(
    *,
    convo_id="conv-1",
    user_id="user-1",
    org_id="org-1",
    project_id="proj-1",
    title="New conversation",
    active_document_id="doc-1",
    active_doc_name="report.pdf",
    rolling_summary=None,
    context_state=None,
):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=convo_id,
        userId=user_id,
        organizationId=org_id,
        projectId=project_id,
        activeDocumentId=active_document_id,
        activeDocument=SimpleNamespace(id=active_document_id, name=active_doc_name)
        if active_document_id
        else None,
        title=title,
        rollingSummary=rolling_summary,
        contextState=context_state or {},
        createdAt=now,
        updatedAt=now,
    )


def _make_msg(
    *,
    msg_id="msg-1",
    convo_id="conv-1",
    role="user",
    content="Hello",
    intent=None,
    document_id="doc-1",
    edit_plan_id=None,
    edit_plan=None,
    metadata=None,
    created_at=None,
):
    return SimpleNamespace(
        id=msg_id,
        conversationId=convo_id,
        role=role,
        content=content,
        intent=intent,
        documentId=document_id,
        editPlanId=edit_plan_id,
        editPlan=edit_plan,
        metadata=metadata or {},
        createdAt=created_at or datetime.now(timezone.utc),
    )


def test_conversation_create_list_get_and_delete(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller
    from app.services.conversation_service import conversation_service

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
        AsyncMock(return_value=SimpleNamespace(id="doc-1", projectId="proj-1", name="report.pdf")),
    )

    convo = _make_convo()
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "create_conversation",
        AsyncMock(return_value=convo),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "list_conversations",
        AsyncMock(return_value=[convo]),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "get_conversation_by_id",
        AsyncMock(return_value=convo),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "list_messages",
        AsyncMock(
            return_value=[
                _make_msg(msg_id="m1", role="user", content="First"),
                _make_msg(msg_id="m2", role="assistant", content="Second", intent="rag"),
            ]
        ),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "count_messages",
        AsyncMock(return_value=2),
    )
    delete_mock = AsyncMock(return_value=convo)
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "delete_conversation",
        delete_mock,
    )

    r_create = client.post(
        "/projects/proj-1/ai/conversations",
        json={"title": "Q&A Thread", "active_document_id": "doc-1"},
    )
    assert r_create.status_code == 201
    assert r_create.json()["id"] == "conv-1"
    assert r_create.json()["active_document_name"] == "report.pdf"

    r_list = client.get("/projects/proj-1/ai/conversations")
    assert r_list.status_code == 200
    assert len(r_list.json()) == 1

    r_get = client.get("/projects/proj-1/ai/conversations/conv-1?limit=10&offset=0")
    assert r_get.status_code == 200
    detail = r_get.json()
    assert detail["total_messages"] == 2
    assert [m["content"] for m in detail["messages"]] == ["First", "Second"]

    r_del = client.delete("/projects/proj-1/ai/conversations/conv-1")
    assert r_del.status_code == 204
    delete_mock.assert_awaited_once_with("conv-1")


@pytest.mark.asyncio
async def test_conversation_ownership_and_cross_project_org_isolation():
    file_service = MagicMock()
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(SimpleNamespace(id="proj-1", organizationId="org-1"), SimpleNamespace(role="OWNER"))
    )
    repo = MagicMock()
    # Owned by a different user
    repo.get_conversation_by_id = AsyncMock(
        return_value=_make_convo(user_id="user-other", project_id="proj-1", org_id="org-1")
    )
    svc = ConversationService(conversation_repo=repo, file_service=file_service)

    with pytest.raises(NotFoundError):
        await svc.get_conversation_with_messages(
            conversation_id="conv-1", project_id="proj-1", user_id="user-1"
        )

    # Owned by same user, but different project/org
    repo.get_conversation_by_id = AsyncMock(
        return_value=_make_convo(user_id="user-1", project_id="proj-other", org_id="org-other")
    )
    with pytest.raises(NotFoundError):
        await svc.delete_conversation(
            conversation_id="conv-1", project_id="proj-1", user_id="user-1"
        )


def test_simulated_page_refresh_restores_history_active_doc_and_pending_plan(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller
    from app.services.conversation_service import conversation_service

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
        AsyncMock(
            return_value=SimpleNamespace(
                id="doc-1",
                projectId="proj-1",
                name="report.pdf",
                status="UPLOADED",
                contentType="application/pdf",
            )
        ),
    )

    future_exp = datetime.now(timezone.utc) + timedelta(minutes=15)
    convo = _make_convo(
        active_document_id="doc-1",
        context_state={"pending_edit_plan_id": "plan-55"},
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
                _make_msg(msg_id="m1", role="user", content="Replace Old Co with New Co"),
                _make_msg(
                    msg_id="m2",
                    role="assistant",
                    content="Prepared edit proposal.",
                    intent="document_edit",
                    edit_plan_id="plan-55",
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        conversation_service.edit_plan_repo,
        "get_plan_by_id",
        AsyncMock(
            return_value=SimpleNamespace(
                id="plan-55",
                userId="user-1",
                projectId="proj-1",
                organizationId="org-1",
                fileId="doc-1",
                sourceVersion=1,
                status="PENDING",
                expiresAt=future_exp,
                editPayload={"replacements": {"Old Co": "New Co"}},
            )
        ),
    )

    captured_understand = {}

    def fake_understand(**kwargs):
        captured_understand.update(kwargs)
        return UnderstandingResult(
            intent="clarification",
            execution_mode="clarify",
            clarification_question="Please click Confirm Edit on the proposal card to apply changes.",
            decision_source="context_resolution",
        )

    monkeypatch.setattr("app.api.routers.ai.understand_request", fake_understand)

    appended = []

    async def fake_append(**kwargs):
        appended.append(kwargs)
        return _make_msg(
            msg_id=f"msg-{len(appended)}",
            role=kwargs["role"],
            content=kwargs["content"],
            intent=kwargs.get("intent"),
        )

    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "append_message",
        AsyncMock(side_effect=fake_append),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "count_messages",
        AsyncMock(return_value=4),
    )
    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "update_conversation",
        AsyncMock(return_value=convo),
    )

    # Follow-up sent after simulated refresh (no client history or document_id needed)
    res = client.post(
        "/projects/proj-1/ai/conversations/conv-1/messages",
        json={"question": "What about that pending edit?"},
    )
    assert res.status_code == 200, res.text
    assert captured_understand["document_id"] == "doc-1"
    assert captured_understand["active_document_name"] == "report.pdf"
    assert len(captured_understand["history"]) == 2
    assert captured_understand["pending_plan_summary"] == {
        "document_name": "report.pdf",
        "source_version": 1,
        "replacements": {"Old Co": "New Co"},
        "status": "PENDING",
    }
    assert len(appended) == 2
    assert appended[0]["role"] == "user"
    assert appended[1]["role"] == "assistant"


@pytest.mark.asyncio
async def test_rolling_summary_compacts_older_turns_without_gemini():
    file_service = MagicMock()
    repo = MagicMock()
    convo = _make_convo(title="New conversation")
    repo.append_message = AsyncMock(side_effect=[_make_msg(msg_id="u1"), _make_msg(msg_id="a1")])
    repo.count_messages = AsyncMock(return_value=ROLLING_SUMMARY_TRIGGER_COUNT + 2)
    repo.list_messages = AsyncMock(
        return_value=[
            _make_msg(msg_id=f"m{i}", role="user" if i % 2 == 0 else "assistant", content=f"Turn {i}")
            for i in range(12)
        ]
    )
    repo.update_conversation = AsyncMock(return_value=convo)

    svc = ConversationService(conversation_repo=repo, file_service=file_service)
    await svc.record_turn(
        conversation=convo,
        user_question="Explain section 3",
        assistant_content="Section 3 covers security.",
        intent="rag",
        document_id="doc-1",
        active_document_name="report.pdf",
    )

    repo.update_conversation.assert_awaited_once()
    call_kwargs = repo.update_conversation.call_args.kwargs
    assert call_kwargs["title"] == "Explain section 3"
    assert "Turn 0" in call_kwargs["rolling_summary"]
    assert call_kwargs["context_state"]["last_intent"] == "rag"


def test_legacy_ask_endpoint_remains_backward_compatible(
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

    res = client.post(
        "/projects/proj-1/ai/ask",
        json={"question": "Compare a.pdf and b.pdf"},
    )
    assert res.status_code == 200
    assert res.json()["intent"] == "clarification"
