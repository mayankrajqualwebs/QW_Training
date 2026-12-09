"""Pydantic schemas for PDF editing and inspection endpoints."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field, model_validator


class PDFReplaceTextRequest(BaseModel):
    """Request payload for replacing text in an uploaded PDF."""

    replacements: dict[str, str] = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Mapping of 'old text' -> 'new text'. Use 'text|URL' for hyperlinks.",
    )
    use_regex: bool = Field(
        default=False,
        description="Treat keys in replacements as regular expressions.",
    )
    whole_span: bool = Field(
        default=False,
        description="Require targets to match the entire text span.",
    )
    pages: Optional[tuple[int, int]] = Field(
        default=None,
        description="Optional 1-indexed inclusive page range (start, end).",
    )
    password: Optional[str] = Field(
        default=None,
        description="Optional password for encrypted PDFs.",
    )
    reprocess_ai: bool = Field(
        default=True,
        description="Trigger background AI document reprocessing when a new version is created.",
    )

    @model_validator(mode="after")
    def validate_pages(self) -> PDFReplaceTextRequest:
        if self.pages is not None:
            start, end = self.pages
            if start < 1 or end < start:
                raise ValueError("pages must be a valid 1-indexed (start, end) range with start <= end")
        return self


class PDFReplaceTextResponse(BaseModel):
    """Response returned after a PDF text-replacement operation."""

    file_id: str
    project_id: str
    organization_id: str
    version_created: bool
    previous_version_number: int
    new_version_number: int
    replacements_made: int
    pages_modified: int
    warnings: list[str] = Field(default_factory=list)
    reprocess_queued: bool = False


class PDFInspectRequest(BaseModel):
    """Optional request payload for inspecting a PDF."""

    password: Optional[str] = Field(
        default=None,
        description="Optional password for encrypted PDFs.",
    )
    terms: Optional[list[str]] = Field(
        default=None,
        description="Optional list of terms to inspect font metadata for.",
    )


class PDFInspectResponse(BaseModel):
    """Summary of PDF structure and optional font inspection."""

    file_id: str
    total_pages: int
    pages: list[dict]
    font_matches: list[dict] = Field(default_factory=list)
