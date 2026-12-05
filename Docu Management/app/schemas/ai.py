"""
AI Assistant Schemas
====================
Pydantic request/response models for the production AI Assistant endpoints.
"""

from typing import Any, Optional
from pydantic import BaseModel, Field


class AIAssistantAskRequest(BaseModel):
    question: str = Field(..., min_length=1, description="User question or summary request.")
    document_id: Optional[str] = Field(
        None,
        description="Optional active document ID to scope search or trigger full-document summary.",
    )
    top_k: int = Field(5, ge=1, le=20)
    search_mode: str = Field("hybrid", pattern="^(hybrid|vector|text)$")
    rerank: bool = True
    max_context_chars: int = Field(12000, ge=500, le=50000)
    stream: bool = Field(False, description="Stream RAG answer tokens via Server-Sent Events.")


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
    metadata: dict[str, Any] = Field(default_factory=dict)
