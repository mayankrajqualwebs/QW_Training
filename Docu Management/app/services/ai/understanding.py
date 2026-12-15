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
FollowUpType = Literal[
    "new_request",
    "refine_answer",
    "refine_summary",
    "document_edit_follow_up",
    "repeat_edit",
    "section_reference",
    "document_reference",
    "version_query",
    "clarification",
]
VersionReferenceKind = Literal["current", "previous", "explicit"]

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
    r"what\s+about\s+(?:page|chapter|section)|instead\s+of\s+that|change\s+that|"
    r"that\s+document|that\s+file|previous\s+section|that\s+section|"
    r"his\s+name|her\s+name|their\s+name|previous\s+version|current\s+version|"
    r"apply\s+the\s+same|same\s+change|repeat\s+(?:that|the)\s+edit|do\s+the\s+same\s+thing)\b",
    re.IGNORECASE,
)

_REPEAT_EDIT_REGEX = re.compile(
    r"\b(?:apply\s+(?:the\s+)?same\s+(?:change|edit|replacement)|repeat\s+(?:that|the)\s+(?:edit|change)|"
    r"do\s+the\s+same\s+(?:replacement|thing))\b",
    re.IGNORECASE,
)
_PREVIOUS_VERSION_REGEX = re.compile(r"\b(?:previous|prior|earlier|last)\s+version\b", re.IGNORECASE)
_CURRENT_VERSION_REGEX = re.compile(r"\b(?:current|latest)\s+version\b", re.IGNORECASE)
_EXPLICIT_VERSION_REGEX = re.compile(r"\bversion\s+(\d+)\b", re.IGNORECASE)
_SUMMARY_REFINEMENT_REGEX = re.compile(
    r"\b(?:make\s+(?:the\s+)?summary\s+(?:shorter|longer|concise|brief|detailed)|"
    r"expand\s+(?:the\s+)?summary|show\s+only\s+important\s+points|"
    r"explain\s+(?:the\s+)?key\s+takeaways|key\s+takeaways\s+only)\b",
    re.IGNORECASE,
)
_ANSWER_REFINEMENT_REGEX = re.compile(
    r"\b(?:explain\s+that\s+more\s+simply|simplify\s+(?:that|your\s+answer)|"
    r"make\s+(?:your\s+)?previous\s+answer\s+(?:shorter|longer|simpler)|"
    r"give\s+me\s+more\s+detail|elaborate\s+on\s+that|"
    r"explain\s+the\s+(?:first|second|third|last)\s+point)\b",
    re.IGNORECASE,
)
_GENERIC_SHORTEN_REGEX = re.compile(
    r"\b(?:make\s+it\s+(?:shorter|longer|simpler|brief))\b",
    re.IGNORECASE,
)


class ReferenceResolutionItem(BaseModel):
    reference: str
    resolved_to: str


class TargetVersionReference(BaseModel):
    kind: VersionReferenceKind
    version_number: Optional[int] = Field(default=None, ge=1)


def _sanitize_context_state(context_state: dict[str, Any] | None) -> dict[str, Any]:
    """
    Validate and bound untrusted persisted contextState before reading or
    formatting it into prompts. Strips internal DB IDs.
    """
    if not isinstance(context_state, dict):
        return {}

    def _clean_str(val: Any, max_len: int = 200) -> str | None:
        if not isinstance(val, str):
            return None
        s = " ".join(val.strip().split())
        return s[:max_len] if s else None

    def _clean_str_list(val: Any, max_items: int = 10, max_len: int = 100) -> list[str]:
        if not isinstance(val, list):
            return []
        out: list[str] = []
        for item in val[:max_items]:
            s = _clean_str(item, max_len)
            if s and s not in out:
                out.append(s)
        return out

    def _clean_replacements(val: Any, max_items: int = 10) -> dict[str, str]:
        if not isinstance(val, dict):
            return {}
        out: dict[str, str] = {}
        for k, v in list(val.items())[:max_items]:
            if isinstance(k, str) and isinstance(v, str) and k.strip():
                out[k[:200]] = v[:200]
        return out

    sanitized: dict[str, Any] = {}
    if doc_name := _clean_str(context_state.get("active_document_name"), 200):
        sanitized["active_document_name"] = doc_name
    if last_ref := _clean_str(context_state.get("last_referenced_document"), 200):
        sanitized["last_referenced_document"] = last_ref
    if last_intent := _clean_str(context_state.get("last_intent"), 40):
        sanitized["last_intent"] = last_intent
    if last_fu := _clean_str(context_state.get("last_follow_up_type"), 40):
        sanitized["last_follow_up_type"] = last_fu
    if last_edit_status := _clean_str(context_state.get("last_edit_status"), 40):
        sanitized["last_edit_status"] = last_edit_status

    entities = _clean_str_list(context_state.get("last_entities"), max_items=10, max_len=80)
    if entities:
        sanitized["last_entities"] = entities

    sections = _clean_str_list(context_state.get("section_references"), max_items=5, max_len=120)
    if sections:
        sanitized["section_references"] = sections

    page_refs = context_state.get("page_references")
    if isinstance(page_refs, dict):
        ps = page_refs.get("page_start")
        pe = page_refs.get("page_end")
        if isinstance(ps, int) and ps >= 1 or isinstance(pe, int) and pe >= 1:
            sanitized["page_references"] = {
                "page_start": ps if isinstance(ps, int) and ps >= 1 else None,
                "page_end": pe if isinstance(pe, int) and pe >= 1 else None,
            }

    proposed = _clean_replacements(context_state.get("last_proposed_replacements"))
    if proposed:
        sanitized["last_proposed_replacements"] = proposed

    executed = _clean_replacements(context_state.get("last_executed_replacements"))
    if executed:
        sanitized["last_executed_replacements"] = executed

    ver = context_state.get("last_version_number")
    if isinstance(ver, int) and ver >= 1:
        sanitized["last_version_number"] = ver

    return sanitized


class _GeminiUnderstandingOutput(BaseModel):
    """Untrusted structured output returned by Gemini; never carries trusted IDs."""

    intent: UnderstandingIntent
    action: Optional[str] = None
    follow_up_type: FollowUpType = "new_request"
    referenced_document: Optional[str] = None
    target_document_reference: Optional[str] = None
    target_version_reference: Optional[TargetVersionReference] = None
    page_start: Optional[int] = Field(default=None, ge=1)
    page_end: Optional[int] = Field(default=None, ge=1)
    section_references: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    replacements: list[ReplacementPair] = Field(default_factory=list)
    contextual_references: list[str] = Field(default_factory=list)
    reference_resolutions: list[ReferenceResolutionItem] = Field(default_factory=list)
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
    follow_up_type: FollowUpType = "new_request"
    referenced_document: Optional[str] = None
    target_document_reference: Optional[str] = None
    target_version_reference: Optional[TargetVersionReference] = None
    page_start: Optional[int] = Field(default=None, ge=1)
    page_end: Optional[int] = Field(default=None, ge=1)
    section_references: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    replacements: list[ReplacementPair] = Field(default_factory=list)
    contextual_references: list[str] = Field(default_factory=list)
    reference_resolution: dict[str, str] = Field(default_factory=dict)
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


def _extract_version_reference(
    clean_q: str,
    current_version: int | None = None,
) -> tuple[TargetVersionReference | None, str | None]:
    """
    Identify version reference from query and validate availability against current_version.
    Returns (TargetVersionReference | None, clarification_error | None).
    """
    if _PREVIOUS_VERSION_REGEX.search(clean_q):
        if current_version is not None and current_version <= 1:
            return (
                TargetVersionReference(kind="previous", version_number=None),
                f"There is no previous version available; this document is currently at Version {current_version}.",
            )
        prev_num = (current_version - 1) if current_version and current_version > 1 else None
        return TargetVersionReference(kind="previous", version_number=prev_num), None

    if _CURRENT_VERSION_REGEX.search(clean_q):
        return TargetVersionReference(kind="current", version_number=current_version), None

    m = _EXPLICIT_VERSION_REGEX.search(clean_q)
    if m:
        ver_num = int(m.group(1))
        if ver_num < 1 or (current_version is not None and ver_num > current_version):
            return (
                TargetVersionReference(kind="explicit", version_number=ver_num),
                f"Version {ver_num} is not available for this document (current version is {current_version}).",
            )
        return TargetVersionReference(kind="explicit", version_number=ver_num), None

    return None, None


def _evaluate_deterministic_fast_path(
    *,
    question: str,
    document_id: str | None = None,
    history: Sequence[ConversationTurn | dict[str, str]] | None = None,
    active_document_name: str | None = None,
    context_state: dict[str, Any] | None = None,
    current_version: int | None = None,
    pending_plan_summary: dict[str, Any] | None = None,
) -> tuple[FastPathOutcome, UnderstandingResult | None]:
    """
    Evaluate deterministic rules first to avoid unnecessary Gemini calls.
    Returns (outcome, UnderstandingResult | None).
    """
    safe_ctx = _sanitize_context_state(context_state)
    clean_q = (question or "").strip()
    if not clean_q:
        return (
            "AMBIGUOUS",
            UnderstandingResult(
                intent="clarification",
                action="clarify_empty_input",
                follow_up_type="clarification",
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
                    follow_up_type="clarification",
                    execution_mode="clarify",
                    ambiguity_reason="unsupported_capability",
                    clarification_question=unsupported_msg,
                    decision_source="deterministic",
                ),
            )

    # Check explicit/previous/current version references and validate availability
    ver_ref, ver_err = _extract_version_reference(clean_q, current_version=current_version)
    if ver_err:
        return (
            "AMBIGUOUS",
            UnderstandingResult(
                intent="clarification",
                action="clarify_unavailable_version",
                follow_up_type="version_query",
                target_document_reference=active_document_name,
                target_version_reference=ver_ref,
                execution_mode="clarify",
                ambiguity_reason="unavailable_version",
                clarification_question=ver_err,
                decision_source="deterministic",
            ),
        )

    # Deterministic repeat-edit resolution:
    # - PENDING: clarify/resolve existing pending proposal; do not silently create another.
    # - EXECUTED: reuse last_executed_replacements to create a NEW proposal (confirmation still mandatory).
    # - CANCELLED / EXPIRED / FAILED: do not reuse old replacements; ask user to restate/confirm.
    # - None: ask which change the user means.
    if _REPEAT_EDIT_REGEX.search(clean_q):
        last_edit_status = str(safe_ctx.get("last_edit_status") or "").upper()
        if pending_plan_summary is not None or last_edit_status in ("PENDING", "PROPOSED"):
            pending_doc = (
                (pending_plan_summary or {}).get("document_name")
                or safe_ctx.get("last_referenced_document")
                or active_document_name
                or "the active document"
            )
            return (
                "AMBIGUOUS",
                UnderstandingResult(
                    intent="clarification",
                    action="clarify_pending_edit",
                    follow_up_type="repeat_edit",
                    target_document_reference=pending_doc,
                    execution_mode="clarify",
                    ambiguity_reason="pending_edit_exists",
                    clarification_question=(
                        f"You already have a pending edit proposal on '{pending_doc}'. "
                        "Please confirm or cancel it before creating another edit."
                    ),
                    decision_source="context_resolution",
                ),
            )

        if last_edit_status in ("CANCELLED", "EXPIRED", "FAILED"):
            return (
                "AMBIGUOUS",
                UnderstandingResult(
                    intent="clarification",
                    action="clarify_non_executed_repeat_edit",
                    follow_up_type="repeat_edit",
                    execution_mode="clarify",
                    ambiguity_reason="prior_edit_not_executed",
                    clarification_question=(
                        f"Your previous edit proposal was {last_edit_status.lower()}, so I did not "
                        "automatically reuse it. Please restate the exact text replacement you want to apply."
                    ),
                    decision_source="context_resolution",
                ),
            )

        executed_replacements = safe_ctx.get("last_executed_replacements")
        if last_edit_status == "EXECUTED" and executed_replacements:
            target_doc = active_document_name or safe_ctx.get("last_referenced_document")
            return (
                "MATCH",
                UnderstandingResult(
                    intent="document_edit",
                    action="propose_repeat_edit",
                    follow_up_type="repeat_edit",
                    referenced_document=target_doc,
                    target_document_reference=target_doc,
                    replacements=[
                        ReplacementPair(old_text=k, new_text=v)
                        for k, v in executed_replacements.items()
                    ],
                    contextual_references=["repeat_edit"],
                    reference_resolution={"same change": f"{len(executed_replacements)} replacement(s)"},
                    execution_mode="propose_edit",
                    decision_source="context_resolution",
                ),
            )

        return (
            "AMBIGUOUS",
            UnderstandingResult(
                intent="clarification",
                action="clarify_repeat_edit",
                follow_up_type="repeat_edit",
                execution_mode="clarify",
                ambiguity_reason="no_prior_edit",
                clarification_question=(
                    "Which change would you like me to apply? Please specify the exact text "
                    "to replace and the new replacement text."
                ),
                decision_source="context_resolution",
            ),
        )

    # Deterministic summary refinement (never returns unrefined cached full summary)
    is_summary_refine = bool(_SUMMARY_REFINEMENT_REGEX.search(clean_q)) or (
        bool(_GENERIC_SHORTEN_REGEX.search(clean_q))
        and safe_ctx.get("last_intent") == "document_summary"
    )
    if is_summary_refine:
        if not document_id or not str(document_id).strip():
            return (
                "AMBIGUOUS",
                UnderstandingResult(
                    intent="clarification",
                    action="clarify_missing_document_for_summary",
                    follow_up_type="refine_summary",
                    execution_mode="clarify",
                    ambiguity_reason="missing_document_id",
                    clarification_question="Please select a document first so I can refine its summary.",
                    decision_source="context_resolution",
                ),
            )
        return (
            "MATCH",
            UnderstandingResult(
                intent="document_summary",
                action="refine_summary",
                follow_up_type="refine_summary",
                referenced_document=active_document_name or safe_ctx.get("last_referenced_document"),
                target_document_reference=active_document_name or safe_ctx.get("last_referenced_document"),
                resolved_query=clean_q,
                execution_mode="read_only",
                decision_source="context_resolution",
            ),
        )

    # Deterministic answer refinement using previous assistant message (avoids unnecessary RAG)
    is_answer_refine = bool(_ANSWER_REFINEMENT_REGEX.search(clean_q)) or (
        bool(_GENERIC_SHORTEN_REGEX.search(clean_q))
        and safe_ctx.get("last_intent") != "document_summary"
    )
    if is_answer_refine:
        has_prev_assistant = any(
            (item.get("role") if isinstance(item, dict) else getattr(item, "role", "")) == "assistant"
            and not str(
                (item.get("content") if isinstance(item, dict) else getattr(item, "content", "")) or ""
            )
            .strip()
            .startswith("[Earlier conversation summary")
            for item in (history or [])
        )
        if not has_prev_assistant:
            return (
                "AMBIGUOUS",
                UnderstandingResult(
                    intent="clarification",
                    action="clarify_missing_previous_answer",
                    follow_up_type="refine_answer",
                    execution_mode="clarify",
                    ambiguity_reason="no_previous_answer",
                    clarification_question="There is no previous answer in this session to refine. Please ask a question first.",
                    decision_source="context_resolution",
                ),
            )
        return (
            "MATCH",
            UnderstandingResult(
                intent="rag",
                action="refine_answer",
                follow_up_type="refine_answer",
                referenced_document=active_document_name or safe_ctx.get("last_referenced_document"),
                target_document_reference=active_document_name or safe_ctx.get("last_referenced_document"),
                resolved_query=clean_q,
                execution_mode="read_only",
                decision_source="context_resolution",
            ),
        )

    # Follow-up phrases with supplied session history or structured context need Gemini context resolution.
    has_follow_up_phrase = bool(_FOLLOW_UP_CONTEXT_REGEX.search(clean_q))
    if has_follow_up_phrase and (history or safe_ctx):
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
    context_state: dict[str, Any] | None = None,
    current_version: int | None = None,
) -> UnderstandingResult:
    """Single structured Gemini understanding call combining intent, context, and edit extraction."""
    safe_ctx = _sanitize_context_state(context_state)
    api_key = os.getenv("GEMINI_API_KEY")
    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    if not api_key:
        return UnderstandingResult(
            intent="rag",
            action="answer_question",
            referenced_document=active_document_name or safe_ctx.get("last_referenced_document"),
            target_document_reference=active_document_name or safe_ctx.get("last_referenced_document"),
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

    ctx_lines = []
    if safe_ctx.get("last_referenced_document"):
        ctx_lines.append(f"- last_referenced_document: {safe_ctx['last_referenced_document']}")
    if safe_ctx.get("last_intent"):
        ctx_lines.append(f"- last_intent: {safe_ctx['last_intent']}")
    if safe_ctx.get("section_references"):
        ctx_lines.append(f"- section_references: {safe_ctx['section_references']}")
    if safe_ctx.get("page_references"):
        ctx_lines.append(f"- page_references: {safe_ctx['page_references']}")
    if safe_ctx.get("last_entities"):
        ctx_lines.append(f"- last_entities: {safe_ctx['last_entities']}")
    if safe_ctx.get("last_edit_status"):
        ctx_lines.append(f"- last_edit_status: {safe_ctx['last_edit_status']}")
    if safe_ctx.get("last_proposed_replacements"):
        ctx_lines.append(f"- last_proposed_replacements: {safe_ctx['last_proposed_replacements']}")
    if safe_ctx.get("last_executed_replacements"):
        ctx_lines.append(f"- last_executed_replacements: {safe_ctx['last_executed_replacements']}")
    ctx_block = "\n".join(ctx_lines) if ctx_lines else "None"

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
        "3. Resolve follow-up references ('it', 'that document', 'previous section', 'his/her name', 'make it shorter', "
        "'apply the same change', 'previous version') using structured context and recent history into "
        "`resolved_query`, `reference_resolutions`, `target_document_reference`, `target_version_reference`, `entities`, and `follow_up_type`.\n"
        "4. Never output internal database IDs; use `referenced_document` and `target_document_reference` only for filenames/titles.\n"
        "5. If critical info is missing or ambiguous, set `execution_mode='clarify'` and provide `clarification_question`.\n\n"
        f"Active document selected: {bool(document_id)} ({active_document_name or 'none'}), current_version={current_version}\n"
        f"Structured conversation context (untrusted):\n{ctx_block}\n"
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
            if ((history or safe_ctx) and (raw.contextual_references or raw.resolved_query or raw.reference_resolutions))
            else "gemini"
        )

        ref_map = {
            item.reference: item.resolved_to
            for item in (raw.reference_resolutions or [])[:10]
            if item.reference and item.resolved_to
        }
        target_doc_ref = (
            raw.target_document_reference
            or raw.referenced_document
            or active_document_name
            or safe_ctx.get("last_referenced_document")
        )

        return UnderstandingResult(
            intent=intent,
            action=raw.action,
            follow_up_type=raw.follow_up_type,
            referenced_document=raw.referenced_document or target_doc_ref,
            target_document_reference=target_doc_ref,
            target_version_reference=raw.target_version_reference,
            page_start=raw.page_start,
            page_end=raw.page_end,
            section_references=list(raw.section_references)[:5],
            entities=[e.strip()[:80] for e in (raw.entities or [])[:10] if e and e.strip()],
            replacements=list(raw.replacements),
            contextual_references=list(raw.contextual_references),
            reference_resolution=ref_map,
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
    context_state: dict[str, Any] | None = None,
    current_version: int | None = None,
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
        context_state=context_state,
        current_version=current_version,
        pending_plan_summary=pending_plan_summary,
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
        context_state=context_state,
        current_version=current_version,
    )

