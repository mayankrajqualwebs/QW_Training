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

    async def fake_record_turn_atomic(**kwargs):
        appended.append(kwargs)
        return (
            _make_msg(msg_id="msg-1", role="user", content=kwargs["user_question"]),
            _make_msg(
                msg_id="msg-2",
                role="assistant",
                content=kwargs["assistant_content"],
                intent=kwargs.get("intent"),
            ),
        )

    monkeypatch.setattr(
        conversation_service.conversation_repo,
        "record_turn_atomic",
        AsyncMock(side_effect=fake_record_turn_atomic),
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
    assert len(appended) == 1
    assert appended[0]["user_question"] == "What about that pending edit?"
    assert appended[0]["intent"] == "clarification"


@pytest.mark.asyncio
async def test_rolling_summary_compacts_older_turns_without_gemini():
    file_service = MagicMock()
    repo = MagicMock()
    convo = _make_convo(title="New conversation")
    repo.record_turn_atomic = AsyncMock(
        return_value=(_make_msg(msg_id="u1"), _make_msg(msg_id="a1"))
    )

    svc = ConversationService(conversation_repo=repo, file_service=file_service)
    await svc.record_turn(
        conversation=convo,
        user_question="Explain section 3",
        assistant_content="Section 3 covers security.",
        intent="rag",
        document_id="doc-1",
        active_document_name="report.pdf",
    )

    repo.record_turn_atomic.assert_awaited_once()
    call_kwargs = repo.record_turn_atomic.call_args.kwargs
    assert call_kwargs["title"] == "Explain section 3"
    assert call_kwargs["context_state"]["last_intent"] == "rag"
    summary_text = call_kwargs["summary_builder"](
        [
            _make_msg(msg_id=f"m{i}", role="user" if i % 2 == 0 else "assistant", content=f"Turn {i}")
            for i in range(12)
        ]
    )
    assert "Turn 0" in summary_text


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


@pytest.mark.asyncio
async def test_record_turn_atomic_commits_together_and_rolls_back_on_second_insert_failure(
    monkeypatch,
):
    from app.repositories.conversation_repository import ConversationRepository

    committed_rows = []
    staged_rows = []
    convo_updates = []
    tx_exit_args = []

    class FakeTx:
        def __init__(self, fail_second_insert: bool):
            self.fail_second_insert = fail_second_insert
            self.chatmessage = self
            self.conversation = self
            self._insert_calls = 0

        async def create(self, data, include=None):
            self._insert_calls += 1
            if self.fail_second_insert and self._insert_calls == 2:
                raise RuntimeError("Simulated DB failure on assistant message")
            row = _make_msg(
                msg_id=f"m-{self._insert_calls}",
                role=data["role"],
                content=data["content"],
                intent=data.get("intent"),
            )
            staged_rows.append(row)
            return row

        async def count(self, where):
            return len(staged_rows)

        async def update(self, where, data, include=None):
            convo_updates.append((where, data))
            return _make_convo()

    class FakeTxCtx:
        def __init__(self, fail_second_insert: bool):
            self.tx = FakeTx(fail_second_insert)

        async def __aenter__(self):
            staged_rows.clear()
            return self.tx

        async def __aexit__(self, exc_type, exc, tb):
            tx_exit_args.append(exc_type)
            if exc_type is None:
                committed_rows.extend(staged_rows)
            else:
                staged_rows.clear()
            return False

    class FakePrisma:
        def __init__(self, fail_second_insert: bool):
            self.fail_second_insert = fail_second_insert
            self.chatmessage = MagicMock(create=AsyncMock(side_effect=AssertionError("Must use tx")))
            self.conversation = MagicMock(update=AsyncMock(side_effect=AssertionError("Must use tx")))

        def tx(self):
            return FakeTxCtx(self.fail_second_insert)

    repo = ConversationRepository()

    # 1. Failure-injection: second insert fails -> transaction rolls back completely
    monkeypatch.setattr(
        "app.repositories.conversation_repository.prisma",
        FakePrisma(fail_second_insert=True),
    )
    with pytest.raises(RuntimeError, match="Simulated DB failure"):
        await repo.record_turn_atomic(
            conversation_id="conv-1",
            user_question="Hello",
            assistant_content="World",
            intent="rag",
        )
    assert tx_exit_args[-1] is RuntimeError
    assert committed_rows == []
    assert convo_updates == []

    # 2. Happy path: both messages + conversation update commit atomically inside tx
    monkeypatch.setattr(
        "app.repositories.conversation_repository.prisma",
        FakePrisma(fail_second_insert=False),
    )
    u_msg, a_msg = await repo.record_turn_atomic(
        conversation_id="conv-1",
        user_question="Hello",
        assistant_content="World",
        intent="rag",
        context_state={"last_intent": "rag"},
    )
    assert tx_exit_args[-1] is None
    assert len(committed_rows) == 2
    assert u_msg.content == "Hello"
    assert a_msg.content == "World"
    assert len(convo_updates) == 1


def test_conversation_message_question_length_validation(
    client, monkeypatch, restore_current_user_override
):
    from pydantic import ValidationError as PydanticValidationError
    from app.schemas.ai import ConversationMessageSendRequest
    from app.services.conversation_service import conversation_service

    # Valid boundary (2000 chars)
    ok = ConversationMessageSendRequest(question="a" * 2000)
    assert len(ok.question) == 2000

    # Empty rejected
    with pytest.raises(PydanticValidationError):
        ConversationMessageSendRequest(question="")

    # >2000 rejected
    with pytest.raises(PydanticValidationError):
        ConversationMessageSendRequest(question="a" * 2001)

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="user-1", email="owner@example.com"
    )
    monkeypatch.setattr(
        conversation_service,
        "load_understanding_context",
        AsyncMock(side_effect=AssertionError("Should fail schema validation first")),
    )

    r_empty = client.post(
        "/projects/proj-1/ai/conversations/conv-1/messages",
        json={"question": ""},
    )
    assert r_empty.status_code == 422

    r_long = client.post(
        "/projects/proj-1/ai/conversations/conv-1/messages",
        json={"question": "x" * 2001},
    )
    assert r_long.status_code == 422


@pytest.mark.asyncio
async def test_clear_pending_edit_plan_reference_only_clears_matching_authorized_plan(
    monkeypatch,
):
    from app.repositories.conversation_repository import ConversationRepository

    updated_calls = []

    class FakePrisma:
        def __init__(self):
            self.chatmessage = self
            self.conversation = self

        async def find_many(self, where, include=None):
            return [
                SimpleNamespace(
                    conversation=_make_convo(
                        convo_id="conv-match",
                        user_id="user-1",
                        project_id="proj-1",
                        context_state={"pending_edit_plan_id": "plan-1", "last_intent": "document_edit"},
                    )
                ),
                SimpleNamespace(
                    conversation=_make_convo(
                        convo_id="conv-other-plan",
                        user_id="user-1",
                        project_id="proj-1",
                        context_state={"pending_edit_plan_id": "plan-2"},
                    )
                ),
                SimpleNamespace(
                    conversation=_make_convo(
                        convo_id="conv-other-user",
                        user_id="user-2",
                        project_id="proj-1",
                        context_state={"pending_edit_plan_id": "plan-1"},
                    )
                ),
            ]

        async def update(self, where, data):
            updated_calls.append((where, data))
            return _make_convo()

    monkeypatch.setattr("app.repositories.conversation_repository.prisma", FakePrisma())
    repo = ConversationRepository()
    cleared = await repo.clear_pending_edit_plan_reference(
        plan_id="plan-1", user_id="user-1", project_id="proj-1"
    )
    assert cleared == 1
    assert len(updated_calls) == 1
    assert updated_calls[0][0] == {"id": "conv-match"}

