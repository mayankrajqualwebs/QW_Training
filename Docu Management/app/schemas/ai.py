"""
AI Assistant Schemas
====================
Pydantic request/response models for the production AI Assistant endpoints.
"""

from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class ReplacementPair(BaseModel):
    old_text: str = Field(..., min_length=1, description="Exact source text to replace.")
    new_text: str = Field(..., description="Replacement text.")


class ParsedEditInstruction(BaseModel):
    """Structured output returned by Gemini for natural-language PDF edit interpretation."""

    replacements: list[ReplacementPair] = Field(default_factory=list)
    page_start: Optional[int] = Field(default=None, ge=1)
    page_end: Optional[int] = Field(default=None, ge=1)
    needs_clarification: bool = False
    clarification_message: Optional[str] = None


class ProposedEditPlan(BaseModel):
    """Read-only edit proposal returned by the chatbot (no permanent writes yet)."""

    plan_id: str
    file_id: str
    document_name: str
    source_version: int
    replacements: dict[str, str]
    use_regex: bool = False
    whole_span: bool = False
    pages: Optional[tuple[int, int]] = None
    expected_replacements: int
    affected_pages: list[int] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    status: str = "PENDING"
    expires_at: datetime


class ConversationTurn(BaseModel):
    """Validated conversation turn for transient follow-up context."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=2000)


class AIAssistantAskRequest(BaseModel):
    question: str = Field(..., min_length=1, description="User question or summary/edit request.")
    document_id: Optional[str] = Field(
        None,
        description="Optional active document ID to scope search, summary, or edit planning.",
    )
    top_k: int = Field(5, ge=1, le=20)
    search_mode: str = Field("hybrid", pattern="^(hybrid|vector|text)$")
    rerank: bool = True
    max_context_chars: int = Field(12000, ge=500, le=50000)
    stream: bool = Field(False, description="Stream RAG answer tokens via Server-Sent Events.")
    history: list[ConversationTurn] = Field(
        default_factory=list,
        max_length=20,
        description="Optional recent session turns for follow-up context resolution.",
    )
    pending_plan_id: Optional[str] = Field(
        default=None,
        description="Optional active pending edit plan ID from current session.",
    )
    conversation_id: Optional[str] = Field(
        default=None,
        description="Optional persistent conversation ID for server-side history and context.",
    )


class AIAssistantAskResponse(BaseModel):
    intent: str
    model: Optional[str] = None
    # RAG fields
    answer: Optional[str] = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    # Summary fields
    document_id: Optional[str] = None
    summary: Optional[str] = None
    summary_type: Optional[str] = None
    cached: Optional[bool] = None
    source_chunks: Optional[int] = None
    # Edit proposal fields
    proposed_edit: Optional[ProposedEditPlan] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentEditPlanActionRequest(BaseModel):
    """Strictly accepts only plan_id for confirmation or cancellation."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str = Field(..., min_length=1, description="Server-issued DocumentEditPlan ID.")


class DocumentEditCancelResponse(BaseModel):
    """Response returned when a PENDING edit plan is cancelled."""

    plan_id: str
    status: str
    file_id: str
    source_version: int
    message: str


class ConversationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, max_length=120)
    active_document_id: Optional[str] = None


class ConversationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, max_length=120)
    active_document_id: Optional[str] = None


class ConversationSummaryResponse(BaseModel):
    id: str
    project_id: str
    organization_id: str
    active_document_id: Optional[str] = None
    active_document_name: Optional[str] = None
    title: str
    rolling_summary: Optional[str] = None
    context_state: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ChatMessageResponse(BaseModel):
    id: str
    conversation_id: str
    role: str
    content: str
    intent: Optional[str] = None
    document_id: Optional[str] = None
    edit_plan_id: Optional[str] = None
    proposed_edit: Optional[ProposedEditPlan] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    conversation: ConversationSummaryResponse
    messages: list[ChatMessageResponse] = Field(default_factory=list)
    total_messages: int = 0


class ConversationMessageSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000, description="User question or summary/edit request.")
    document_id: Optional[str] = None
    top_k: int = Field(5, ge=1, le=20)
    search_mode: str = Field("hybrid", pattern="^(hybrid|vector|text)$")
    rerank: bool = True
    max_context_chars: int = Field(12000, ge=500, le=50000)
    pending_plan_id: Optional[str] = None


class ConversationMessageSendResponse(BaseModel):
    conversation_id: str
    user_message: ChatMessageResponse
    assistant_message: ChatMessageResponse
    response: AIAssistantAskResponse
