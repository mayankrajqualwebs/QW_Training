"""
Document Renderer
=================
Deterministic DOCX placeholder and PDF AcroForm rendering from validated
DocumentCompletionValue records. Never invokes Gemini or modifies source files.
"""

from __future__ import annotations

from io import BytesIO
import re
from typing import Any

from docx import Document as DocxDocument
import pymupdf

from app.schemas.template import TemplateFormat, validate_document_mapping
from app.services.exceptions import ValidationError

_PLACEHOLDER_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z][a-zA-Z0-9_.-]*)\s*\}\}")


def format_value_for_docx(field: Any, value: Any) -> str:
    """Convert a validated stored field value into a DOCX-ready string."""
    if value is None:
        return ""
    field_type = getattr(field.fieldType, "value", field.fieldType)
    if field_type == "BOOLEAN":
        return "Yes" if bool(value) else "No"
    if field_type == "NUMBER":
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    return str(value)


def _replace_placeholders_in_paragraph(
    paragraph: Any,
    replacements: dict[str, str],
    replaced_tokens: set[str],
) -> None:
    """
    Replace {{placeholder}} tokens in a python-docx Paragraph while preserving
    run formatting even when Word splits a token across multiple XML runs.
    """
    runs = paragraph.runs
    if not runs:
        return

    full_text = "".join(r.text or "" for r in runs)
    if "{{" not in full_text:
        return

    matches = list(_PLACEHOLDER_TOKEN_RE.finditer(full_text))
    if not matches:
        return

    # Map each character index in full_text -> (run_idx, char_offset_in_run)
    char_map: list[tuple[int, int]] = []
    for run_idx, run in enumerate(runs):
        text = run.text or ""
        for offset in range(len(text)):
            char_map.append((run_idx, offset))

    # Process matches from right to left so earlier indices remain valid
    for match in reversed(matches):
        canonical_token = f"{{{{{match.group(1)}}}}}"
        if canonical_token not in replacements:
            continue

        replacement_text = replacements[canonical_token]
        replaced_tokens.add(canonical_token)

        start, end = match.start(), match.end()
        start_run_idx, start_offset = char_map[start]
        end_run_idx, end_offset = char_map[end - 1]

        if start_run_idx == end_run_idx:
            t = runs[start_run_idx].text or ""
            runs[start_run_idx].text = (
                t[:start_offset] + replacement_text + t[end_offset + 1 :]
            )
        else:
            start_t = runs[start_run_idx].text or ""
            runs[start_run_idx].text = start_t[:start_offset] + replacement_text
            for mid_idx in range(start_run_idx + 1, end_run_idx):
                runs[mid_idx].text = ""
            end_t = runs[end_run_idx].text or ""
            runs[end_run_idx].text = end_t[end_offset + 1 :]

        # Rebuild char_map for any remaining earlier matches in the same paragraph
        char_map = []
        for run_idx, run in enumerate(runs):
            text = run.text or ""
            for offset in range(len(text)):
                char_map.append((run_idx, offset))


def _walk_table(
    table: Any,
    replacements: dict[str, str],
    replaced_tokens: set[str],
) -> None:
    for row in table.rows:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                _replace_placeholders_in_paragraph(
                    paragraph, replacements, replaced_tokens
                )
            for nested_table in cell.tables:
                _walk_table(nested_table, replacements, replaced_tokens)


def render_docx_document(
    *,
    source_bytes: bytes,
    fields: list[Any],
    values_by_field_id: dict[str, Any],
) -> bytes:
    """
    Populate configured DOCX placeholders from validated field values and return
    new DOCX bytes without mutating the source template.
    """
    try:
        doc = DocxDocument(BytesIO(source_bytes))
    except Exception as exc:
        raise ValidationError("Source template is not a valid DOCX document") from exc

    replacements: dict[str, str] = {}
    required_tokens: dict[str, str] = {}

    for field in fields:
        try:
            mapping = validate_document_mapping(
                TemplateFormat.DOCX.value, field.documentMapping
            )
        except ValueError as exc:
            raise ValidationError(
                f"Invalid DOCX mapping for field '{field.key}': {exc}"
            ) from exc

        token = mapping["placeholder"]
        val_rec = values_by_field_id.get(field.id)
        val_status = (
            getattr(val_rec.status, "value", val_rec.status)
            if val_rec
            else "MISSING"
        )
        raw_val = val_rec.value if val_rec else None

        if field.required and (val_status != "VALID" or raw_val is None):
            raise ValidationError(
                f"Required field '{field.key}' does not have a valid value"
            )
        if val_status == "INVALID":
            raise ValidationError(
                f"Field '{field.key}' has an invalid value"
            )

        if field.required:
            required_tokens[field.key] = token
        replacements[token] = format_value_for_docx(field, raw_val)

    replaced_tokens: set[str] = set()

    for paragraph in doc.paragraphs:
        _replace_placeholders_in_paragraph(paragraph, replacements, replaced_tokens)

    for table in doc.tables:
        _walk_table(table, replacements, replaced_tokens)

    for section in doc.sections:
        for hf in (
            section.header,
            section.footer,
            section.first_page_header,
            section.first_page_footer,
            section.even_page_header,
            section.even_page_footer,
        ):
            if hf is None:
                continue
            for paragraph in hf.paragraphs:
                _replace_placeholders_in_paragraph(
                    paragraph, replacements, replaced_tokens
                )
            for table in hf.tables:
                _walk_table(table, replacements, replaced_tokens)

    missing_required = [
        f"{key} ({token})"
        for key, token in required_tokens.items()
        if token not in replaced_tokens
    ]
    if missing_required:
        raise ValidationError(
            "Required placeholder(s) not found in DOCX template: "
            + ", ".join(missing_required)
        )

    out_buf = BytesIO()
    doc.save(out_buf)
    return out_buf.getvalue()


def render_pdf_document(
    *,
    source_bytes: bytes,
    fields: list[Any],
    values_by_field_id: dict[str, Any],
) -> bytes:
    """
    Populate fillable PDF AcroForm fields from validated field values and return
    new PDF bytes without mutating the source template.
    """
    try:
        pdf = pymupdf.open(stream=source_bytes, filetype="pdf")
    except Exception as exc:
        raise ValidationError("Source template is not a valid PDF document") from exc

    try:
        field_by_pdf_name: dict[str, tuple[Any, Any]] = {}
        required_pdf_names: dict[str, str] = {}

        for field in fields:
            try:
                mapping = validate_document_mapping(
                    TemplateFormat.FILLABLE_PDF.value, field.documentMapping
                )
            except ValueError as exc:
                raise ValidationError(
                    f"Invalid PDF mapping for field '{field.key}': {exc}"
                ) from exc

            pdf_name = mapping["pdfFieldName"]
            val_rec = values_by_field_id.get(field.id)
            val_status = (
                getattr(val_rec.status, "value", val_rec.status)
                if val_rec
                else "MISSING"
            )
            raw_val = val_rec.value if val_rec else None

            if field.required and (val_status != "VALID" or raw_val is None):
                raise ValidationError(
                    f"Required field '{field.key}' does not have a valid value"
                )
            if val_status == "INVALID":
                raise ValidationError(
                    f"Field '{field.key}' has an invalid value"
                )

            if field.required:
                required_pdf_names[field.key] = pdf_name
            field_by_pdf_name[pdf_name] = (field, raw_val)

        populated_names: set[str] = set()

        for page in pdf:
            for widget in page.widgets() or []:
                w_name = (widget.field_name or "").strip()
                if w_name not in field_by_pdf_name:
                    continue

                field, raw_val = field_by_pdf_name[w_name]
                w_type = widget.field_type

                if w_type in (
                    pymupdf.PDF_WIDGET_TYPE_SIGNATURE,
                    pymupdf.PDF_WIDGET_TYPE_BUTTON,
                ):
                    raise ValidationError(
                        f"Unsupported PDF widget type for field '{w_name}'"
                    )

                if w_type == pymupdf.PDF_WIDGET_TYPE_CHECKBOX:
                    if raw_val is None:
                        widget.field_value = False
                    elif isinstance(raw_val, bool):
                        widget.field_value = raw_val
                    else:
                        raise ValidationError(
                            f"PDF checkbox '{w_name}' requires a boolean value"
                        )
                elif w_type == pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON:
                    if raw_val is None:
                        widget.field_value = "Off"
                    elif isinstance(raw_val, bool):
                        on_val = widget.on_state() or "Yes"
                        widget.field_value = on_val if raw_val else "Off"
                    else:
                        widget.field_value = str(raw_val)
                elif w_type in (
                    pymupdf.PDF_WIDGET_TYPE_COMBOBOX,
                    pymupdf.PDF_WIDGET_TYPE_LISTBOX,
                ):
                    str_val = "" if raw_val is None else str(raw_val)
                    choices = list(getattr(widget, "choice_values", None) or [])
                    if str_val and choices and str_val not in choices:
                        raise ValidationError(
                            f"Value '{str_val}' is not a valid option for PDF field '{w_name}'"
                        )
                    widget.field_value = str_val
                elif w_type == pymupdf.PDF_WIDGET_TYPE_TEXT:
                    widget.field_value = format_value_for_docx(field, raw_val)
                else:
                    raise ValidationError(
                        f"Unsupported PDF widget type ({w_type}) for field '{w_name}'"
                    )

                widget.update()
                populated_names.add(w_name)

        missing_required = [
            f"{key} ({pdf_name})"
            for key, pdf_name in required_pdf_names.items()
            if pdf_name not in populated_names
        ]
        if missing_required:
            raise ValidationError(
                "Required AcroForm field(s) not found in PDF template: "
                + ", ".join(missing_required)
            )

        return pdf.tobytes(deflate=True)
    finally:
        pdf.close()
