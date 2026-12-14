"""Integration exceptions for the PDF Modifier wrapper."""

from __future__ import annotations

from typing import Any

from pdf_modifier.core.exceptions import (
    FileSizeExceededError,
    InvalidPatternError,
    PDFModifierError,
    PDFNotFoundError,
    PDFPasswordError,
    PDFReadError,
    PDFWriteError,
)


class PDFIntegrationError(Exception):
    """Base exception raised by the Docu Management PDF Modifier integration."""

    code: str = "PDF_INTEGRATION_ERROR"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class PDFSourceNotFoundError(PDFIntegrationError):
    """Raised when the source PDF file does not exist locally."""

    code = "PDF_FILE_NOT_FOUND"


class PDFPasswordRequiredError(PDFIntegrationError):
    """Raised when a PDF is encrypted and requires a valid password."""

    code = "PDF_PASSWORD_ERROR"


class PDFCorruptedError(PDFIntegrationError):
    """Raised when a PDF cannot be read or parsed."""

    code = "PDF_READ_ERROR"


class PDFWriteFailedError(PDFIntegrationError):
    """Raised when writing the modified PDF fails."""

    code = "PDF_WRITE_ERROR"


class PDFFileTooLargeError(PDFIntegrationError):
    """Raised when the PDF exceeds the configured maximum file size."""

    code = "PDF_FILE_TOO_LARGE"


class PDFInvalidPatternError(PDFIntegrationError):
    """Raised when a regex replacement pattern is invalid."""

    code = "PDF_INVALID_PATTERN"


class PDFValidationError(PDFIntegrationError):
    """Raised when a generated output PDF fails post-edit validation."""

    code = "PDF_VALIDATION_ERROR"


def map_pdf_modifier_error(exc: PDFModifierError) -> PDFIntegrationError:
    """Map an upstream PDFModifierError into a Docu Management integration error."""
    mapping: list[tuple[type[PDFModifierError], type[PDFIntegrationError]]] = [
        (PDFNotFoundError, PDFSourceNotFoundError),
        (PDFPasswordError, PDFPasswordRequiredError),
        (PDFReadError, PDFCorruptedError),
        (PDFWriteError, PDFWriteFailedError),
        (FileSizeExceededError, PDFFileTooLargeError),
        (InvalidPatternError, PDFInvalidPatternError),
    ]
    for src_cls, target_cls in mapping:
        if isinstance(exc, src_cls):
            return target_cls(exc.message, details=exc.details)
    return PDFIntegrationError(exc.message, details=exc.details)
