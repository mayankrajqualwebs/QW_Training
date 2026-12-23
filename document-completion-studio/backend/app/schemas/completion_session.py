"""
Completion Session Schemas
==========================
Pydantic v2 request/response contracts for Phase 2 Document Completion Engine
session management and deterministic field validation.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.schemas.template import TemplateFieldType


class CompletionSessionStatus(str, Enum):
    IN_PROGRESS = "IN_PROGRESS"
    READY = "READY"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class CompletionValueStatus(str, Enum):
    MISSING = "MISSING"
    VALID = "VALID"
    INVALID = "INVALID"


class CompletionValueSource(str, Enum):
    USER = "USER"
    DEFAULT = "DEFAULT"
    AI_EXTRACTED = "AI_EXTRACTED"
    AI_INFERRED = "AI_INFERRED"


class CompletionSessionCreateRequest(BaseModel):
    templateId: str = Field(..., min_length=1)


class CompletionAnswerItem(BaseModel):
    fieldKey: str = Field(..., min_length=1, max_length=64)
    value: Any = None


class CompletionAnswersSubmitRequest(BaseModel):
    answers: list[CompletionAnswerItem] = Field(..., min_length=1)


class CompletionValidationErrorItem(BaseModel):
    fieldKey: str
    error: str


class CompletionFieldStateResponse(BaseModel):
    fieldId: str
    fieldKey: str
    label: str
    fieldType: TemplateFieldType
    required: bool
    orderIndex: int
    questionPrompt: str
    value: Any = None
    status: CompletionValueStatus
    validationError: Optional[str] = None
    source: CompletionValueSource
    version: int = 1
    updatedAt: datetime


class CompletionMissingFieldsResponse(BaseModel):
    sessionId: str
    status: CompletionSessionStatus
    isComplete: bool
    missingRequiredFields: list[str]
    validationErrors: list[CompletionValidationErrorItem]


class CompletionSessionResponse(BaseModel):
    id: str
    organizationId: str
    projectId: str
    templateId: str
    templateVersionId: str
    templateVersionNumber: int
    userId: str
    status: CompletionSessionStatus
    isComplete: bool
    missingRequiredFields: list[str]
    validationErrors: list[CompletionValidationErrorItem]
    fields: list[CompletionFieldStateResponse]
    createdAt: datetime
    updatedAt: datetime
