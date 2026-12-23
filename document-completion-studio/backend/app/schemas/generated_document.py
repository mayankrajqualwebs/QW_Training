"""
Generated Document Schemas
==========================
Response models for Phase 3A Document Completion Rendering Engine.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel


class GeneratedDocumentStatus(str, Enum):
    DRAFT = "DRAFT"
    FINALIZED = "FINALIZED"


class GeneratedDocumentResponse(BaseModel):
    id: str
    sessionId: str
    organizationId: str
    projectId: str
    templateVersionId: str
    fileId: str
    fileVersionId: str
    fileName: str
    contentType: str
    size: int
    versionNumber: int
    status: GeneratedDocumentStatus
    downloadUrl: str
    expiresIn: int
    createdAt: datetime
    updatedAt: datetime
