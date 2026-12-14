"""
Document Edit Execution Service
===============================
Handles confirmation, cancellation, and safe recovery of server-managed
DocumentEditPlan records, delegating all permanent PDF writes to PDFEditService.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.repositories.edit_plan_repository import EditPlanRepository
from app.repositories.file_repository import FileRepository
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.services.file_service import FileService
from app.services.pdf_edit_service import PDFEditService

DEFAULT_EXECUTION_LEASE_SECONDS = 300


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class DocumentEditExecutionService:
    """Confirms, cancels, and recovers conversational PDF edit plans safely."""

    def __init__(
        self,
        file_service: Optional[FileService] = None,
        file_repo: Optional[FileRepository] = None,
        edit_plan_repo: Optional[EditPlanRepository] = None,
        pdf_edit_service: Optional[PDFEditService] = None,
    ) -> None:
        self.file_service = file_service or FileService()
        self.file_repo = file_repo or self.file_service.file_repo
        self.edit_plan_repo = edit_plan_repo or EditPlanRepository()
        self.pdf_edit_service = pdf_edit_service or PDFEditService(
            file_service=self.file_service,
            file_repo=self.file_repo,
        )

    async def _load_and_authorize_plan(
        self,
        plan_id: str,
        project_id: str,
        user,
    ):
        plan = await self.edit_plan_repo.get_plan_by_id(plan_id)
        if not plan or str(plan.projectId) != str(project_id):
            # Do not reveal plans from other projects or non-existent plans
            raise NotFoundError("Edit plan not found")

        if str(plan.userId) != str(user.id):
            raise ForbiddenError("You do not have permission to access this edit plan")

        _, membership = await self.file_service._get_project_and_check_access(
            str(project_id), user.id
        )
        self.file_service._check_upload_permission(membership)
        return plan

    async def confirm_plan(
        self,
        plan_id: str,
        project_id: str,
        user,
    ) -> dict[str, Any]:
        """
        Atomically claim a PENDING edit plan and execute it via PDFEditService
        using only the server-persisted editPayload and expected sourceVersion.
        """
        plan = await self._load_and_authorize_plan(plan_id, project_id, user)
        status_val = getattr(plan.status, "value", plan.status)

        if status_val == "EXECUTED":
            raise ConflictError("Edit plan has already been executed")
        if status_val == "EXECUTING":
            raise ConflictError("Edit plan is currently executing")
        if status_val == "CANCELLED":
            raise ConflictError("Edit plan has been cancelled")
        if status_val == "EXPIRED":
            raise ConflictError("Edit plan has expired")
        if status_val != "PENDING":
            raise ConflictError(f"Edit plan cannot be executed from status '{status_val}'")

        now = datetime.now(timezone.utc)
        if _ensure_utc(plan.expiresAt) <= now:
            await self.edit_plan_repo.mark_expired(str(plan.id))
            raise ConflictError("Edit plan has expired. Please create a new edit proposal.")

        file_model = await self.file_service._get_file_and_check_access(
            str(plan.fileId), user.id
        )
        if str(file_model.projectId) != str(project_id):
            raise NotFoundError("Edit plan not found")
        if int(file_model.currentVersion) != int(plan.sourceVersion):
            raise ConflictError(
                f"Document version has changed (expected v{plan.sourceVersion}, "
                f"found v{file_model.currentVersion}). Please create a new edit proposal."
            )

        claimed = await self.edit_plan_repo.claim_plan_for_execution(
            plan_id=str(plan.id),
            user_id=str(user.id),
            project_id=str(project_id),
            now=now,
        )
        if not claimed:
            raise ConflictError(
                "Edit plan could not be claimed (already claimed, executed, cancelled, or expired)."
            )

        payload = dict(plan.editPayload or {})
        replacements = dict(payload.get("replacements") or {})
        use_regex = bool(payload.get("use_regex", False))
        whole_span = bool(payload.get("whole_span", False))
        raw_pages = payload.get("pages")
        pages = (int(raw_pages[0]), int(raw_pages[1])) if raw_pages else None
        reprocess_ai = bool(payload.get("reprocess_ai", True))

        try:
            # Re-check current version immediately prior to permanent execution
            fresh_file = await self.file_repo.get_file_by_id(str(plan.fileId))
            if not fresh_file or int(fresh_file.currentVersion) != int(plan.sourceVersion):
                raise ConflictError(
                    "Document version changed before execution began. Please create a new edit proposal."
                )

            result = await self.pdf_edit_service.replace_text(
                file_id=str(plan.fileId),
                user=user,
                replacements=replacements,
                use_regex=use_regex,
                whole_span=whole_span,
                pages=pages,
                expected_source_version=int(plan.sourceVersion),
            )
            if not result.get("version_created"):
                raise ConflictError(
                    "No matching replacements were applied; no new version was created."
                )

            result_meta = {
                "new_version_number": result["new_version_number"],
                "previous_version_number": result["previous_version_number"],
                "replacements_made": result["replacements_made"],
                "pages_modified": result["pages_modified"],
                "warnings": list(result.get("warnings", [])),
            }
            await self.edit_plan_repo.mark_executed(
                plan_id=str(plan.id),
                result_metadata=result_meta,
                executed_at=datetime.now(timezone.utc),
            )
            result["reprocess_ai"] = reprocess_ai
            return result

        except Exception as exc:
            await self.edit_plan_repo.mark_failed(
                plan_id=str(plan.id),
                error_message=str(exc),
            )
            raise

    async def cancel_plan(
        self,
        plan_id: str,
        project_id: str,
        user,
    ) -> dict[str, Any]:
        """Conditionally cancel a PENDING edit plan belonging to user and project."""
        plan = await self._load_and_authorize_plan(plan_id, project_id, user)
        status_val = getattr(plan.status, "value", plan.status)

        if status_val != "PENDING":
            raise ConflictError(
                f"Edit plan cannot be cancelled from status '{status_val}'"
            )

        cancelled = await self.edit_plan_repo.cancel_plan(
            plan_id=str(plan.id),
            user_id=str(user.id),
            project_id=str(project_id),
        )
        if not cancelled:
            raise ConflictError("Edit plan could not be cancelled because it is no longer pending")

        return {
            "plan_id": str(plan.id),
            "status": "CANCELLED",
            "file_id": str(plan.fileId),
            "source_version": int(plan.sourceVersion),
            "message": "Edit plan cancelled successfully.",
        }

    async def recover_stale_executing_plan(
        self,
        plan_id: str,
        lease_seconds: int = DEFAULT_EXECUTION_LEASE_SECONDS,
    ) -> str:
        """
        Inspect a stale EXECUTING plan whose lease expired and reconcile it using
        FileVersion records without ever re-running S3 mutations or resetting to PENDING.
        """
        plan = await self.edit_plan_repo.get_plan_by_id(plan_id)
        if not plan:
            raise NotFoundError("Edit plan not found")

        status_val = getattr(plan.status, "value", plan.status)
        if status_val != "EXECUTING":
            return str(status_val)

        now = datetime.now(timezone.utc)
        claimed_at = getattr(plan, "claimedAt", None)
        if claimed_at is not None and _ensure_utc(claimed_at) > (
            now - timedelta(seconds=lease_seconds)
        ):
            raise ConflictError("Execution lease has not expired yet")

        expected_new_version = int(plan.sourceVersion) + 1
        versions = await self.file_repo.list_file_versions(str(plan.fileId))
        matching_version = next(
            (
                v
                for v in versions
                if int(v.versionNumber) == expected_new_version
                and str(getattr(v, "uploadedById", "")) == str(plan.userId)
                and "_edit_" in str(getattr(v, "objectKey", ""))
                and (
                    claimed_at is None
                    or _ensure_utc(v.createdAt) >= _ensure_utc(claimed_at)
                )
            ),
            None,
        )

        if matching_version is not None:
            await self.edit_plan_repo.mark_executed(
                plan_id=str(plan.id),
                result_metadata={
                    "recovered": True,
                    "new_version_number": int(matching_version.versionNumber),
                    "previous_version_number": int(plan.sourceVersion),
                    "replacements_made": int(getattr(plan, "expectedReplacements", 0)),
                    "pages_modified": len(getattr(plan, "expectedModifiedPages", []) or []),
                },
                executed_at=now,
            )
            return "EXECUTED"

        await self.edit_plan_repo.mark_failed(
            plan_id=str(plan.id),
            error_message=(
                "Execution did not complete before the lease expired; "
                "no edited version was committed."
            ),
        )
        return "FAILED"


document_edit_execution_service = DocumentEditExecutionService()
