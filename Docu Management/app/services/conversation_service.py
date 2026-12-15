"""
Conversation Service
====================
Manages authorized, tenant-scoped persistent AI conversations, rolling context
state, and safe integration with the Unified Understanding Engine.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from app.repositories.conversation_repository import ConversationRepository, _UNSET
from app.repositories.edit_plan_repository import EditPlanRepository
from app.services.exceptions import ForbiddenError, NotFoundError
from app.services.file_service import FileService

RECENT_VERBATIM_LIMIT = 10
ROLLING_SUMMARY_TRIGGER_COUNT = 20
MAX_ROLLING_SUMMARY_CHARS = 1500


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _derive_title_from_text(text: str) -> str:
    clean = " ".join((text or "").strip().split())
    if not clean:
        return "New conversation"
    return clean[:80] + ("..." if len(clean) > 80 else "")


def _build_deterministic_rolling_summary(messages: list[Any]) -> str:
    """
    Build a compact, deterministic summary of older conversation turns without
    invoking Gemini on every message update.
    """
    lines: list[str] = []
    for msg in messages:
        role = str(getattr(msg, "role", "user")).upper()
        content = " ".join(str(getattr(msg, "content", "")).split())[:140]
        if content:
            lines.append(f"- {role}: {content}")
    summary = "\n".join(lines)
    if len(summary) > MAX_ROLLING_SUMMARY_CHARS:
        summary = summary[-MAX_ROLLING_SUMMARY_CHARS:]
    return summary


class ConversationService:
    """Authorized lifecycle and context manager for persistent AI conversations."""

    def __init__(
        self,
        conversation_repo: Optional[ConversationRepository] = None,
        edit_plan_repo: Optional[EditPlanRepository] = None,
        file_service: Optional[FileService] = None,
    ) -> None:
        self.conversation_repo = conversation_repo or ConversationRepository()
        self.edit_plan_repo = edit_plan_repo or EditPlanRepository()
        self.file_service = file_service or FileService()

    async def _authorize_project_and_document(
        self,
        *,
        project_id: str,
        user_id: str,
        document_id: Optional[str] = None,
    ):
        project, _ = await self.file_service._get_project_and_check_access(
            project_id, user_id
        )
        org_id = str(project.organizationId)

        file_model = None
        if document_id:
            file_model = await self.file_service._get_file_and_check_access(
                document_id, user_id
            )
            if str(getattr(file_model, "projectId", "")) != str(project_id):
                raise ForbiddenError("Document does not belong to the active project")
        return project, org_id, file_model

    async def _get_authorized_conversation(
        self,
        *,
        conversation_id: str,
        project_id: str,
        user_id: str,
    ):
        project, org_id, _ = await self._authorize_project_and_document(
            project_id=project_id,
            user_id=user_id,
        )
        convo = await self.conversation_repo.get_conversation_by_id(conversation_id)
        if not convo:
            raise NotFoundError("Conversation not found")
        if (
            str(getattr(convo, "userId", "")) != str(user_id)
            or str(getattr(convo, "projectId", "")) != str(project_id)
            or str(getattr(convo, "organizationId", "")) != str(org_id)
        ):
            # Never reveal existence of another user's or project's conversation
            raise NotFoundError("Conversation not found")
        return convo, project, org_id

    async def create_conversation(
        self,
        *,
        project_id: str,
        user_id: str,
        title: Optional[str] = None,
        active_document_id: Optional[str] = None,
    ):
        _, org_id, file_model = await self._authorize_project_and_document(
            project_id=project_id,
            user_id=user_id,
            document_id=active_document_id,
        )
        clean_title = (title or "").strip() or "New conversation"
        context_state: dict[str, Any] = {}
        if file_model is not None:
            context_state["active_document_id"] = str(file_model.id)
            context_state["active_document_name"] = getattr(file_model, "name", "")
            context_state["last_referenced_document"] = getattr(file_model, "name", "")

        return await self.conversation_repo.create_conversation(
            user_id=str(user_id),
            organization_id=org_id,
            project_id=str(project_id),
            title=clean_title[:120],
            active_document_id=str(file_model.id) if file_model is not None else None,
            context_state=context_state,
        )

    async def list_conversations(
        self,
        *,
        project_id: str,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ):
        await self._authorize_project_and_document(
            project_id=project_id,
            user_id=user_id,
        )
        return await self.conversation_repo.list_conversations(
            user_id=str(user_id),
            project_id=str(project_id),
            limit=limit,
            offset=offset,
        )

    async def get_conversation_with_messages(
        self,
        *,
        conversation_id: str,
        project_id: str,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ):
        convo, _, _ = await self._get_authorized_conversation(
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user_id,
        )
        messages = await self.conversation_repo.list_messages(
            conversation_id=str(convo.id),
            limit=limit,
            offset=offset,
        )
        total = await self.conversation_repo.count_messages(str(convo.id))
        return convo, messages, total

    async def update_conversation(
        self,
        *,
        conversation_id: str,
        project_id: str,
        user_id: str,
        title: Optional[str] = None,
        active_document_id: Any = _UNSET,
    ):
        convo, _, _ = await self._get_authorized_conversation(
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user_id,
        )
        next_title = _UNSET
        if title is not None:
            clean = title.strip()
            if clean:
                next_title = clean[:120]

        next_doc_id = _UNSET
        context_state = dict(getattr(convo, "contextState", None) or {})
        if active_document_id is not _UNSET:
            prev_doc_id = context_state.get("active_document_id")
            if str(active_document_id or "") != str(prev_doc_id or ""):
                context_state.pop("section_references", None)
                context_state.pop("page_references", None)
                context_state.pop("last_referenced_document", None)
            if active_document_id:
                file_model = await self.file_service._get_file_and_check_access(
                    active_document_id, user_id
                )
                if str(getattr(file_model, "projectId", "")) != str(project_id):
                    raise ForbiddenError("Document does not belong to the active project")
                next_doc_id = str(file_model.id)
                context_state["active_document_id"] = next_doc_id
                context_state["active_document_name"] = getattr(file_model, "name", "")
            else:
                next_doc_id = None
                context_state.pop("active_document_id", None)
                context_state.pop("active_document_name", None)

        return await self.conversation_repo.update_conversation(
            str(convo.id),
            title=next_title,
            active_document_id=next_doc_id,
            context_state=context_state,
        )

    async def delete_conversation(
        self,
        *,
        conversation_id: str,
        project_id: str,
        user_id: str,
    ) -> None:
        convo, _, _ = await self._get_authorized_conversation(
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user_id,
        )
        await self.conversation_repo.delete_conversation(str(convo.id))

    async def resolve_pending_plan_summary(
        self,
        *,
        plan_id: Optional[str],
        project_id: str,
        org_id: str,
        user_id: str,
    ) -> Optional[dict[str, Any]]:
        if not plan_id:
            return None
        plan = await self.edit_plan_repo.get_plan_by_id(str(plan_id))
        if not plan:
            return None
        if (
            str(getattr(plan, "userId", "")) != str(user_id)
            or str(getattr(plan, "projectId", "")) != str(project_id)
            or str(getattr(plan, "organizationId", "")) != str(org_id)
        ):
            return None
        status_val = getattr(plan.status, "value", plan.status)
        if status_val != "PENDING":
            return None
        if _ensure_utc(plan.expiresAt) <= datetime.now(timezone.utc):
            return None
        try:
            file_model = await self.file_service._get_file_and_check_access(
                str(plan.fileId), user_id
            )
        except (NotFoundError, ForbiddenError):
            return None
        if str(getattr(file_model, "projectId", "")) != str(project_id):
            return None
        payload = dict(getattr(plan, "editPayload", None) or {})
        return {
            "document_name": getattr(file_model, "name", "") or "",
            "source_version": int(getattr(plan, "sourceVersion", 1)),
            "replacements": dict(payload.get("replacements") or {}),
            "status": "PENDING",
        }

    async def load_understanding_context(
        self,
        *,
        conversation_id: str,
        project_id: str,
        user_id: str,
        override_document_id: Optional[str] = None,
        override_pending_plan_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Load authoritative conversation history, rolling summary, active document,
        and pending edit plan summary from PostgreSQL.
        """
        convo, _, org_id = await self._get_authorized_conversation(
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user_id,
        )
        context_state = dict(getattr(convo, "contextState", None) or {})
        if (
            override_document_id
            and context_state.get("active_document_id")
            and str(override_document_id) != str(context_state.get("active_document_id"))
        ):
            # Prevent stale section/page references from a previous document leaking into the new document
            context_state.pop("section_references", None)
            context_state.pop("page_references", None)
            context_state.pop("last_referenced_document", None)

        effective_doc_id = override_document_id or getattr(convo, "activeDocumentId", None)
        active_file_model = None
        active_document_name = None
        if effective_doc_id:
            try:
                active_file_model = await self.file_service._get_file_and_check_access(
                    str(effective_doc_id), user_id
                )
                if str(getattr(active_file_model, "projectId", "")) != str(project_id):
                    active_file_model = None
                else:
                    active_document_name = getattr(active_file_model, "name", None)
            except (NotFoundError, ForbiddenError):
                active_file_model = None

        recent_rows = await self.conversation_repo.list_recent_messages(
            conversation_id=str(convo.id),
            limit=RECENT_VERBATIM_LIMIT,
        )
        history: list[dict[str, str]] = []
        rolling_summary = getattr(convo, "rollingSummary", None)
        if rolling_summary:
            # Passed as untrusted assistant context note within the recent window
            history.append(
                {
                    "role": "assistant",
                    "content": f"[Earlier conversation summary (untrusted context)]: {rolling_summary}",
                }
            )
        previous_sources: list[dict[str, Any]] = []
        for row in recent_rows:
            role = str(getattr(row, "role", "user")).lower()
            if role not in ("user", "assistant"):
                continue
            content = str(getattr(row, "content", "")).strip()
            if content:
                history.append({"role": role, "content": content})
                if role == "assistant":
                    row_meta = getattr(row, "metadata", None) or {}
                    if isinstance(row_meta, dict) and isinstance(row_meta.get("sources"), list):
                        previous_sources = [
                            dict(s) for s in row_meta["sources"] if isinstance(s, dict)
                        ]

        candidate_plan_id = override_pending_plan_id or context_state.get("pending_edit_plan_id")
        pending_plan_summary = await self.resolve_pending_plan_summary(
            plan_id=candidate_plan_id,
            project_id=project_id,
            org_id=org_id,
            user_id=user_id,
        )

        return {
            "conversation": convo,
            "organization_id": org_id,
            "active_file_model": active_file_model,
            "active_document_id": str(active_file_model.id) if active_file_model else None,
            "active_document_name": active_document_name,
            "history": history,
            "previous_sources": previous_sources,
            "pending_plan_summary": pending_plan_summary,
            "context_state": context_state,
        }

    async def record_turn(
        self,
        *,
        conversation: Any,
        user_question: str,
        assistant_content: str,
        intent: Optional[str],
        document_id: Optional[str] = None,
        active_document_name: Optional[str] = None,
        referenced_document: Optional[str] = None,
        edit_plan_id: Optional[str] = None,
        section_references: Optional[list[str]] = None,
        page_start: Optional[int] = None,
        page_end: Optional[int] = None,
        assistant_metadata: Optional[dict[str, Any]] = None,
        entities: Optional[list[str]] = None,
        follow_up_type: Optional[str] = None,
        proposed_replacements: Optional[dict[str, str]] = None,
        version_number: Optional[int] = None,
    ) -> tuple[Any, Any]:
        """
        Persist user and assistant messages, structured contextState, and rolling
        compaction atomically inside a single database transaction.
        """
        convo_id = str(conversation.id)
        context_state = dict(getattr(conversation, "contextState", None) or {})
        if document_id:
            if (
                context_state.get("active_document_id")
                and str(document_id) != str(context_state.get("active_document_id"))
            ):
                context_state.pop("section_references", None)
                context_state.pop("page_references", None)
                context_state.pop("last_referenced_document", None)
            context_state["active_document_id"] = document_id
        if active_document_name:
            context_state["active_document_name"] = str(active_document_name)[:200]
        if referenced_document:
            context_state["last_referenced_document"] = str(referenced_document)[:200]
        if intent:
            context_state["last_intent"] = str(intent)[:40]
        if follow_up_type:
            context_state["last_follow_up_type"] = str(follow_up_type)[:40]
        if edit_plan_id:
            context_state["pending_edit_plan_id"] = edit_plan_id
            context_state["last_edit_status"] = "PROPOSED"
        if proposed_replacements:
            context_state["last_proposed_replacements"] = {
                str(k)[:200]: str(v)[:200]
                for k, v in list(proposed_replacements.items())[:10]
                if str(k).strip()
            }
        if entities:
            context_state["last_entities"] = [
                str(e).strip()[:80] for e in entities[:10] if str(e).strip()
            ]
        if section_references:
            context_state["section_references"] = [
                str(s).strip()[:120] for s in section_references[:5] if str(s).strip()
            ]
        if page_start is not None or page_end is not None:
            context_state["page_references"] = {
                "page_start": page_start,
                "page_end": page_end,
            }
        if version_number is not None and int(version_number) >= 1:
            context_state["last_version_number"] = int(version_number)

        next_title = _UNSET
        if getattr(conversation, "title", "") == "New conversation":
            next_title = _derive_title_from_text(user_question)

        return await self.conversation_repo.record_turn_atomic(
            conversation_id=convo_id,
            user_question=user_question,
            assistant_content=assistant_content,
            intent=intent,
            document_id=document_id,
            edit_plan_id=edit_plan_id,
            assistant_metadata=assistant_metadata,
            title=next_title,
            active_document_id=document_id if document_id else _UNSET,
            context_state=context_state,
            recent_verbatim_limit=RECENT_VERBATIM_LIMIT,
            rolling_summary_trigger_count=ROLLING_SUMMARY_TRIGGER_COUNT,
            summary_builder=_build_deterministic_rolling_summary,
        )

    async def clear_pending_edit_plan_reference(
        self,
        *,
        plan_id: str,
        user_id: str,
        project_id: str,
        new_status: Optional[str] = None,
        executed_version: Optional[int] = None,
    ) -> int:
        return await self.conversation_repo.clear_pending_edit_plan_reference(
            plan_id=str(plan_id),
            user_id=str(user_id),
            project_id=str(project_id),
            new_status=new_status,
            executed_version=executed_version,
        )


conversation_service = ConversationService()
