"""
Template Management Schemas
===========================
Pydantic v2 request/response models and strict format-specific mapping
validators for the Document Completion Engine (Phase 1).
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TemplateFormat(str, Enum):
    DOCX = "DOCX"
    FILLABLE_PDF = "FILLABLE_PDF"


class TemplateStatus(str, Enum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"


class TemplateVersionStatus(str, Enum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"


class TemplateFieldType(str, Enum):
    TEXT = "TEXT"
    NUMBER = "NUMBER"
    DATE = "DATE"
    BOOLEAN = "BOOLEAN"
    SELECT = "SELECT"
    EMAIL = "EMAIL"
    PHONE = "PHONE"


class DocxDocumentMapping(BaseModel):
    """Strict mapping schema for DOCX placeholder templates."""

    model_config = ConfigDict(extra="forbid")

    placeholder: str = Field(..., min_length=1, max_length=128)

    @field_validator("placeholder")
    @classmethod
    def validate_placeholder(cls, value: str) -> str:
        cleaned = value.strip()
        # Allow either `client_name` or `{{client_name}}`
        match = re.fullmatch(r"(?:\{\{\s*)?([a-zA-Z][a-zA-Z0-9_.-]*)(?:\s*\}\})?", cleaned)
        if not match:
            raise ValueError(
                "DOCX placeholder must be a valid identifier (e.g. 'client_name' or '{{client_name}}')"
            )
        return f"{{{{{match.group(1)}}}}}"


class PdfAcroFormMapping(BaseModel):
    """Strict mapping schema for fillable PDF AcroForm templates."""

    model_config = ConfigDict(extra="forbid")

    pdfFieldName: str = Field(..., min_length=1, max_length=256)

    @field_validator("pdfFieldName")
    @classmethod
    def validate_pdf_field_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("pdfFieldName cannot be empty")
        return cleaned


class PdfBboxMapping(BaseModel):
    """Strict coordinate mapping schema for text-based PDF overlay regions."""

    model_config = ConfigDict(extra="forbid")

    mappingType: Literal["pdf_bbox"] = "pdf_bbox"
    page: int = Field(..., ge=1)
    x0: float = Field(..., ge=0)
    y0: float = Field(..., ge=0)
    x1: float = Field(..., gt=0)
    y1: float = Field(..., gt=0)
    labelText: str = Field(..., min_length=1, max_length=128)
    fontSize: Optional[float] = Field(default=None, ge=6, le=72)
    alignment: Optional[Literal["left", "center", "right"]] = None

    @model_validator(mode="after")
    def validate_bounds(self) -> "PdfBboxMapping":
        if self.x1 <= self.x0:
            raise ValueError("x1 must be greater than x0")
        if self.y1 <= self.y0:
            raise ValueError("y1 must be greater than y0")
        return self


class DocxTableCellMapping(BaseModel):
    """Strict structural mapping schema for an empty DOCX table cell."""

    model_config = ConfigDict(extra="forbid")

    mappingType: Literal["docx_table_cell"] = "docx_table_cell"
    container: Literal["body", "header", "footer"] = "body"
    sectionIndex: int = Field(default=0, ge=0)
    tableIndex: int = Field(..., ge=0)
    nestedPath: list[list[int]] = Field(default_factory=list)
    rowIndex: int = Field(..., ge=0)
    cellIndex: int = Field(..., ge=0)
    labelCellIndex: Optional[int] = Field(default=None, ge=0)
    labelText: str = Field(..., min_length=1, max_length=128)


class DocxBlankLineMapping(BaseModel):
    """Strict structural mapping schema for a DOCX blank-line or empty-paragraph destination."""

    model_config = ConfigDict(extra="forbid")

    mappingType: Literal["docx_blank_line"] = "docx_blank_line"
    container: Literal["body", "header", "footer"] = "body"
    sectionIndex: int = Field(default=0, ge=0)
    paragraphIndex: int = Field(..., ge=0)
    anchorText: str = Field(..., min_length=1, max_length=128)


def validate_document_mapping(
    template_format: TemplateFormat | str,
    raw_mapping: dict[str, Any],
) -> dict[str, Any]:
    """Validate and normalize documentMapping according to template format."""
    if not isinstance(raw_mapping, dict):
        raise ValueError("documentMapping must be a JSON object")

    fmt = template_format.value if isinstance(template_format, TemplateFormat) else str(template_format)
    if fmt == TemplateFormat.DOCX.value:
        m_type = raw_mapping.get("mappingType")
        if m_type == "docx_table_cell":
            return DocxTableCellMapping.model_validate(raw_mapping).model_dump()
        if m_type == "docx_blank_line":
            return DocxBlankLineMapping.model_validate(raw_mapping).model_dump()
        return DocxDocumentMapping.model_validate(raw_mapping).model_dump()
    if fmt == TemplateFormat.FILLABLE_PDF.value:
        if raw_mapping.get("mappingType") == "pdf_bbox":
            return PdfBboxMapping.model_validate(raw_mapping).model_dump()
        return PdfAcroFormMapping.model_validate(raw_mapping).model_dump()
    raise ValueError(f"Unsupported template format: {fmt}")


class FieldValidationRules(BaseModel):
    """Structured validation rules for a template field."""

    model_config = ConfigDict(extra="forbid")

    minLength: Optional[int] = Field(default=None, ge=0)
    maxLength: Optional[int] = Field(default=None, ge=1)
    pattern: Optional[str] = Field(default=None, max_length=512)
    minValue: Optional[float] = None
    maxValue: Optional[float] = None
    options: Optional[list[str]] = None

    @field_validator("pattern")
    @classmethod
    def validate_regex(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"Invalid regex pattern: {exc}") from exc
        return value

    @field_validator("options")
    @classmethod
    def validate_options(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        cleaned = [item.strip() for item in value if item and item.strip()]
        if not cleaned:
            raise ValueError("options must contain at least one non-empty value")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("options must not contain duplicate values")
        return cleaned

    @model_validator(mode="after")
    def validate_ranges(self) -> "FieldValidationRules":
        if self.minLength is not None and self.maxLength is not None:
            if self.minLength > self.maxLength:
                raise ValueError("minLength cannot be greater than maxLength")
        if self.minValue is not None and self.maxValue is not None:
            if self.minValue > self.maxValue:
                raise ValueError("minValue cannot be greater than maxValue")
        return self


class TemplateCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)
    format: TemplateFormat
    sourceFileVersionId: str = Field(..., min_length=1)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Template name must be at least 2 characters")
        return cleaned


class TemplateUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Template name must be at least 2 characters")
        return cleaned


class TemplateVersionCreateRequest(BaseModel):
    sourceFileVersionId: Optional[str] = None
    copyFieldsFromVersionId: Optional[str] = None


class TemplateFieldCreateRequest(BaseModel):
    key: str = Field(..., min_length=1, max_length=64)
    label: str = Field(..., min_length=1, max_length=120)
    fieldType: TemplateFieldType
    required: bool = True
    orderIndex: int = Field(default=0, ge=0)
    questionPrompt: str = Field(..., min_length=1, max_length=500)
    defaultValue: Optional[str] = Field(default=None, max_length=500)
    validationRules: Optional[FieldValidationRules] = None
    documentMapping: dict[str, Any]

    @field_validator("key")
    @classmethod
    def validate_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]*", cleaned):
            raise ValueError(
                "Field key must start with a lowercase letter and contain only lowercase letters, digits, and underscores"
            )
        return cleaned

    @model_validator(mode="after")
    def validate_select_options(self) -> "TemplateFieldCreateRequest":
        if self.fieldType == TemplateFieldType.SELECT:
            if not self.validationRules or not self.validationRules.options:
                raise ValueError("SELECT fields must define validationRules.options")
        return self


class TemplateFieldUpdateRequest(BaseModel):
    key: Optional[str] = Field(default=None, min_length=1, max_length=64)
    label: Optional[str] = Field(default=None, min_length=1, max_length=120)
    fieldType: Optional[TemplateFieldType] = None
    required: Optional[bool] = None
    orderIndex: Optional[int] = Field(default=None, ge=0)
    questionPrompt: Optional[str] = Field(default=None, min_length=1, max_length=500)
    defaultValue: Optional[str] = Field(default=None, max_length=500)
    validationRules: Optional[FieldValidationRules] = None
    documentMapping: Optional[dict[str, Any]] = None

    @field_validator("key")
    @classmethod
    def validate_key(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]*", cleaned):
            raise ValueError(
                "Field key must start with a lowercase letter and contain only lowercase letters, digits, and underscores"
            )
        return cleaned


class TemplateFieldReorderRequest(BaseModel):
    fieldIds: list[str] = Field(..., min_length=1)


class TemplateFieldResponse(BaseModel):
    id: str
    templateVersionId: str
    key: str
    label: str
    fieldType: TemplateFieldType
    required: bool
    orderIndex: int
    questionPrompt: str
    defaultValue: Optional[str] = None
    validationRules: Optional[dict[str, Any]] = None
    documentMapping: dict[str, Any]
    createdAt: datetime
    updatedAt: datetime


class TemplateVersionResponse(BaseModel):
    id: str
    templateId: str
    versionNumber: int
    sourceFileVersionId: str
    status: TemplateVersionStatus
    createdById: str
    publishedById: Optional[str] = None
    publishedAt: Optional[datetime] = None
    createdAt: datetime
    updatedAt: datetime
    fields: list[TemplateFieldResponse] = Field(default_factory=list)


class TemplateResponse(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    format: TemplateFormat
    status: TemplateStatus
    organizationId: str
    projectId: str
    createdById: str
    publishedVersionId: Optional[str] = None
    archivedAt: Optional[datetime] = None
    archivedById: Optional[str] = None
    createdAt: datetime
    updatedAt: datetime
    publishedVersion: Optional[TemplateVersionResponse] = None
    versions: list[TemplateVersionResponse] = Field(default_factory=list)


class TemplateListResponse(BaseModel):
    templates: list[TemplateResponse]
    total: int


class TemplateSourceUploadResponse(BaseModel):
    fileId: str
    fileVersionId: str
    versionNumber: int
    format: TemplateFormat
    detectedFields: list[str] = Field(default_factory=list)
    detectedFieldDetails: list[dict[str, Any]] = Field(default_factory=list)


class TemplateDetectedFieldsResponse(BaseModel):
    detectedFields: list[str] = Field(default_factory=list)
    detectedFieldDetails: list[dict[str, Any]] = Field(default_factory=list)
