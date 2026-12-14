"""
Conversation Repository
=======================
Persists and retrieves Conversation and ChatMessage records in PostgreSQL via Prisma.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from prisma import Json

from app.db.client import prisma

_UNSET = object()


class ConversationRepository:
    """Repository for persistent AI Assistant conversations and messages."""

    async def create_conversation(
        self,
        *,
        user_id: str,
        organization_id: str,
        project_id: str,
        title: str,
        active_document_id: Optional[str] = None,
        context_state: Optional[dict[str, Any]] = None,
    ):
        data: dict[str, Any] = {
            "userId": user_id,
            "organizationId": organization_id,
            "projectId": project_id,
            "title": title,
            "activeDocumentId": active_document_id,
        }
        if context_state is not None:
            data["contextState"] = Json(context_state)
        return await prisma.conversation.create(
            data=data,
            include={"activeDocument": True},
        )

    async def list_conversations(
        self,
        *,
        user_id: str,
        project_id: str,
        limit: int = 50,
        offset: int = 0,
    ):
        return await prisma.conversation.find_many(
            where={
                "userId": user_id,
                "projectId": project_id,
            },
            order={"updatedAt": "desc"},
            take=limit,
            skip=offset,
            include={"activeDocument": True},
        )

    async def get_conversation_by_id(self, conversation_id: str):
        return await prisma.conversation.find_unique(
            where={"id": conversation_id},
            include={"activeDocument": True},
        )

    async def update_conversation(
        self,
        conversation_id: str,
        *,
        title: Any = _UNSET,
        active_document_id: Any = _UNSET,
        rolling_summary: Any = _UNSET,
        context_state: Any = _UNSET,
    ):
        data: dict[str, Any] = {}
        if title is not _UNSET:
            data["title"] = title
        if active_document_id is not _UNSET:
            data["activeDocumentId"] = active_document_id
        if rolling_summary is not _UNSET:
            data["rollingSummary"] = rolling_summary
        if context_state is not _UNSET:
            data["contextState"] = Json(context_state) if context_state is not None else None
        if not data:
            return await self.get_conversation_by_id(conversation_id)
        return await prisma.conversation.update(
            where={"id": conversation_id},
            data=data,
            include={"activeDocument": True},
        )

    async def delete_conversation(self, conversation_id: str):
        return await prisma.conversation.delete(where={"id": conversation_id})

    async def append_message(
        self,
        *,
        conversation_id: str,
        role: str,
        content: str,
        intent: Optional[str] = None,
        document_id: Optional[str] = None,
        edit_plan_id: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ):
        data: dict[str, Any] = {
            "conversationId": conversation_id,
            "role": role,
            "content": content,
            "intent": intent,
            "documentId": document_id,
            "editPlanId": edit_plan_id,
        }
        if metadata is not None:
            data["metadata"] = Json(metadata)
        msg = await prisma.chatmessage.create(
            data=data,
            include={"editPlan": True},
        )
        # Touch updatedAt on parent conversation so recent threads sort first
        await prisma.conversation.update(
            where={"id": conversation_id},
            data={"updatedAt": datetime.now(timezone.utc)},
        )
        return msg

    async def list_messages(
        self,
        *,
        conversation_id: str,
        limit: int = 50,
        offset: int = 0,
    ):
        return await prisma.chatmessage.find_many(
            where={"conversationId": conversation_id},
            order={"createdAt": "asc"},
            take=limit,
            skip=offset,
            include={"editPlan": True},
        )

    async def list_recent_messages(
        self,
        *,
        conversation_id: str,
        limit: int = 12,
    ):
        rows = await prisma.chatmessage.find_many(
            where={"conversationId": conversation_id},
            order={"createdAt": "desc"},
            take=limit,
            include={"editPlan": True},
        )
        return list(reversed(rows))

    async def count_messages(self, conversation_id: str) -> int:
        return await prisma.chatmessage.count(where={"conversationId": conversation_id})
