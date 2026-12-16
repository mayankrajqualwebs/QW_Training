"""
Completion Session Service
==========================
Manages completion session lifecycle, project/template authorization,
template-version pinning, and deterministic field validation.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.repositories.completion_session_repository import (
    CompletionSessionRepository,
    completion_session_repository,
)
from app.repositories.project_repository import ProjectRepository, project_repository
from app.repositories.template_repository import TemplateRepository, template_repository
from app.schemas.completion_extraction import CompletionContextTurn
from app.schemas.completion_session import CompletionAnswerItem
from app.services.completion.field_extraction_service import (
    FieldExtractionService,
    field_extraction_service,
)
from app.services.completion_validation_service import (
    evaluate_session_completeness,
    validate_field_value,
)
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)


class CompletionSessionService:
    """Service for DocumentCompletionSession and DocumentCompletionValue."""

    def __init__(
        self,
        session_repo: CompletionSessionRepository = completion_session_repository,
        template_repo: TemplateRepository = template_repository,
        project_repo: ProjectRepository = project_repository,
        extraction_service: FieldExtractionService = field_extraction_service,
    ):
        self.session_repo = session_repo
        self.template_repo = template_repo
        self.project_repo = project_repo
        self.extraction_service = extraction_service

    async def _check_project_membership(self, project_id: str, user_id: str):
        """Verify project existence and organization membership (no Platform ADMIN bypass)."""
        project = await self.project_repo.get_project_by_id(project_id)
        if not project:
            raise NotFoundError("Project not found")

        membership = await self.project_repo.get_user_membership(
            project.organizationId,
            user_id,
        )
        if not membership:
            raise ForbiddenError("You do not have access to this project")

        return project, membership

    async def _get_authorized_session(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
    ):
        await self._check_project_membership(project_id, user_id)
        session = await self.session_repo.get_session_by_id(session_id)
        if not session or session.projectId != project_id:
            raise NotFoundError("Completion session not found")
        if session.userId != user_id:
            raise ForbiddenError("You do not have access to this completion session")
        return session

    @staticmethod
    def _serialize_session(session: Any) -> dict[str, Any]:
        version = session.templateVersion
        fields = getattr(version, "fields", None) or []
        values = getattr(session, "values", None) or []
        by_field_id = {v.templateFieldId: v for v in values}

        completeness = evaluate_session_completeness(fields, values)

        field_states: list[dict[str, Any]] = []
        for field in fields:
            val_rec = by_field_id.get(field.id)
            field_states.append(
                {
                    "fieldId": field.id,
                    "fieldKey": field.key,
                    "label": field.label,
                    "fieldType": getattr(field.fieldType, "value", field.fieldType),
                    "required": field.required,
                    "orderIndex": field.orderIndex,
                    "questionPrompt": field.questionPrompt,
                    "value": val_rec.value if val_rec else None,
                    "status": (
                        getattr(val_rec.status, "value", val_rec.status)
                        if val_rec
                        else "MISSING"
                    ),
                    "validationError": val_rec.validationError if val_rec else None,
                    "source": (
                        getattr(val_rec.source, "value", val_rec.source)
                        if val_rec
                        else "USER"
                    ),
                    "version": val_rec.version if val_rec else 1,
                    "updatedAt": val_rec.updatedAt if val_rec else session.updatedAt,
                }
            )

        return {
            "id": session.id,
            "organizationId": session.organizationId,
            "projectId": session.projectId,
            "templateId": session.templateId,
            "templateVersionId": session.templateVersionId,
            "templateVersionNumber": version.versionNumber,
            "userId": session.userId,
            "status": getattr(session.status, "value", session.status),
            "isComplete": completeness["isComplete"],
            "missingRequiredFields": completeness["missingRequiredFields"],
            "validationErrors": completeness["validationErrors"],
            "fields": field_states,
            "createdAt": session.createdAt,
            "updatedAt": session.updatedAt,
        }

    async def start_session(
        self,
        *,
        project_id: str,
        user_id: str,
        template_id: str,
    ) -> dict[str, Any]:
        project, _ = await self._check_project_membership(project_id, user_id)

        template = await self.template_repo.get_template_by_id(template_id)
        if not template or template.projectId != project_id:
            raise NotFoundError("Template not found")

        tpl_status = getattr(template.status, "value", template.status)
        if tpl_status != "PUBLISHED" or not template.publishedVersionId or not template.publishedVersion:
            raise ConflictError(
                "Only published templates can be used to start a completion session"
            )

        pub_version = template.publishedVersion
        fields = getattr(pub_version, "fields", None) or []

        initial_values: list[dict[str, Any]] = []
        pseudo_records: list[Any] = []
        for field in fields:
            default_val = getattr(field, "defaultValue", None)
            if default_val is not None:
                res = validate_field_value(field, default_val)
                source = "DEFAULT"
            else:
                res = validate_field_value(field, None)
                source = "USER"

            initial_values.append(
                {
                    "templateFieldId": field.id,
                    "value": res.normalized_value,
                    "status": res.status,
                    "validationError": res.error,
                    "source": source,
                }
            )
            pseudo_records.append(
                SimpleNamespace(
                    templateFieldId=field.id,
                    status=res.status,
                    validationError=res.error,
                )
            )

        completeness = evaluate_session_completeness(fields, pseudo_records)
        session = await self.session_repo.create_session_with_initial_values(
            organization_id=project.organizationId,
            project_id=project_id,
            template_id=template.id,
            template_version_id=pub_version.id,
            user_id=user_id,
            status=completeness["recommendedStatus"],
            initial_values=initial_values,
        )
        return self._serialize_session(session)

    async def get_session(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        session = await self._get_authorized_session(
            project_id=project_id,
            session_id=session_id,
            user_id=user_id,
        )
        return self._serialize_session(session)

    async def submit_answers(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
        answers: list[CompletionAnswerItem],
    ) -> dict[str, Any]:
        session = await self._get_authorized_session(
            project_id=project_id,
            session_id=session_id,
            user_id=user_id,
        )

        sess_status = getattr(session.status, "value", session.status)
        if sess_status in ("COMPLETED", "CANCELLED"):
            raise ConflictError(
                f"Cannot submit answers to a {sess_status} completion session"
            )

        fields = getattr(session.templateVersion, "fields", None) or []
        fields_by_key = {f.key: f for f in fields}

        seen_keys: set[str] = set()
        for item in answers:
            if item.fieldKey in seen_keys:
                raise ValidationError(
                    f"Duplicate fieldKey '{item.fieldKey}' in request"
                )
            if item.fieldKey not in fields_by_key:
                raise ValidationError(
                    f"Unknown fieldKey '{item.fieldKey}' for this template version"
                )
            seen_keys.add(item.fieldKey)

        updates: list[dict[str, Any]] = []
        for item in answers:
            field = fields_by_key[item.fieldKey]
            res = validate_field_value(field, item.value)
            updates.append(
                {
                    "templateFieldId": field.id,
                    "value": res.normalized_value,
                    "status": res.status,
                    "validationError": res.error,
                    "source": "USER",
                }
            )

        updated_session, _ = await self.session_repo.upsert_values_and_recalculate_status(
            session_id=session.id,
            updates=updates,
        )
        return self._serialize_session(updated_session)

    async def get_validation_state(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        session = await self._get_authorized_session(
            project_id=project_id,
            session_id=session_id,
            user_id=user_id,
        )
        fields = getattr(session.templateVersion, "fields", None) or []
        values = getattr(session, "values", None) or []
        completeness = evaluate_session_completeness(fields, values)
        return {
            "sessionId": session.id,
            "status": getattr(session.status, "value", session.status),
            "isComplete": completeness["isComplete"],
            "missingRequiredFields": completeness["missingRequiredFields"],
            "validationErrors": completeness["validationErrors"],
        }

    @staticmethod
    def _select_next_question(
        serialized_session: dict[str, Any],
        fields_by_key: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Select the next missing required (or invalid) field's configured questionPrompt."""
        missing_keys = serialized_session.get("missingRequiredFields") or []
        for key in missing_keys:
            f = fields_by_key.get(key)
            if f:
                return {
                    "fieldKey": f.key,
                    "label": f.label,
                    "questionPrompt": f.questionPrompt,
                    "required": bool(f.required),
                }

        for err_item in serialized_session.get("validationErrors") or []:
            f = fields_by_key.get(err_item["fieldKey"])
            if f:
                return {
                    "fieldKey": f.key,
                    "label": f.label,
                    "questionPrompt": f.questionPrompt,
                    "required": bool(f.required),
                }
        return None

    async def process_message(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
        message: str,
        conversation_context: list[CompletionContextTurn] | None = None,
    ) -> dict[str, Any]:
        session = await self._get_authorized_session(
            project_id=project_id,
            session_id=session_id,
            user_id=user_id,
        )

        sess_status = getattr(session.status, "value", session.status)
        if sess_status in ("COMPLETED", "CANCELLED"):
            raise ConflictError(
                f"Cannot process messages for a {sess_status} completion session"
            )

        fields = getattr(session.templateVersion, "fields", None) or []
        fields_by_key = {f.key: f for f in fields}
        current_values = getattr(session, "values", None) or []
        expected_version_by_field_id = {
            v.templateFieldId: v.version for v in current_values
        }

        extraction = await self.extraction_service.extract_fields(
            message=message,
            fields=fields,
            current_values=current_values,
            conversation_context=conversation_context,
        )

        # Combine extracted_values and corrections (corrections take precedence per key)
        candidate_map: dict[str, tuple[Any, str, str]] = {}
        for item in extraction.extracted_values:
            candidate_map[item.field_key] = (
                item.value,
                "extracted",
                item.source_type,
            )
        for corr in extraction.corrections:
            candidate_map[corr.field_key] = (
                corr.proposed_value,
                "corrected",
                "explicit",
            )

        updates: list[dict[str, Any]] = []
        applied_updates: list[dict[str, Any]] = []
        rejected_candidates: list[dict[str, Any]] = []

        for field_key, (raw_val, change_type, source_type) in candidate_map.items():
            field = fields_by_key.get(field_key)
            if not field:
                rejected_candidates.append(
                    {
                        "fieldKey": field_key,
                        "candidateValue": raw_val,
                        "reason": "Unknown field key for this template version",
                    }
                )
                continue

            res = validate_field_value(field, raw_val)
            if res.status == "VALID":
                persisted_source = (
                    "AI_INFERRED" if source_type == "inferred" else "AI_EXTRACTED"
                )
                updates.append(
                    {
                        "templateFieldId": field.id,
                        "value": res.normalized_value,
                        "status": "VALID",
                        "validationError": None,
                        "source": persisted_source,
                        "expectedVersion": expected_version_by_field_id.get(field.id),
                    }
                )
                applied_updates.append(
                    {
                        "fieldKey": field.key,
                        "value": res.normalized_value,
                        "changeType": change_type,
                        "sourceType": source_type,
                    }
                )
            else:
                rejected_candidates.append(
                    {
                        "fieldKey": field.key,
                        "candidateValue": raw_val,
                        "reason": res.error or f"{field.label} failed validation",
                    }
                )

        if updates:
            updated_session, stale_field_ids = (
                await self.session_repo.upsert_values_and_recalculate_status(
                    session_id=session.id,
                    updates=updates,
                )
            )
            if stale_field_ids:
                stale_keys = {
                    f.key for f in fields if f.id in stale_field_ids
                }
                filtered_applied = []
                for upd in applied_updates:
                    if upd["fieldKey"] in stale_keys:
                        rejected_candidates.append(
                            {
                                "fieldKey": upd["fieldKey"],
                                "candidateValue": upd["value"],
                                "reason": "Field was updated concurrently by a newer request; stale candidate discarded",
                            }
                        )
                    else:
                        filtered_applied.append(upd)
                applied_updates = filtered_applied
        else:
            updated_session = session

        serialized = self._serialize_session(updated_session)
        next_question = self._select_next_question(serialized, fields_by_key)

        ambiguous_fields = [
            {"fieldKey": a.field_key, "reason": a.reason}
            for a in extraction.ambiguous_fields
            if a.field_key in fields_by_key
        ]

        return {
            "session": serialized,
            "messageSummary": extraction.message_summary,
            "appliedUpdates": applied_updates,
            "rejectedCandidates": rejected_candidates,
            "ambiguousFields": ambiguous_fields,
            "nextQuestion": next_question,
        }


completion_session_service = CompletionSessionService()
