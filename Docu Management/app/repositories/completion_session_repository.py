"""
Completion Session Repository
=============================
Prisma data access layer for DocumentCompletionSession and
DocumentCompletionValue.
"""

from __future__ import annotations

from typing import Any

from prisma import Json

from app.db.client import prisma
from app.services.completion_validation_service import evaluate_session_completeness
from app.services.exceptions import ConflictError, NotFoundError


class CompletionSessionRepository:
    """Repository for managing completion sessions and per-field answers."""

    _SESSION_INCLUDE = {
        "template": True,
        "templateVersion": {
            "include": {
                "fields": {"order_by": {"orderIndex": "asc"}},
            }
        },
        "values": True,
    }

    async def create_session_with_initial_values(
        self,
        *,
        organization_id: str,
        project_id: str,
        template_id: str,
        template_version_id: str,
        user_id: str,
        status: str,
        initial_values: list[dict[str, Any]],
    ):
        async with prisma.tx() as tx:
            session = await tx.documentcompletionsession.create(
                data={
                    "organizationId": organization_id,
                    "projectId": project_id,
                    "templateId": template_id,
                    "templateVersionId": template_version_id,
                    "userId": user_id,
                    "status": status,
                }
            )
            for item in initial_values:
                val_data: dict[str, Any] = {
                    "sessionId": session.id,
                    "templateFieldId": item["templateFieldId"],
                    "status": item["status"],
                    "source": item["source"],
                    "version": 1,
                }
                if item.get("value") is not None:
                    val_data["value"] = Json(item["value"])
                if item.get("validationError") is not None:
                    val_data["validationError"] = item["validationError"]
                await tx.documentcompletionvalue.create(data=val_data)

            return await tx.documentcompletionsession.find_unique(
                where={"id": session.id},
                include=self._SESSION_INCLUDE,
            )

    async def get_session_by_id(self, session_id: str):
        return await prisma.documentcompletionsession.find_unique(
            where={"id": session_id},
            include=self._SESSION_INCLUDE,
        )

    async def upsert_values_and_recalculate_status(
        self,
        *,
        session_id: str,
        updates: list[dict[str, Any]],
    ):
        """
        Atomically lock the session row (SELECT ... FOR UPDATE), upsert the
        submitted field values, re-read all session values inside the same
        transaction, and recalculate completeness status.
        """
        async with prisma.tx() as tx:
            locked_rows = await tx.query_raw(
                'SELECT "id", "status", "templateVersionId" '
                'FROM "DocumentCompletionSession" '
                'WHERE "id" = $1 FOR UPDATE',
                session_id,
            )
            if not locked_rows:
                raise NotFoundError("Completion session not found")

            locked_status = str(locked_rows[0]["status"])
            if locked_status in ("COMPLETED", "CANCELLED"):
                raise ConflictError(
                    f"Cannot submit answers to a {locked_status} completion session"
                )

            template_version_id = str(locked_rows[0]["templateVersionId"])
            stale_field_ids: set[str] = set()

            for item in updates:
                existing = await tx.documentcompletionvalue.find_unique(
                    where={
                        "sessionId_templateFieldId": {
                            "sessionId": session_id,
                            "templateFieldId": item["templateFieldId"],
                        }
                    }
                )
                if "expectedVersion" in item:
                    expected_ver = item["expectedVersion"]
                    if expected_ver is None:
                        if existing is not None:
                            stale_field_ids.add(item["templateFieldId"])
                            continue
                    else:
                        if existing is None or existing.version != expected_ver:
                            stale_field_ids.add(item["templateFieldId"])
                            continue

                payload: dict[str, Any] = {
                    "status": item["status"],
                    "source": item["source"],
                    "validationError": item.get("validationError"),
                }
                if item.get("value") is not None:
                    payload["value"] = Json(item["value"])
                else:
                    payload["value"] = Json(None)

                if existing:
                    payload["version"] = existing.version + 1
                    await tx.documentcompletionvalue.update(
                        where={"id": existing.id},
                        data=payload,
                    )
                else:
                    payload["sessionId"] = session_id
                    payload["templateFieldId"] = item["templateFieldId"]
                    payload["version"] = 1
                    await tx.documentcompletionvalue.create(data=payload)

            # Re-read authoritative fields & values inside the locked transaction
            fields = await tx.templatefield.find_many(
                where={"templateVersionId": template_version_id},
                order={"orderIndex": "asc"},
            )
            current_values = await tx.documentcompletionvalue.find_many(
                where={"sessionId": session_id},
            )
            completeness = evaluate_session_completeness(fields, current_values)

            updated_session = await tx.documentcompletionsession.update(
                where={"id": session_id},
                data={"status": completeness["recommendedStatus"]},
                include=self._SESSION_INCLUDE,
            )
            return updated_session, stale_field_ids


completion_session_repository = CompletionSessionRepository()
