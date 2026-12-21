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
from app.services.completion.docx_field_discovery import (
    _resolve_paragraph,
    _resolve_table,
    _resolve_tc_cell,
)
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
    cell_assignments: list[tuple[dict[str, Any], str, str, bool]] = []
    blank_line_assignments: list[tuple[dict[str, Any], str, str, bool]] = []

    for field in fields:
        try:
            mapping = validate_document_mapping(
                TemplateFormat.DOCX.value, field.documentMapping
            )
        except ValueError as exc:
            raise ValidationError(
                f"Invalid DOCX mapping for field '{field.key}': {exc}"
            ) from exc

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

        formatted = format_value_for_docx(field, raw_val)
        m_type = mapping.get("mappingType")
        if m_type == "docx_table_cell":
            cell_assignments.append((mapping, formatted, field.key, field.required))
        elif m_type == "docx_blank_line":
            blank_line_assignments.append((mapping, formatted, field.key, field.required))
        else:
            token = mapping["placeholder"]
            if field.required:
                required_tokens[field.key] = token
            replacements[token] = formatted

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

    # Apply structural table-cell assignments
    from docx.table import _Cell as DocxCell

    for mapping, formatted, field_key, is_required in cell_assignments:
        table = _resolve_table(
            doc,
            container=mapping.get("container", "body"),
            section_index=int(mapping.get("sectionIndex", 0)),
            table_index=int(mapping["tableIndex"]),
            nested_path=mapping.get("nestedPath") or [],
        )
        try:
            if table is None:
                raise IndexError("table not found")
            target_tc = _resolve_tc_cell(
                table, int(mapping["rowIndex"]), int(mapping["cellIndex"])
            )
            if target_tc is None:
                raise IndexError("cell not found")
            target_cell = DocxCell(target_tc, table)
            para = target_cell.paragraphs[0] if target_cell.paragraphs else target_cell.add_paragraph()
            if para.runs:
                para.runs[0].text = formatted
                for extra in para.runs[1:]:
                    extra.text = ""
            else:
                para.add_run(formatted)
        except (IndexError, AttributeError) as exc:
            if is_required:
                raise ValidationError(
                    f"Target table cell not found for required field '{field_key}'"
                ) from exc

    # Apply structural blank-line / empty-paragraph assignments
    for mapping, formatted, field_key, is_required in blank_line_assignments:
        para = _resolve_paragraph(
            doc,
            container=mapping.get("container", "body"),
            section_index=int(mapping.get("sectionIndex", 0)),
            paragraph_index=int(mapping["paragraphIndex"]),
        )
        if para is None:
            if is_required:
                raise ValidationError(
                    f"Target paragraph not found for required field '{field_key}'"
                )
            continue
        text = para.text or ""
        if re.search(r"_{3,}", text):
            new_text = re.sub(r"_{3,}", formatted, text, count=1)
            if para.runs:
                para.runs[0].text = new_text
                for extra in para.runs[1:]:
                    extra.text = ""
            else:
                para.add_run(new_text)
        else:
            if para.runs:
                para.runs[0].text = formatted
                for extra in para.runs[1:]:
                    extra.text = ""
            else:
                para.add_run(formatted)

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
        bbox_assignments: list[tuple[dict[str, Any], Any, Any]] = []

        for field in fields:
            try:
                mapping = validate_document_mapping(
                    TemplateFormat.FILLABLE_PDF.value, field.documentMapping
                )
            except ValueError as exc:
                raise ValidationError(
                    f"Invalid PDF mapping for field '{field.key}': {exc}"
                ) from exc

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

            if mapping.get("mappingType") == "pdf_bbox":
                bbox_assignments.append((mapping, field, raw_val))
            else:
                pdf_name = mapping["pdfFieldName"]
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

        # Render coordinate-based pdf_bbox single-line text overlays
        align_map = {"left": 0, "center": 1, "right": 2}
        for mapping, field, raw_val in bbox_assignments:
            page_num = int(mapping["page"])
            if page_num < 1 or page_num > len(pdf):
                raise ValidationError(
                    f"Invalid page number {page_num} for PDF field '{field.key}'"
                )
            page = pdf[page_num - 1]
            x0, y0, x1, y1 = (
                float(mapping["x0"]),
                float(mapping["y0"]),
                float(mapping["x1"]),
                float(mapping["y1"]),
            )
            if (
                x0 < 0
                or y0 < 0
                or x1 <= x0
                or y1 <= y0
                or x1 > page.rect.width + 0.5
                or y1 > page.rect.height + 0.5
            ):
                raise ValidationError(
                    f"Out-of-bounds PDF coordinates for field '{field.key}'"
                )

            if raw_val is None:
                continue

            field_type = getattr(field.fieldType, "value", field.fieldType)
            if field_type == "BOOLEAN":
                if isinstance(raw_val, bool):
                    checked = raw_val
                elif isinstance(raw_val, str):
                    low = raw_val.strip().lower()
                    if low in ("true", "yes", "1"):
                        checked = True
                    elif low in ("false", "no", "0", ""):
                        checked = False
                    else:
                        raise ValidationError(
                            f"Invalid boolean value '{raw_val}' for PDF checkbox field '{field.key}'"
                        )
                else:
                    raise ValidationError(
                        f"Invalid boolean value for PDF checkbox field '{field.key}'"
                    )

                if not checked:
                    continue

                w = x1 - x0
                h = y1 - y0
                p1 = pymupdf.Point(x0 + w * 0.18, y0 + h * 0.52)
                p2 = pymupdf.Point(x0 + w * 0.42, y0 + h * 0.78)
                p3 = pymupdf.Point(x0 + w * 0.82, y0 + h * 0.22)
                stroke_w = max(0.8, min(w, h) * 0.12)
                shape = page.new_shape()
                shape.draw_polyline([p1, p2, p3])
                shape.finish(color=(0, 0, 0), width=stroke_w, lineCap=1, lineJoin=1)
                shape.commit()
                continue

            text = format_value_for_docx(field, raw_val)
            if not text:
                continue

            preferred_fs = float(mapping.get("fontSize") or 10.0)
            min_fs = 6.0
            align = align_map.get(mapping.get("alignment") or "left", 0)
            rect = pymupdf.Rect(x0, y0, x1, y1)

            fitted = False
            fs = preferred_fs
            while fs >= min_fs:
                rc = page.insert_textbox(
                    rect,
                    text,
                    fontsize=fs,
                    fontname="helv",
                    color=(0, 0, 0),
                    align=align,
                )
                if rc >= 0:
                    fitted = True
                    break
                fs = round(fs - 0.5, 1)

            if not fitted:
                raise ValidationError(
                    f"Value for field '{field.key}' does not fit in the configured PDF region even at minimum font size ({min_fs}pt)"
                )

        return pdf.tobytes(deflate=True)
    finally:
        pdf.close()
