"""
Completion Extraction Schemas
=============================
Strict Pydantic schemas for structured Gemini multi-field extraction and
conversational completion message responses.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.completion_session import CompletionSessionResponse


# ---------------------------------------------------------------------------
# Gemini Structured Output Schema
# ---------------------------------------------------------------------------


class ExtractedFieldCandidate(BaseModel):
    field_key: str
    value: str
    raw_evidence: str = Field(..., min_length=1)
    source_type: Literal["explicit", "inferred"] = "explicit"


class AmbiguousFieldCandidate(BaseModel):
    field_key: str
    reason: str


class CorrectionFieldCandidate(BaseModel):
    field_key: str
    proposed_value: str
    raw_evidence: str = Field(..., min_length=1)
    reason: str = ""


class GeminiFieldExtractionOutput(BaseModel):
    """Structured output returned by gemini_service.generate_structured."""

    extracted_values: list[ExtractedFieldCandidate] = Field(default_factory=list)
    ambiguous_fields: list[AmbiguousFieldCandidate] = Field(default_factory=list)
    corrections: list[CorrectionFieldCandidate] = Field(default_factory=list)
    unaddressed_field_keys: list[str] = Field(default_factory=list)
    message_summary: str = ""
    natural_reply: str = ""


# ---------------------------------------------------------------------------
# API Request & Response Contracts
# ---------------------------------------------------------------------------


MAX_TOTAL_CONTEXT_CHARS = 4000


class CompletionContextTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=2000)


class CompletionMessageRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    clientMessageId: Optional[str] = Field(default=None, max_length=128)
    conversationContext: list[CompletionContextTurn] = Field(
        default_factory=list,
        max_length=10,
    )

    @field_validator("conversationContext")
    @classmethod
    def validate_total_context_size(
        cls, turns: list[CompletionContextTurn]
    ) -> list[CompletionContextTurn]:
        total_chars = sum(len(t.content) for t in turns)
        if total_chars > MAX_TOTAL_CONTEXT_CHARS:
            raise ValueError(
                f"Total conversationContext length ({total_chars}) exceeds {MAX_TOTAL_CONTEXT_CHARS} characters"
            )
        return turns


class CompletionFieldUpdateOutcome(BaseModel):
    fieldKey: str
    value: Any
    changeType: Literal["extracted", "corrected"]
    sourceType: Literal["explicit", "inferred"] = "explicit"


class CompletionRejectedCandidate(BaseModel):
    fieldKey: str
    candidateValue: Any
    reason: str


class AmbiguousFieldResponse(BaseModel):
    fieldKey: str
    reason: str


class NextFieldQuestion(BaseModel):
    fieldKey: str
    label: str
    questionPrompt: str
    required: bool


class CompletionMessageResponse(BaseModel):
    session: CompletionSessionResponse
    messageSummary: str
    appliedUpdates: list[CompletionFieldUpdateOutcome] = Field(default_factory=list)
    rejectedCandidates: list[CompletionRejectedCandidate] = Field(default_factory=list)
    ambiguousFields: list[AmbiguousFieldResponse] = Field(default_factory=list)
    nextQuestion: Optional[NextFieldQuestion] = None
    assistantReply: Optional[str] = None
