"""PDF Modifier integration package."""

from .adapter import PDFModifierAdapter
from .exceptions import (
    PDFCorruptedError,
    PDFFileTooLargeError,
    PDFIntegrationError,
    PDFInvalidPatternError,
    PDFPasswordRequiredError,
    PDFSourceNotFoundError,
    PDFValidationError,
    PDFWriteFailedError,
)
from .validator import PDFOutputValidator, PDFValidationResult

__all__ = [
    "PDFCorruptedError",
    "PDFFileTooLargeError",
    "PDFIntegrationError",
    "PDFInvalidPatternError",
    "PDFModifierAdapter",
    "PDFOutputValidator",
    "PDFPasswordRequiredError",
    "PDFSourceNotFoundError",
    "PDFValidationError",
    "PDFValidationResult",
    "PDFWriteFailedError",
]
