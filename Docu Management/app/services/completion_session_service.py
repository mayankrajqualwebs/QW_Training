"""
Completion Session Service
==========================
Manages completion session lifecycle, project/template authorization,
template-version pinning, and deterministic field validation.
"""

from __future__ import annotations

from datetime import date
import re
from types import SimpleNamespace
from typing import Any, Optional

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


_MONTH_NAME_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_MONTH_NAMES_PATTERN = "|".join(_MONTH_NAME_MAP.keys())
_TEXT_DATE_MDY_RE = re.compile(
    rf"\b({_MONTH_NAMES_PATTERN})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(\d{{4}})\b",
    re.IGNORECASE,
)
_TEXT_DATE_DMY_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_NAMES_PATTERN})\s*,?\s*(\d{{4}})\b",
    re.IGNORECASE,
)
_AMBIGUOUS_NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")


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
        if not hasattr(self, "_pending_clarifications"):
            self._pending_clarifications: dict[str, dict[str, Any]] = {}
        pending_clarification = self._pending_clarifications.get(session.id)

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

    @staticmethod
    def _verify_candidate_evidence(
        field: Any,
        candidate_value: Any,
        raw_evidence: Optional[str],
        user_message: str,
    ) -> Optional[str]:
        """
        Deterministically verify that raw_evidence is non-empty, appears in
        user_message, and genuinely supports candidate_value without silent
        AI repairs or inventions.
        """
        evidence = (raw_evidence or "").strip()
        if not evidence:
            return f"Missing supporting evidence in message for '{field.key}'"

        if evidence.lower() not in (user_message or "").lower():
            return f"Supporting evidence for '{field.key}' was not found in the current message"

        field_type = getattr(field.fieldType, "value", field.fieldType)
        cand_str = str(candidate_value).strip()

        if field_type == "EMAIL":
            if cand_str.lower() not in evidence.lower():
                return (
                    f"Email '{cand_str}' does not match the exact value provided in '{evidence}'"
                )

        elif field_type == "PHONE":
            cand_digits = re.sub(r"\D", "", cand_str)
            ev_digits = re.sub(r"\D", "", evidence)
            if not cand_digits or cand_digits != ev_digits:
                return (
                    f"Phone '{cand_str}' does not match the digits provided in '{evidence}'"
                )

        elif field_type == "NUMBER":
            try:
                cand_num = float(cand_str)
            except ValueError:
                return None  # Let validate_field_value report invalid number
            ev_nums = [
                float(m.group(0))
                for m in re.finditer(r"[+-]?\d+(?:\.\d+)?", evidence)
            ]
            if not any(n == cand_num for n in ev_nums):
                return (
                    f"Number '{cand_str}' does not match any number in '{evidence}'"
                )

        elif field_type == "DATE":
            try:
                cand_date = date.fromisoformat(cand_str)
            except ValueError:
                return None  # Let validate_field_value report invalid date

            unambiguous_dates: set[date] = set()
            for iso_match in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", evidence):
                try:
                    unambiguous_dates.add(date.fromisoformat(iso_match))
                except ValueError:
                    pass

            for m_str, d_str, y_str in _TEXT_DATE_MDY_RE.findall(evidence):
                month = _MONTH_NAME_MAP.get(m_str.lower())
                if month:
                    try:
                        unambiguous_dates.add(date(int(y_str), month, int(d_str)))
                    except ValueError:
                        pass

            for d_str, m_str, y_str in _TEXT_DATE_DMY_RE.findall(evidence):
                month = _MONTH_NAME_MAP.get(m_str.lower())
                if month:
                    try:
                        unambiguous_dates.add(date(int(y_str), month, int(d_str)))
                    except ValueError:
                        pass

            if cand_date in unambiguous_dates:
                return None

            # Detect ambiguous numeric slash/dash dates (e.g. 12/01/2026)
            for p1_str, p2_str, _ in _AMBIGUOUS_NUMERIC_DATE_RE.findall(evidence):
                p1, p2 = int(p1_str), int(p2_str)
                if p1 != p2 and p1 <= 12 and p2 <= 12:
                    return (
                        f"AMBIGUOUS_DATE: Numeric date '{evidence}' is ambiguous (MM/DD vs DD/MM); please clarify using YYYY-MM-DD or month name"
                    )

            return (
                f"Date '{cand_str}' is not supported by an unambiguous complete date in '{evidence}'"
            )

        return None

    async def process_message(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
        message: str,
        conversation_context: list[CompletionContextTurn] | None = None,
        client_message_id: str | None = None,
    ) -> dict[str, Any]:
        if not hasattr(self, "_recent_message_responses"):
            self._recent_message_responses: dict[tuple[str, str], dict[str, Any]] = {}
        if client_message_id:
            cached = self._recent_message_responses.get((session_id, client_message_id))
            if cached is not None:
                return cached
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
        if not hasattr(self, "_pending_clarifications"):
            self._pending_clarifications: dict[str, dict[str, Any]] = {}
        pending_clarification = self._pending_clarifications.get(session.id)
        current_values = getattr(session, "values", None) or []
        expected_version_by_field_id = {
            v.templateFieldId: v.version for v in current_values
        }

        extraction = await self.extraction_service.extract_fields(
            message=message,
            fields=fields,
            current_values=current_values,
            conversation_context=conversation_context,
            pending_clarification=pending_clarification,
        )

        # Combine extracted_values and corrections (corrections take precedence per key)
        candidate_map: dict[str, tuple[Any, str, str, str]] = {}
        for item in extraction.extracted_values:
            candidate_map[item.field_key] = (
                item.value,
                item.raw_evidence,
                "extracted",
                item.source_type,
            )
        for corr in extraction.corrections:
            candidate_map[corr.field_key] = (
                corr.proposed_value,
                corr.raw_evidence,
                "corrected",
                "explicit",
            )

        updates: list[dict[str, Any]] = []
        applied_updates: list[dict[str, Any]] = []
        rejected_candidates: list[dict[str, Any]] = []

        for field_key, (raw_val, raw_evidence, change_type, source_type) in candidate_map.items():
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

            evidence_err = self._verify_candidate_evidence(
                field=field,
                candidate_value=raw_val,
                raw_evidence=raw_evidence,
                user_message=message,
            )
            if evidence_err:
                rejected_candidates.append(
                    {
                        "fieldKey": field.key,
                        "candidateValue": raw_val,
                        "reason": evidence_err,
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

        # Deterministic partial-date clarification combiner:
        # If a DATE field is pending clarification (e.g. "25 of this month" or "25 December")
        # and the user supplies the missing month/year (e.g. "December 2026" or "year is 2026"),
        # combine them into an ISO-8601 date and validate.
        if (
            pending_clarification
            and pending_clarification.get("fieldType") == "DATE"
            and pending_clarification.get("fieldKey") in fields_by_key
            and pending_clarification.get("fieldKey") not in candidate_map
        ):
            combined_iso = self._try_combine_partial_date(
                pending_clarification.get("previousCandidate") or "",
                message,
            )
            if combined_iso:
                candidate_map[pending_clarification["fieldKey"]] = (
                    combined_iso,
                    "extracted",
                    "explicit",
                    f"{pending_clarification.get('previousCandidate', '')} {message}".strip(),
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
        ambiguous_keys = {a["fieldKey"] for a in ambiguous_fields}
        for rej in rejected_candidates:
            reason = str(rej.get("reason", ""))
            if reason.startswith("AMBIGUOUS_DATE:") and rej["fieldKey"] not in ambiguous_keys:
                clean_reason = reason.removeprefix("AMBIGUOUS_DATE:").strip()
                rej["reason"] = clean_reason
                ambiguous_fields.append(
                    {"fieldKey": rej["fieldKey"], "reason": clean_reason}
                )
                ambiguous_keys.add(rej["fieldKey"])

        natural_reply = (getattr(extraction, "natural_reply", None) or "").strip()
        has_unresolved = bool(ambiguous_fields or rejected_candidates)

        # Update or clear explicit clarification state
        applied_keys = {u["fieldKey"] for u in applied_updates}
        if pending_clarification and pending_clarification["fieldKey"] in applied_keys:
            self._pending_clarifications.pop(session.id, None)
        elif ambiguous_fields:
            first_amb = ambiguous_fields[0]
            amb_field = fields_by_key.get(first_amb["fieldKey"])
            prev_cand = (
                pending_clarification.get("previousCandidate")
                if pending_clarification
                and pending_clarification.get("fieldKey") == first_amb["fieldKey"]
                else None
            )
            self._pending_clarifications[session.id] = {
                "fieldKey": first_amb["fieldKey"],
                "label": amb_field.label if amb_field else first_amb["fieldKey"],
                "fieldType": (
                    getattr(amb_field.fieldType, "value", amb_field.fieldType)
                    if amb_field
                    else "TEXT"
                ),
                "previousCandidate": prev_cand or message,
                "reason": first_amb["reason"],
            }
        elif rejected_candidates:
            first_rej = rejected_candidates[0]
            rej_field = fields_by_key.get(first_rej["fieldKey"])
            self._pending_clarifications[session.id] = {
                "fieldKey": first_rej["fieldKey"],
                "label": rej_field.label if rej_field else first_rej["fieldKey"],
                "fieldType": (
                    getattr(rej_field.fieldType, "value", rej_field.fieldType)
                    if rej_field
                    else "TEXT"
                ),
                "previousCandidate": str(first_rej.get("candidateValue") or message),
                "reason": first_rej["reason"],
            }

        if (
            natural_reply
            and not has_unresolved
            and natural_reply.count("?") <= 1
            and not any(
                f"({tag})" in natural_reply
                for tag in ("extracted", "corrected", "rejected")
            )
        ):
            assistant_reply = natural_reply
        else:
            assistant_reply = self._build_assistant_reply(
                applied_updates=applied_updates,
                ambiguous_fields=ambiguous_fields,
                rejected_candidates=rejected_candidates,
                next_question=None if has_unresolved else next_question,
                session_status=serialized.get("status", "IN_PROGRESS"),
                fields_by_key=fields_by_key,
                message_summary=extraction.message_summary,
            )

        response_payload = {
            "session": serialized,
            "messageSummary": extraction.message_summary,
            "appliedUpdates": applied_updates,
            "rejectedCandidates": rejected_candidates,
            "ambiguousFields": ambiguous_fields,
            "nextQuestion": next_question,
            "assistantReply": assistant_reply,
        }
        if client_message_id:
            self._recent_message_responses[(session_id, client_message_id)] = response_payload
        return response_payload

    @staticmethod
    def _try_combine_partial_date(previous_candidate: str, new_message: str) -> str | None:
        """Combine a partial date (e.g. '25 of this month' or '25 December') with a follow-up ('December 2026' or 'year is 2026')."""
        combined = f"{previous_candidate} {new_message}".lower()
        months = {
            "january": 1, "jan": 1,
            "february": 2, "feb": 2,
            "march": 3, "mar": 3,
            "april": 4, "apr": 4,
            "may": 5,
            "june": 6, "jun": 6,
            "july": 7, "jul": 7,
            "august": 8, "aug": 8,
            "september": 9, "sep": 9, "sept": 9,
            "october": 10, "oct": 10,
            "november": 11, "nov": 11,
            "december": 12, "dec": 12,
        }
        year_match = re.search(r"\b(19\d{2}|20\d{2})\b", new_message) or re.search(
            r"\b(19\d{2}|20\d{2})\b", previous_candidate
        )
        month_num = None
        for name, num in months.items():
            if re.search(rf"\b{name}\b", combined):
                month_num = num
                break
        day_match = re.search(r"\b([1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\b", previous_candidate)
        if not (year_match and month_num and day_match):
            return None
        try:
            return date(int(year_match.group(1)), month_num, int(day_match.group(1))).isoformat()
        except ValueError:
            return None

    @staticmethod
    def _friendly_validation_hint(field: Any, reason: str) -> str:
        f_type = getattr(field.fieldType, "value", field.fieldType) if field else "TEXT"
        label = field.label if field else "that field"
        low = (reason or "").lower()
        if f_type == "EMAIL" or "email" in low:
            return "That email address looks incomplete. Could you check it and send the full address?"
        if f_type == "PHONE" or "phone" in low:
            return "That phone number doesn't look complete. Could you share a valid phone number?"
        if f_type == "DATE" or "date" in low:
            return f"Could you clarify the full date (day, month, and year) for {label}?"
        if f_type == "NUMBER" or "number" in low:
            return f"{label} needs to be a numeric value — could you share the number?"
        return f"Could you double-check {label}? {reason}"

    @staticmethod
    def _build_assistant_reply(
        *,
        applied_updates: list[dict[str, Any]],
        ambiguous_fields: list[dict[str, Any]],
        rejected_candidates: list[dict[str, Any]],
        next_question: dict[str, Any] | None,
        session_status: str,
        fields_by_key: dict[str, Any],
        message_summary: str,
    ) -> str:
        parts: list[str] = []

        if applied_updates:
            items: list[str] = []
            for upd in applied_updates:
                f = fields_by_key.get(upd["fieldKey"])
                label = f.label if f else upd["fieldKey"].replace("_", " ").title()
                items.append(f"{label} as {upd['value']}")
            if len(items) == 1:
                parts.append(f"Thanks — I've noted {items[0]}.")
            elif len(items) == 2:
                parts.append(f"Thanks — I've noted {items[0]} and {items[1]}.")
            else:
                parts.append(
                    f"Thanks — I've noted {', '.join(items[:-1])}, and {items[-1]}."
                )

        if ambiguous_fields:
            parts.append(
                CompletionSessionService._friendly_validation_hint(
                    fields_by_key.get(ambiguous_fields[0]["fieldKey"]),
                    ambiguous_fields[0]["reason"],
                )
            )
        elif rejected_candidates:
            parts.append(
                CompletionSessionService._friendly_validation_hint(
                    fields_by_key.get(rejected_candidates[0]["fieldKey"]),
                    rejected_candidates[0]["reason"],
                )
            )
        elif not applied_updates and message_summary and not next_question:
            parts.append(message_summary)

        if next_question and next_question.get("questionPrompt"):
            prompt = next_question["questionPrompt"].strip()
            parts.append(prompt)
        elif session_status == "READY" and not ambiguous_fields and not rejected_candidates:
            parts.append(
                "All required information for the form has now been collected and validated. "
                "You can review the information below before generating the draft document."
            )

        return "\n\n".join(p for p in parts if p)


completion_session_service = CompletionSessionService()
