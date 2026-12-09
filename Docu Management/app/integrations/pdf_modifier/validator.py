"""Post-modification PDF output validator."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel
from pdf_modifier import PDFAnalyzer, PDFModifierError

from .exceptions import PDFValidationError, map_pdf_modifier_error


class PDFValidationResult(BaseModel):
    """Structured result of validating a generated output PDF."""

    valid: bool
    file_path: str
    file_size: int
    total_pages: int
    extracted_chars: int


class PDFOutputValidator:
    """Validates generated PDFs before they are persisted to object storage."""

    def validate(
        self,
        output_path: str | Path,
        expected_pages: int | None = None,
        require_non_empty_text: bool = False,
        password: str | None = None,
    ) -> PDFValidationResult:
        """Verify that output_path is a non-empty, parseable PDF matching expectations."""
        path = Path(output_path)
        if not path.exists() or not path.is_file():
            raise PDFValidationError(f"Output PDF does not exist: {path}")

        file_size = path.stat().st_size
        if file_size <= 0:
            raise PDFValidationError(f"Output PDF is empty (0 bytes): {path}")

        try:
            with path.open("rb") as f:
                header = f.read(5)
        except OSError as exc:
            raise PDFValidationError(f"Unable to read output PDF: {exc}") from exc

        if header != b"%PDF-":
            raise PDFValidationError("Output file does not have a valid %PDF- header")

        try:
            analyzer = PDFAnalyzer(str(path), password=password)
            structure = analyzer.get_structure()
            extracted_text = analyzer.extract_text()
        except PDFModifierError as exc:
            raise map_pdf_modifier_error(exc) from exc
        except Exception as exc:
            raise PDFValidationError(f"Failed to parse output PDF: {exc}") from exc

        if structure.total_pages <= 0:
            raise PDFValidationError("Output PDF contains 0 pages")

        if expected_pages is not None and structure.total_pages != expected_pages:
            raise PDFValidationError(
                f"Output PDF page count mismatch: expected {expected_pages}, got {structure.total_pages}"
            )

        extracted_chars = len(extracted_text.strip())
        if require_non_empty_text and extracted_chars == 0:
            raise PDFValidationError("Output PDF has no extractable text")

        return PDFValidationResult(
            valid=True,
            file_path=str(path),
            file_size=file_size,
            total_pages=structure.total_pages,
            extracted_chars=extracted_chars,
        )
