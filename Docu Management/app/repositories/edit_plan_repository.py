"""
Edit Plan Repository
====================
Persists and retrieves server-managed DocumentEditPlan records in PostgreSQL via Prisma.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from prisma import Json

from app.db.client import prisma


class EditPlanRepository:
    """Repository for conversational document edit plans."""

    async def create_plan(
        self,
        user_id: str,
        organization_id: str,
        project_id: str,
        file_id: str,
        source_version: int,
        edit_payload: dict[str, Any],
        expected_replacements: int,
        expected_modified_pages: list[int],
        expires_at: datetime,
    ):
        """Persist a validated PENDING edit plan bound to user, project, file, and sourceVersion."""
        return await prisma.documenteditplan.create(
            data={
                "userId": user_id,
                "organizationId": organization_id,
                "projectId": project_id,
                "fileId": file_id,
                "sourceVersion": source_version,
                "editPayload": Json(edit_payload),
                "expectedReplacements": expected_replacements,
                "expectedModifiedPages": expected_modified_pages,
                "status": "PENDING",
                "expiresAt": expires_at,
            }
        )

    async def get_plan_by_id(self, plan_id: str):
        """Fetch an edit plan with its associated file metadata."""
        return await prisma.documenteditplan.find_unique(
            where={"id": plan_id},
            include={"file": True},
        )

    async def list_pending_plans_for_user(
        self,
        user_id: str,
        project_id: str,
    ):
        """List pending edit plans belonging to a user within a project."""
        return await prisma.documenteditplan.find_many(
            where={
                "userId": user_id,
                "projectId": project_id,
                "status": "PENDING",
            },
            order={"createdAt": "desc"},
        )

    async def claim_plan_for_execution(
        self,
        plan_id: str,
        user_id: str,
        project_id: str,
        now: datetime,
    ) -> bool:
        """
        Atomically transition a PENDING, unexpired plan to EXECUTING.
        Returns True only if this caller won the single conditional database update.
        """
        updated_count = await prisma.documenteditplan.update_many(
            where={
                "id": plan_id,
                "userId": user_id,
                "projectId": project_id,
                "status": "PENDING",
                "expiresAt": {"gt": now},
            },
            data={
                "status": "EXECUTING",
                "claimedAt": now,
            },
        )
        return updated_count == 1

    async def mark_executed(
        self,
        plan_id: str,
        result_metadata: dict[str, Any],
        executed_at: datetime,
    ) -> bool:
        """Mark an EXECUTING plan as EXECUTED after permanent version creation."""
        updated_count = await prisma.documenteditplan.update_many(
            where={
                "id": plan_id,
                "status": "EXECUTING",
            },
            data={
                "status": "EXECUTED",
                "executedAt": executed_at,
                "resultMetadata": Json(result_metadata),
                "errorMessage": None,
            },
        )
        return updated_count == 1

    async def mark_failed(
        self,
        plan_id: str,
        error_message: str,
        result_metadata: Optional[dict[str, Any]] = None,
    ) -> bool:
        """Mark an EXECUTING plan as FAILED when execution definitively fails."""
        data: dict[str, Any] = {
            "status": "FAILED",
            "errorMessage": error_message,
        }
        if result_metadata is not None:
            data["resultMetadata"] = Json(result_metadata)

        updated_count = await prisma.documenteditplan.update_many(
            where={
                "id": plan_id,
                "status": "EXECUTING",
            },
            data=data,
        )
        return updated_count == 1

    async def mark_expired(self, plan_id: str) -> bool:
        """Conditionally mark a PENDING plan as EXPIRED."""
        updated_count = await prisma.documenteditplan.update_many(
            where={
                "id": plan_id,
                "status": "PENDING",
            },
            data={"status": "EXPIRED"},
        )
        return updated_count == 1

    async def cancel_plan(
        self,
        plan_id: str,
        user_id: str,
        project_id: str,
    ) -> bool:
        """Conditionally transition a PENDING plan owned by user/project to CANCELLED."""
        updated_count = await prisma.documenteditplan.update_many(
            where={
                "id": plan_id,
                "userId": user_id,
                "projectId": project_id,
                "status": "PENDING",
            },
            data={"status": "CANCELLED"},
        )
        return updated_count == 1

    async def find_stale_executing_plans(self, stale_before: datetime):
        """Find EXECUTING plans whose execution lease timestamp precedes stale_before."""
        return await prisma.documenteditplan.find_many(
            where={
                "status": "EXECUTING",
                "claimedAt": {"lte": stale_before},
            },
            include={"file": True},
        )
