"""
Unified Understanding Engine
============================
Single-pass natural-language understanding combining deterministic fast paths
with a single structured Gemini fallback when context resolution or complex
instruction parsing is required.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, Field

from app.schemas.ai import ConversationTurn, ParsedEditInstruction, ReplacementPair
from app.services.ai.gemini_service import gemini_service
from app.services.document_edit_proposal_service import DocumentEditProposalService
from app.services.summarization.intent_router import _classify_intent_deterministically

logger = logging.getLogger(__name__)

FastPathOutcome = Literal["MATCH", "NO_MATCH", "AMBIGUOUS", "UNSUPPORTED"]
UnderstandingIntent = Literal[
    "rag",
    "document_summary",
    "document_edit",
    "clarification",
    "general_question",
]
ExecutionMode = Literal["read_only", "propose_edit", "clarify"]
DecisionSource = Literal["deterministic", "gemini", "context_resolution"]

_UNSUPPORTED_CAPABILITY_PATTERNS = [
    (
        re.compile(r"\b(?:edit|modify|replace|update|change)\b.+\b\.?docx\b", re.IGNORECASE),
        "DOCX editing is not supported yet. Currently only PDF text replacement is supported.",
    ),
    (
        re.compile(r"\bcompare\b.+\b(?:and|vs\.?|with)\b.+\b(?:document|file|pdf|docx)s?\b", re.IGNORECASE),
        "Multi-document comparison is not supported yet. Please ask about one document at a time.",
    ),
]

_FOLLOW_UP_CONTEXT_REGEX = re.compile(
    r"\b(?:make\s+it|shorter|longer|that\s+name|the\s+same\s+for|second\s+file|first\s+file|"
    r"what\s+about\s+(?:page|chapter|section)|instead\s+of\s+that|change\s+that)\b",
    re.IGNORECASE,
)


class _GeminiUnderstandingOutput(BaseModel):
    """Untrusted structured output returned by Gemini; never carries trusted IDs."""

    intent: UnderstandingIntent
    action: Optional[str] = None
    referenced_document: Optional[str] = None
    page_start: Optional[int] = Field(default=None, ge=1)
    page_end: Optional[int] = Field(default=None, ge=1)
    section_references: list[str] = Field(default_factory=list)
    replacements: list[ReplacementPair] = Field(default_factory=list)
    contextual_references: list[str] = Field(default_factory=list)
    resolved_query: Optional[str] = None
    missing_information: list[str] = Field(default_factory=list)
    ambiguity_reason: Optional[str] = None
    clarification_question: Optional[str] = None
    execution_mode: ExecutionMode = "read_only"
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class UnderstandingResult(BaseModel):
    """Validated unified understanding result consumed by AI orchestration."""

    intent: UnderstandingIntent
    action: Optional[str] = None
    referenced_document: Optional[str] = None
    page_start: Optional[int] = Field(default=None, ge=1)
    page_end: Optional[int] = Field(default=None, ge=1)
    section_references: list[str] = Field(default_factory=list)
    replacements: list[ReplacementPair] = Field(default_factory=list)
    contextual_references: list[str] = Field(default_factory=list)
    resolved_query: Optional[str] = None
    missing_information: list[str] = Field(default_factory=list)
    ambiguity_reason: Optional[str] = None
    clarification_question: Optional[str] = None
    execution_mode: ExecutionMode = "read_only"
    decision_source: DecisionSource = "deterministic"
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    model: Optional[str] = None

    def to_parsed_edit_instruction(self) -> ParsedEditInstruction:
        return ParsedEditInstruction(
            replacements=list(self.replacements),
            page_start=self.page_start,
            page_end=self.page_end,
            needs_clarification=(self.execution_mode == "clarify"),
            clarification_message=self.clarification_question,
        )


def _evaluate_deterministic_fast_path(
    *,
    question: str,
    document_id: str | None = None,
    history: Sequence[ConversationTurn | dict[str, str]] | None = None,
    active_document_name: str | None = None,
) -> tuple[FastPathOutcome, UnderstandingResult | None]:
    """
    Evaluate deterministic rules first to avoid unnecessary Gemini calls.
    Returns (outcome, UnderstandingResult | None).
    """
    clean_q = (question or "").strip()
    if not clean_q:
        return (
            "AMBIGUOUS",
            UnderstandingResult(
                intent="clarification",
                action="clarify_empty_input",
                execution_mode="clarify",
                clarification_question="Please enter a question, summary request, or PDF edit instruction.",
                decision_source="deterministic",
            ),
        )

    for pattern, unsupported_msg in _UNSUPPORTED_CAPABILITY_PATTERNS:
        if pattern.search(clean_q):
            return (
                "UNSUPPORTED",
                UnderstandingResult(
                    intent="clarification",
                    action="unsupported_capability",
                    execution_mode="clarify",
                    ambiguity_reason="unsupported_capability",
                    clarification_question=unsupported_msg,
                    decision_source="deterministic",
                ),
            )

    # Follow-up phrases with supplied session context need Gemini context resolution.
    has_follow_up_phrase = bool(_FOLLOW_UP_CONTEXT_REGEX.search(clean_q))
    if has_follow_up_phrase and history:
        return "NO_MATCH", None

    # Reuse existing deterministic intent rules (no duplicated regexes).
    det_intent, det_source, det_conf = _classify_intent_deterministically(clean_q)

    if det_intent == "document_summary":
        if not document_id or not str(document_id).strip():
            return (
                "AMBIGUOUS",
                UnderstandingResult(
                    intent="clarification",
                    action="select_document",
                    missing_information=["active_document"],
                    ambiguity_reason="Summary requested without an active document.",
                    clarification_question="Please select a document first so I can summarize it.",
                    execution_mode="clarify",
                    decision_source="deterministic",
                    confidence=det_conf,
                ),
            )
        return (
            "MATCH",
            UnderstandingResult(
                intent="document_summary",
                action="summarize_document",
                referenced_document=active_document_name,
                execution_mode="read_only",
                decision_source="deterministic",
                confidence=det_conf,
            ),
        )

    if det_intent == "document_edit":
        parsed_multi = DocumentEditProposalService._try_parse_edit_deterministically(clean_q)
        if parsed_multi is not None:
            if parsed_multi.needs_clarification:
                return (
                    "AMBIGUOUS",
                    UnderstandingResult(
                        intent="clarification",
                        action="clarify_edit_pairs",
                        referenced_document=active_document_name,
                        ambiguity_reason="mismatched_placeholder_count",
                        clarification_question=parsed_multi.clarification_message,
                        execution_mode="clarify",
                        decision_source="deterministic",
                        confidence=det_conf,
                    ),
                )
            return (
                "MATCH",
                UnderstandingResult(
                    intent="document_edit",
                    action="replace_text",
                    referenced_document=active_document_name,
                    page_start=parsed_multi.page_start,
                    page_end=parsed_multi.page_end,
                    replacements=list(parsed_multi.replacements),
                    execution_mode="propose_edit",
                    decision_source="deterministic",
                    confidence=det_conf,
                ),
            )
        # Edit command needs Gemini to extract exact old/new pairs in one call.
        return "NO_MATCH", None

    if det_intent == "rag":
        if has_follow_up_phrase and not document_id:
            return "NO_MATCH", None
        return (
            "MATCH",
            UnderstandingResult(
                intent="rag",
                action="answer_question",
                referenced_document=active_document_name,
                execution_mode="read_only",
                decision_source="deterministic",
                confidence=det_conf,
            ),
        )

    return "NO_MATCH", None


def _understand_with_gemini(
    *,
    question: str,
    document_id: str | None = None,
    active_document_name: str | None = None,
    history: Sequence[ConversationTurn | dict[str, str]] | None = None,
    pending_plan_summary: dict[str, Any] | None = None,
) -> UnderstandingResult:
    """Single structured Gemini understanding call combining intent, context, and edit extraction."""
    api_key = os.getenv("GEMINI_API_KEY")
    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    if not api_key:
        return UnderstandingResult(
            intent="rag",
            action="answer_question",
            referenced_document=active_document_name,
            execution_mode="read_only",
            decision_source="deterministic",
        )

    history_lines = []
    for item in (history or [])[-6:]:
        if isinstance(item, dict):
            raw_role = str(item.get("role", "")).strip().lower()
            raw_content = item.get("content", "")
        else:
            raw_role = str(getattr(item, "role", "")).strip().lower()
            raw_content = getattr(item, "content", "")
        if raw_role not in ("user", "assistant"):
            continue
        content = str(raw_content).strip()[:400]
        if content:
            history_lines.append(f"{raw_role.upper()}: {content}")
    history_block = "\n".join(history_lines) if history_lines else "None"

    pending_block = (
        f"Pending edit plan on '{pending_plan_summary.get('document_name', '')}' "
        f"(replacements={pending_plan_summary.get('replacements')})"
        if pending_plan_summary
        else "None"
    )

    prompt = (
        "You are the Unified Understanding Engine for Docu Management.\n"
        "Analyze the user's message and return a structured JSON object.\n\n"
        "Supported intents:\n"
        "- rag: answer a question about document content or a specific section/page.\n"
        "- document_summary: summarize the ENTIRE active document.\n"
        "- document_edit: propose exact text replacement(s) in a PDF.\n"
        "- clarification: the request is ambiguous, missing required details, or unsupported.\n"
        "- general_question: general non-document question (note: only document-grounded Q&A is supported).\n\n"
        "Rules:\n"
        "1. Never invent source text (`old_text`) or replacement text (`new_text`).\n"
        "2. For `document_edit`, extract exact `replacements` pairs and optional `page_start`/`page_end`.\n"
        "3. If a follow-up (e.g., 'Make it shorter', 'What about page 5?', 'Change that name to John') "
        "references recent history or a pending plan, resolve it into `resolved_query` or `replacements`.\n"
        "4. Never output internal database IDs; use `referenced_document` only for filenames/titles.\n"
        "5. If critical info is missing or ambiguous, set `execution_mode='clarify'` and provide `clarification_question`.\n\n"
        f"Active document selected: {bool(document_id)} ({active_document_name or 'none'})\n"
        f"Pending edit plan: {pending_block}\n"
        f"Recent session history:\n{history_block}\n\n"
        f"Current user message:\n{question}"
    )

    try:
        res = gemini_service.generate_structured(
            service="understanding_engine",
            operation="understand_request",
            contents=prompt,
            response_schema=_GeminiUnderstandingOutput,
            model=model_name,
            fallback_models=("gemini-2.5-flash", "gemini-2.0-flash"),
            temperature=0.0,
            max_output_tokens=500,
            timeout_ms=15000,
            api_key=api_key,
        )
        raw: _GeminiUnderstandingOutput = res.parsed

        # Treat model-generated values as untrusted: enforce safe defaults & modes.
        intent = raw.intent
        execution_mode = raw.execution_mode
        clarification_question = raw.clarification_question

        if intent == "general_question":
            intent = "clarification"
            execution_mode = "clarify"
            clarification_question = (
                clarification_question
                or "I am a document-grounded assistant. Please select or ask about a project document."
            )
        elif intent == "document_summary" and not document_id:
            intent = "clarification"
            execution_mode = "clarify"
            clarification_question = (
                clarification_question
                or "Please select a document first so I can summarize it."
            )
        elif intent == "document_edit":
            execution_mode = "propose_edit" if raw.replacements else "clarify"
            if execution_mode == "clarify" and not clarification_question:
                clarification_question = (
                    "Please specify the exact text to replace and the new replacement text."
                )
        elif intent == "clarification":
            execution_mode = "clarify"
        else:
            execution_mode = "read_only"

        decision_source: DecisionSource = (
            "context_resolution"
            if (history and (raw.contextual_references or raw.resolved_query))
            else "gemini"
        )

        return UnderstandingResult(
            intent=intent,
            action=raw.action,
            referenced_document=raw.referenced_document or active_document_name,
            page_start=raw.page_start,
            page_end=raw.page_end,
            section_references=list(raw.section_references),
            replacements=list(raw.replacements),
            contextual_references=list(raw.contextual_references),
            resolved_query=raw.resolved_query,
            missing_information=list(raw.missing_information),
            ambiguity_reason=raw.ambiguity_reason,
            clarification_question=clarification_question,
            execution_mode=execution_mode,
            decision_source=decision_source,
            confidence=raw.confidence,
            model=res.model,
        )
    except Exception as exc:
        logger.warning("Gemini understanding failed; defaulting safely to rag: %s", exc)
        return UnderstandingResult(
            intent="rag",
            action="answer_question",
            referenced_document=active_document_name,
            execution_mode="read_only",
            decision_source="deterministic",
        )


def understand_request(
    *,
    question: str,
    document_id: str | None = None,
    active_document_name: str | None = None,
    history: Sequence[ConversationTurn | dict[str, str]] | None = None,
    pending_plan_summary: dict[str, Any] | None = None,
) -> UnderstandingResult:
    """
    Run deterministic fast-path understanding first; invoke Gemini once only
    when deterministic resolution returns NO_MATCH.
    """
    outcome, fast_result = _evaluate_deterministic_fast_path(
        question=question,
        document_id=document_id,
        history=history,
        active_document_name=active_document_name,
    )
    if outcome in ("MATCH", "AMBIGUOUS", "UNSUPPORTED") and fast_result is not None:
        logger.info(
            "understanding_fast_path outcome=%s intent=%s mode=%s",
            outcome,
            fast_result.intent,
            fast_result.execution_mode,
        )
        return fast_result

    return _understand_with_gemini(
        question=question,
        document_id=document_id,
        active_document_name=active_document_name,
        history=history,
        pending_plan_summary=pending_plan_summary,
    )

