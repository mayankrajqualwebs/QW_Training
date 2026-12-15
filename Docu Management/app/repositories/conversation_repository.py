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

    async def record_turn_atomic(
        self,
        *,
        conversation_id: str,
        user_question: str,
        assistant_content: str,
        intent: Optional[str] = None,
        document_id: Optional[str] = None,
        edit_plan_id: Optional[str] = None,
        assistant_metadata: Optional[dict[str, Any]] = None,
        title: Any = _UNSET,
        active_document_id: Any = _UNSET,
        context_state: Any = _UNSET,
        recent_verbatim_limit: int = 10,
        rolling_summary_trigger_count: int = 20,
        summary_builder: Any = None,
    ) -> tuple[Any, Any]:
        """
        Atomically persist the user message, assistant message, optional rolling
        summary compaction, and parent conversation update in one Prisma transaction.
        """
        async with prisma.tx() as transaction:
            user_msg = await transaction.chatmessage.create(
                data={
                    "conversationId": conversation_id,
                    "role": "user",
                    "content": user_question,
                    "documentId": document_id,
                },
                include={"editPlan": True},
            )

            assistant_data: dict[str, Any] = {
                "conversationId": conversation_id,
                "role": "assistant",
                "content": assistant_content,
                "intent": intent,
                "documentId": document_id,
                "editPlanId": edit_plan_id,
            }
            if assistant_metadata is not None:
                assistant_data["metadata"] = Json(assistant_metadata)
            assistant_msg = await transaction.chatmessage.create(
                data=assistant_data,
                include={"editPlan": True},
            )

            update_data: dict[str, Any] = {
                "updatedAt": datetime.now(timezone.utc),
            }
            if title is not _UNSET:
                update_data["title"] = title
            if active_document_id is not _UNSET:
                update_data["activeDocumentId"] = active_document_id
            if context_state is not _UNSET:
                update_data["contextState"] = (
                    Json(context_state) if context_state is not None else None
                )

            if summary_builder is not None:
                total_count = await transaction.chatmessage.count(
                    where={"conversationId": conversation_id}
                )
                if total_count > rolling_summary_trigger_count:
                    older_count = total_count - recent_verbatim_limit
                    if older_count > 0:
                        older_msgs = await transaction.chatmessage.find_many(
                            where={"conversationId": conversation_id},
                            order={"createdAt": "asc"},
                            take=older_count,
                            skip=0,
                        )
                        update_data["rollingSummary"] = summary_builder(older_msgs)

            await transaction.conversation.update(
                where={"id": conversation_id},
                data=update_data,
                include={"activeDocument": True},
            )
            return user_msg, assistant_msg

    async def clear_pending_edit_plan_reference(
        self,
        *,
        plan_id: str,
        user_id: str,
        project_id: str,
        new_status: Optional[str] = None,
        executed_version: Optional[int] = None,
    ) -> int:
        """
        Clear pending_edit_plan_id from contextState for authorized conversations
        associated with the given plan_id, and optionally record executed/cancelled
        edit status without touching unrelated conversations.
        """
        linked_messages = await prisma.chatmessage.find_many(
            where={"editPlanId": plan_id},
            include={"conversation": True},
        )
        seen_ids: set[str] = set()
        cleared = 0
        for msg in linked_messages:
            convo = getattr(msg, "conversation", None)
            if not convo:
                continue
            cid = str(getattr(convo, "id", ""))
            if not cid or cid in seen_ids:
                continue
            seen_ids.add(cid)
            if (
                str(getattr(convo, "userId", "")) != str(user_id)
                or str(getattr(convo, "projectId", "")) != str(project_id)
            ):
                continue
            ctx = dict(getattr(convo, "contextState", None) or {})
            if str(ctx.get("pending_edit_plan_id", "")) == str(plan_id):
                ctx.pop("pending_edit_plan_id", None)
                if new_status == "EXECUTED":
                    ctx["last_edit_status"] = "EXECUTED"
                    if isinstance(ctx.get("last_proposed_replacements"), dict):
                        ctx["last_executed_replacements"] = dict(ctx["last_proposed_replacements"])
                    if executed_version is not None:
                        ctx["last_version_number"] = int(executed_version)
                elif new_status == "CANCELLED":
                    ctx["last_edit_status"] = "CANCELLED"
                await prisma.conversation.update(
                    where={"id": cid},
                    data={"contextState": Json(ctx)},
                )
                cleared += 1
        return cleared
