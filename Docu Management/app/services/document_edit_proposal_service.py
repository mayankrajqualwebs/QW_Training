"""
Document Edit Proposal Service
==============================
Interprets natural-language PDF edit requests, resolves the authorized target PDF,
executes a real PDFModifier dry-run on a temporary file, and persists a PENDING
DocumentEditPlan without modifying S3 or creating any document version.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

from app.integrations.pdf_modifier import PDFIntegrationError, PDFModifierAdapter
from app.repositories.edit_plan_repository import EditPlanRepository
from app.repositories.file_repository import FileRepository
from app.schemas.ai import (
    AIAssistantAskResponse,
    ParsedEditInstruction,
    ProposedEditPlan,
    ReplacementPair,
)
from app.services.ai.gemini_service import gemini_service
from app.services.exceptions import ConflictError, ForbiddenError, ValidationError
from app.services.file_service import FileService
from app.services.storage_service import StorageService

logger = logging.getLogger(__name__)

EDIT_PLAN_TTL_MINUTES = 15


class DocumentEditProposalService:
    """Orchestrates conversational edit planning and read-only PDFModifier dry runs."""

    def __init__(
        self,
        file_service: Optional[FileService] = None,
        file_repo: Optional[FileRepository] = None,
        edit_plan_repo: Optional[EditPlanRepository] = None,
        storage_service: Optional[StorageService] = None,
        adapter: Optional[PDFModifierAdapter] = None,
    ) -> None:
        self.file_service = file_service or FileService()
        self.file_repo = file_repo or self.file_service.file_repo
        self.edit_plan_repo = edit_plan_repo or EditPlanRepository()
        self.storage_service = storage_service or StorageService()
        self.adapter = adapter or PDFModifierAdapter()

    async def _resolve_target_pdf(
        self,
        question: str,
        project_id: str,
        user_id: str,
        document_id: Optional[str],
    ):
        """
        Resolve and authorize the target uploaded PDF.
        Returns (file_model, clarification_message_or_none).
        """
        if document_id:
            file_model = await self.file_service._get_file_and_check_access(
                document_id, user_id
            )
            if str(file_model.projectId) != str(project_id):
                raise ForbiddenError("Document does not belong to the active project")
            if file_model.status != "UPLOADED":
                raise ConflictError("Only uploaded files can be edited")
            if file_model.contentType != "application/pdf":
                raise ValidationError("Only PDF files can be edited with PDF Modifier")
            return file_model, None

        project_files = await self.file_repo.list_project_files(project_id)
        pdf_files = [
            f
            for f in project_files
            if getattr(f, "status", None) == "UPLOADED"
            and getattr(f, "contentType", None) == "application/pdf"
        ]
        if not pdf_files:
            return None, (
                "I could not find any uploaded PDF documents in this project to edit. "
                "Please select or upload a PDF document first."
            )

        q_lower = question.lower()
        q_norm = re.sub(r"[^a-z0-9]+", " ", q_lower).strip()
        matched = []
        for f in pdf_files:
            candidates = [getattr(f, "name", "") or "", getattr(f, "originalName", "") or ""]
            for raw_name in candidates:
                stem = raw_name.rsplit(".", 1)[0].lower()
                stem_norm = re.sub(r"[^a-z0-9]+", " ", stem).strip()
                if raw_name and raw_name.lower() in q_lower:
                    matched.append(f)
                    break
                if stem_norm and len(stem_norm) >= 3 and stem_norm in q_norm:
                    matched.append(f)
                    break

        if len(matched) == 1:
            return matched[0], None

        if len(matched) > 1:
            names = ", ".join(f"'{f.name}'" for f in matched[:5])
            return None, (
                f"Multiple PDF documents match your request ({names}). "
                "Please open or specify the exact document you want to edit."
            )

        available = ", ".join(f"'{f.name}'" for f in pdf_files[:5])
        return None, (
            "Please select a PDF document or mention its filename so I know which file to edit. "
            f"Available uploaded PDFs: {available}."
        )

    @staticmethod
    def _clean_value_token(token: str) -> str:
        # Unwrap markdown links such as [abc@gmail.com](mailto:abc@gmail.com)
        cleaned = re.sub(
            r"\[([^\]]+)\]\((?:mailto:)?[^)]+\)",
            r"\1",
            token.strip(),
        )
        return cleaned.strip().strip("\"'")

    @classmethod
    def _try_parse_edit_deterministically(
        cls,
        question: str,
    ) -> Optional[ParsedEditInstruction]:
        """
        Deterministically extract explicit bracketed placeholder-to-value pairs
        for patterns like:
          "[A] [B] [C] instead of this put actual name like X, Y, Z"
        Returns None when the structure is not an unambiguous deterministic list.
        """
        clean_q = (question or "").strip()
        m = re.search(
            r"^(?P<lhs>.+?)\s+instead\s+of\s+(?:this|these|them)\s+"
            r"(?:put|use|set|write|insert)\s+"
            r"(?:(?:actual|the|new)\s+(?:names?|values?|details?|text)\s+(?:like|as|:)?\s*)?"
            r"(?P<rhs>.+)$",
            clean_q,
            re.IGNORECASE,
        )
        if not m:
            return None

        lhs = m.group("lhs")
        rhs = m.group("rhs").strip()
        placeholders = re.findall(r"\[[^\[\]]+\]", lhs)
        if not placeholders:
            return None

        raw_tokens = [cls._clean_value_token(t) for t in rhs.split(",")]
        tokens = [t for t in raw_tokens if t]
        if not tokens:
            return None

        if len(tokens) == len(placeholders):
            pairs = [
                ReplacementPair(old_text=ph, new_text=val)
                for ph, val in zip(placeholders, tokens)
            ]
            return ParsedEditInstruction(replacements=pairs)

        # Handle placeholders that themselves contain commas (e.g. "[City, Country]")
        # when the extra comma-separated tokens match the placeholder's internal parts.
        expected_parts = [len([p for p in ph.strip("[]").split(",") if p.strip()]) for ph in placeholders]
        if sum(expected_parts) == len(tokens):
            pairs: list[ReplacementPair] = []
            idx = 0
            for ph, part_count in zip(placeholders, expected_parts):
                chunk = ", ".join(tokens[idx : idx + part_count])
                pairs.append(ReplacementPair(old_text=ph, new_text=chunk))
                idx += part_count
            return ParsedEditInstruction(replacements=pairs)

        return ParsedEditInstruction(
            needs_clarification=True,
            clarification_message=(
                f"Found {len(placeholders)} placeholder(s) but {len(tokens)} replacement value(s). "
                "Please provide one replacement value per placeholder so I can match them unambiguously."
            ),
        )

    def _parse_edit_instruction_with_gemini(
        self,
        question: str,
        document_name: str,
    ) -> tuple[ParsedEditInstruction, str]:
        """Use Gemini structured output to extract exact replacement pairs and optional pages."""
        api_key = os.getenv("GEMINI_API_KEY")
        model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        if not api_key:
            return (
                ParsedEditInstruction(
                    needs_clarification=True,
                    clarification_message=(
                        "AI edit parsing is unavailable because GEMINI_API_KEY is not configured."
                    ),
                ),
                model_name,
            )

        prompt = (
            "You extract exact PDF text-replacement instructions from a user's message.\n"
            f"Target document name: {document_name}\n\n"
            "Rules:\n"
            "1. Extract ONLY explicit exact source text (`old_text`) and replacement text (`new_text`).\n"
            "2. Never invent or guess `old_text` or `new_text` values.\n"
            "3. Preserve exact spelling, casing, and brackets (e.g. `[Author Name 1]`).\n"
            "4. Support multiple replacement pairs if the user asks for multiple replacements.\n"
            "5. Extract 1-indexed `page_start` and `page_end` only if explicitly requested (for a single page N, set both to N).\n"
            "6. If the instruction is missing either the exact text to find or what to replace it with, set `needs_clarification=true` and explain concisely.\n\n"
            f"User message:\n{question}"
        )

        try:
            res = gemini_service.generate_structured(
                service="document_edit_proposal",
                operation="parse_edit_instruction",
                contents=prompt,
                response_schema=ParsedEditInstruction,
                model=model_name,
                fallback_models=(),
                temperature=0.0,
                timeout_ms=15000,
                api_key=api_key,
            )
            return res.parsed, res.model
        except Exception as exc:
            logger.warning("Failed to parse edit instruction with Gemini: %s", exc)
            return (
                ParsedEditInstruction(
                    needs_clarification=True,
                    clarification_message=(
                        "I could not parse the exact text replacement instruction. "
                        "Please specify the exact text to replace and the new text."
                    ),
                ),
                model_name,
            )

    @staticmethod
    def _build_validated_replacements(
        parsed: ParsedEditInstruction,
    ) -> tuple[dict[str, str], Optional[tuple[int, int]], Optional[str]]:
        if parsed.needs_clarification or not parsed.replacements:
            return (
                {},
                None,
                parsed.clarification_message
                or "Please specify the exact text to find and what to replace it with.",
            )

        replacements: dict[str, str] = {}
        for item in parsed.replacements:
            old_text = item.old_text
            if not old_text or not old_text.strip():
                return {}, None, "Each replacement must specify non-empty source text."
            if old_text in replacements:
                return {}, None, f"Duplicate target text '{old_text}' in replacement instruction."
            replacements[old_text] = item.new_text

        pages: Optional[tuple[int, int]] = None
        if parsed.page_start is not None or parsed.page_end is not None:
            start = parsed.page_start or parsed.page_end
            end = parsed.page_end or parsed.page_start
            if start is None or end is None or start < 1 or end < start:
                return {}, None, "Page range must use valid 1-indexed page numbers with start <= end."
            pages = (start, end)

        return replacements, pages, None

    async def create_edit_proposal(
        self,
        question: str,
        project_id: str,
        user,
        document_id: Optional[str] = None,
        pre_parsed_instruction: Optional[ParsedEditInstruction] = None,
        pre_parsed_model: Optional[str] = None,
        referenced_document: Optional[str] = None,
    ) -> AIAssistantAskResponse:
        """
        Resolve target PDF, parse structured replacement instruction, execute read-only
        PDFModifier dry-run in a temp directory, and persist a PENDING DocumentEditPlan.
        """
        project, membership = await self.file_service._get_project_and_check_access(
            project_id, user.id
        )
        self.file_service._check_upload_permission(membership)

        resolve_hint = f"{question} {referenced_document}" if referenced_document else question
        file_model, doc_clarification = await self._resolve_target_pdf(
            question=resolve_hint,
            project_id=project_id,
            user_id=user.id,
            document_id=document_id,
        )
        if doc_clarification or file_model is None:
            return AIAssistantAskResponse(
                intent="document_edit",
                document_id=document_id,
                answer=doc_clarification,
                metadata={"stage": "document_resolution", "plan_created": False},
            )

        if pre_parsed_instruction is not None:
            parsed = pre_parsed_instruction
            model_name = pre_parsed_model or "understanding_engine"
        else:
            deterministic = self._try_parse_edit_deterministically(question)
            if deterministic is not None:
                parsed, model_name = deterministic, "deterministic"
            else:
                parsed, model_name = await asyncio.to_thread(
                    self._parse_edit_instruction_with_gemini,
                    question,
                    file_model.name,
                )
        replacements, pages, validation_error = self._build_validated_replacements(parsed)
        if validation_error:
            return AIAssistantAskResponse(
                intent="document_edit",
                model=model_name,
                document_id=str(file_model.id),
                answer=validation_error,
                metadata={"stage": "instruction_validation", "plan_created": False},
            )

        with tempfile.TemporaryDirectory(
            prefix="pdf_proposal_",
            ignore_cleanup_errors=True,
        ) as tmpdir:
            input_path = Path(tmpdir) / "input.pdf"
            await self.storage_service.download_file_to_path(
                object_key=file_model.objectKey,
                destination_path=str(input_path),
            )
            try:
                dry_run = await asyncio.to_thread(
                    self.adapter.dry_run_replace_text,
                    input_path,
                    replacements,
                    False,
                    False,
                    pages,
                )
            except PDFIntegrationError as exc:
                raise ValidationError(exc.message) from exc

        if dry_run.replacements_made == 0:
            return AIAssistantAskResponse(
                intent="document_edit",
                model=model_name,
                document_id=str(file_model.id),
                answer=(
                    f"No matching text was found in '{file_model.name}' "
                    f"for {list(replacements.keys())}. No edit plan was created."
                ),
                metadata={
                    "stage": "dry_run",
                    "plan_created": False,
                    "expected_replacements": 0,
                    "affected_pages": [],
                    "warnings": dry_run.warnings,
                },
            )

        expires_at = datetime.now(timezone.utc) + timedelta(minutes=EDIT_PLAN_TTL_MINUTES)
        source_version = int(file_model.currentVersion)
        edit_payload = {
            "replacements": replacements,
            "use_regex": False,
            "whole_span": False,
            "pages": list(pages) if pages else None,
            "reprocess_ai": True,
        }

        plan_record = await self.edit_plan_repo.create_plan(
            user_id=str(user.id),
            organization_id=str(project.organizationId),
            project_id=str(project.id),
            file_id=str(file_model.id),
            source_version=source_version,
            edit_payload=edit_payload,
            expected_replacements=dry_run.replacements_made,
            expected_modified_pages=dry_run.affected_pages,
            expires_at=expires_at,
        )

        proposed = ProposedEditPlan(
            plan_id=str(plan_record.id),
            file_id=str(file_model.id),
            document_name=file_model.name,
            source_version=source_version,
            replacements=replacements,
            use_regex=False,
            whole_span=False,
            pages=pages,
            expected_replacements=dry_run.replacements_made,
            affected_pages=dry_run.affected_pages,
            warnings=dry_run.warnings,
            status="PENDING",
            expires_at=expires_at,
        )

        pages_label = (
            ", ".join(str(p) for p in dry_run.affected_pages)
            if dry_run.affected_pages
            else f"{dry_run.pages_modified_count} page(s)"
        )
        return AIAssistantAskResponse(
            intent="document_edit",
            model=model_name,
            document_id=str(file_model.id),
            answer=(
                f"Prepared edit plan for '{file_model.name}' (v{source_version}): "
                f"{dry_run.replacements_made} replacement(s) across page(s) {pages_label}. "
                "Confirm the proposed edit to apply and save a new version."
            ),
            proposed_edit=proposed,
            metadata={
                "stage": "proposal_ready",
                "plan_created": True,
                "plan_id": str(plan_record.id),
                "source_version": source_version,
            },
        )


document_edit_proposal_service = DocumentEditProposalService()
