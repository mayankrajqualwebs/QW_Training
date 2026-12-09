"""Adapter encapsulating the external pdf_modifier package."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError as PydanticValidationError
from pdf_modifier import PDFAnalyzer, PDFModifier, PDFModifierError, ReplacementSpec
from pdf_modifier.core.models import (
    FontInspectionResult,
    HyperlinkInventory,
    ModificationResult,
    PDFStructure,
)

from .exceptions import PDFInvalidPatternError, map_pdf_modifier_error
from .validator import PDFOutputValidator, PDFValidationResult


class PDFModifierAdapter:
    """Stable backend facade over the pdf_modifier library."""

    def __init__(
        self,
        max_file_size: int = 100 * 1024 * 1024,
        validator: PDFOutputValidator | None = None,
    ) -> None:
        self.max_file_size = max_file_size
        self.validator = validator or PDFOutputValidator()

    def inspect(
        self,
        input_path: str | Path,
        password: str | None = None,
    ) -> PDFStructure:
        """Inspect PDF structure, page dimensions, and text elements."""
        try:
            analyzer = PDFAnalyzer(
                str(input_path),
                password=password,
                max_file_size=self.max_file_size,
            )
            return analyzer.get_structure()
        except PDFModifierError as exc:
            raise map_pdf_modifier_error(exc) from exc

    def extract_text(
        self,
        input_path: str | Path,
        password: str | None = None,
    ) -> str:
        """Extract plain text across all pages of the PDF."""
        try:
            analyzer = PDFAnalyzer(
                str(input_path),
                password=password,
                max_file_size=self.max_file_size,
            )
            return analyzer.extract_text()
        except PDFModifierError as exc:
            raise map_pdf_modifier_error(exc) from exc

    def inspect_fonts(
        self,
        input_path: str | Path,
        terms: list[str],
        password: str | None = None,
    ) -> FontInspectionResult:
        """Inspect font properties for specific search terms in the PDF."""
        try:
            analyzer = PDFAnalyzer(
                str(input_path),
                password=password,
                max_file_size=self.max_file_size,
            )
            return analyzer.inspect_fonts(terms)
        except PDFModifierError as exc:
            raise map_pdf_modifier_error(exc) from exc

    def get_hyperlinks(
        self,
        input_path: str | Path,
        password: str | None = None,
    ) -> HyperlinkInventory:
        """List all hyperlinks in the PDF."""
        try:
            analyzer = PDFAnalyzer(
                str(input_path),
                password=password,
                max_file_size=self.max_file_size,
            )
            return analyzer.get_hyperlinks()
        except PDFModifierError as exc:
            raise map_pdf_modifier_error(exc) from exc

    def replace_text(
        self,
        input_path: str | Path,
        output_path: str | Path,
        replacements: dict[str, str],
        use_regex: bool = False,
        whole_span: bool = False,
        pages: tuple[int, int] | None = None,
        password: str | None = None,
        custom_fonts: dict[str, str] | None = None,
    ) -> ModificationResult:
        """Replace text in input_path and write the modified PDF to output_path."""
        try:
            spec = ReplacementSpec(
                replacements=replacements,
                use_regex=use_regex,
                whole_span=whole_span,
            )
        except PydanticValidationError as exc:
            raise PDFInvalidPatternError(str(exc)) from exc

        try:
            with PDFModifier(
                str(input_path),
                str(output_path),
                password=password,
                max_file_size=self.max_file_size,
                custom_fonts=custom_fonts,
            ) as modifier:
                return modifier.process(spec, pages=pages)
        except PDFModifierError as exc:
            raise map_pdf_modifier_error(exc) from exc

    def verify(
        self,
        output_path: str | Path,
        expected_pages: int | None = None,
        require_non_empty_text: bool = False,
        password: str | None = None,
    ) -> PDFValidationResult:
        """Validate a generated output PDF."""
        return self.validator.validate(
            output_path=output_path,
            expected_pages=expected_pages,
            require_non_empty_text=require_non_empty_text,
            password=password,
        )
