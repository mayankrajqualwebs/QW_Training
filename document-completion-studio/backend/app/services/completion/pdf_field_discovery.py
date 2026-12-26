"""
PDF AcroForm Field Discovery
============================
Deterministic inspection of interactive PDF AcroForm widgets using PyMuPDF.
No OCR, no text-layout heuristics, and no LLM dependency (deferred to PDF-1B+).
"""

from __future__ import annotations

from hashlib import sha1
import re
from typing import Any

import pymupdf

from app.services.completion.docx_field_discovery import (
    infer_field_type,
    sanitize_field_key,
)
from app.services.exceptions import ValidationError

_READ_ONLY_FLAG = getattr(pymupdf, "PDF_FIELD_IS_READ_ONLY", 1)
_PDF_BLANK_LINE_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9\s/()&.,'-]{0,50}?)\s*[:：]?\s*(_{3,})"
)
_SIGNATURE_SKIP_RE = re.compile(r"\b(signature|sign here|initials?)\b", re.IGNORECASE)
_SECTION_HEADING_RE = re.compile(
    r"^(student|parent\s*\d*|guardian\s*\d*|emergency|employee|applicant|contact|billing|shipping)\s*(info|information|details)?$",
    re.IGNORECASE,
)
_FOOTER_SKIP_RE = re.compile(
    r"\b(double\s+click|update\s+logo|page\s+\d+|directory\s+collection\s+form)\b",
    re.IGNORECASE,
)
_CHECKBOX_GLYPHS = {"\uf0a3", "\uf0fe", "\uf06f", "\u2610", "\u25a1"}


def _section_prefix(heading: str) -> str:
    low = re.sub(r"\s+", " ", (heading or "").strip().lower())
    low = re.sub(r"\s+(info|information|details)$", "", low).strip()
    return sanitize_field_key(low) if low else ""


def _clamp_bbox(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    page_w: float,
    page_h: float,
) -> tuple[float, float, float, float] | None:
    cx0 = max(0.0, min(float(x0), page_w))
    cy0 = max(0.0, min(float(y0), page_h))
    cx1 = max(0.0, min(float(x1), page_w))
    cy1 = max(0.0, min(float(y1), page_h))
    if cx1 <= cx0 or cy1 <= cy0:
        return None
    return (round(cx0, 2), round(cy0, 2), round(cx1, 2), round(cy1, 2))


def _is_text_label_candidate(label: str) -> bool:
    cleaned = re.sub(r"\s+", " ", (label or "").strip().rstrip(":：")).strip()
    if not cleaned or len(cleaned) > 55:
        return False
    if len(cleaned.split()) > 7:
        return False
    if cleaned.endswith((".", "!", "?")):
        return False
    if _SIGNATURE_SKIP_RE.search(cleaned):
        return False
    return any(ch.isalpha() for ch in cleaned)


def _rects_overlap(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    return a.intersects(b) and not a.is_empty and not b.is_empty


def _human_label(raw_name: str) -> str:
    cleaned = re.sub(r"[_.-]+", " ", (raw_name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned.title() if cleaned else raw_name


def _make_detection_id(*parts: Any) -> str:
    raw = "|".join(str(p) for p in parts)
    return sha1(raw.encode("utf-8")).hexdigest()[:12]


def _classify_widget(widget: Any) -> tuple[str, str, bool]:
    """Return (widget_type_name, suggested_field_type, is_supported_editable)."""
    w_type = widget.field_type
    if w_type == pymupdf.PDF_WIDGET_TYPE_TEXT:
        return "TEXT", infer_field_type(widget.field_name or ""), True
    if w_type == pymupdf.PDF_WIDGET_TYPE_CHECKBOX:
        return "CHECKBOX", "BOOLEAN", True
    if w_type == pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON:
        return "RADIOBUTTON", "BOOLEAN", True
    if w_type == pymupdf.PDF_WIDGET_TYPE_COMBOBOX:
        return "COMBOBOX", "SELECT", True
    if w_type == pymupdf.PDF_WIDGET_TYPE_LISTBOX:
        return "LISTBOX", "SELECT", True
    if w_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
        return "SIGNATURE", "TEXT", False
    if w_type == pymupdf.PDF_WIDGET_TYPE_BUTTON:
        return "BUTTON", "TEXT", False
    return f"UNKNOWN_{w_type}", "TEXT", False


def discover_pdf_acroform_fields(content: bytes) -> dict[str, Any]:
    """
    Inspect PDF bytes for AcroForm widgets and return:
    - detectedFields: list of supported, editable AcroForm field names
    - suggestions: unified structured discovery list

    Valid PDFs without AcroForm widgets return empty lists (no error).
    Encrypted/password-protected or malformed PDFs raise ValidationError.
    """
    if not content:
        raise ValidationError("Uploaded template file is empty")

    try:
        pdf = pymupdf.open(stream=content, filetype="pdf")
    except Exception as exc:
        raise ValidationError("Invalid or corrupted PDF file") from exc

    try:
        if pdf.needs_pass or pdf.is_encrypted:
            raise ValidationError(
                "Password-protected or encrypted PDFs are not supported"
            )

        detected_fields: list[str] = []
        seen_names: set[str] = set()
        suggestions: list[dict[str, Any]] = []
        key_counts: dict[str, int] = {}

        def _next_unique_key(base_key: str) -> tuple[str, bool]:
            count = key_counts.get(base_key, 0) + 1
            key_counts[base_key] = count
            if count == 1:
                return base_key, False
            return f"{base_key}_{count}", True

        for page_idx, page in enumerate(pdf):
            page_w = float(page.rect.width)
            page_h = float(page.rect.height)
            widget_rects: list[pymupdf.Rect] = []

            for widget in page.widgets() or []:
                name = (widget.field_name or "").strip()
                if not name:
                    continue
                if widget.rect:
                    widget_rects.append(pymupdf.Rect(widget.rect))

                widget_type_name, suggested_type, is_supported = _classify_widget(widget)
                flags = int(getattr(widget, "field_flags", 0) or 0)
                is_read_only = bool(flags & _READ_ONLY_FLAG)

                warnings: list[str] = []
                if not is_supported:
                    warnings.append(f"unsupported_widget_type:{widget_type_name.lower()}")
                if is_read_only:
                    warnings.append("read_only_field")

                editable = is_supported and not is_read_only
                if editable and name not in seen_names:
                    seen_names.add(name)
                    detected_fields.append(name)

                rect = getattr(widget, "rect", None)
                location: dict[str, Any] = {
                    "mappingType": "acroform",
                    "pdfFieldName": name,
                    "page": page_idx + 1,
                    "pageWidth": round(page_w, 2),
                    "pageHeight": round(page_h, 2),
                    "widgetType": widget_type_name,
                    "readOnly": is_read_only,
                }
                if rect is not None:
                    location["x0"] = round(float(rect.x0), 2)
                    location["y0"] = round(float(rect.y0), 2)
                    location["x1"] = round(float(rect.x1), 2)
                    location["y1"] = round(float(rect.y1), 2)
                    location["bbox"] = [
                        location["x0"],
                        location["y0"],
                        location["x1"],
                        location["y1"],
                    ]
                if widget_type_name in ("COMBOBOX", "LISTBOX"):
                    choices = list(getattr(widget, "choice_values", None) or [])
                    if choices:
                        location["options"] = choices

                unique_key, is_dup = _next_unique_key(sanitize_field_key(name))
                if is_dup:
                    warnings.append("duplicate_label")

                suggestions.append(
                    {
                        "detectionId": _make_detection_id(
                            "PDF_ACROFORM", page_idx + 1, name, widget_type_name
                        ),
                        "suggestedKey": unique_key,
                        "label": _human_label(name),
                        "suggestedFieldType": suggested_type,
                        "detectionMethod": "PDF_ACROFORM",
                        "confidence": 1.0 if editable else 0.0,
                        "location": location,
                        "warnings": warnings,
                        "requiresReview": not editable or is_dup,
                    }
                )

            # Track all candidate bboxes on this page to prevent overlap/duplication
            discovered_rects: list[pymupdf.Rect] = list(widget_rects)

            # Collect horizontal vector underlines (excluding full-width decorative separators)
            h_lines: list[tuple[float, float, float]] = []
            for drawing in page.get_drawings() or []:
                for item in drawing.get("items") or []:
                    if item[0] == "l":
                        p1, p2 = item[1], item[2]
                        if abs(p2.y - p1.y) <= 2.5:
                            seg_x0 = min(float(p1.x), float(p2.x))
                            seg_x1 = max(float(p1.x), float(p2.x))
                            seg_w = seg_x1 - seg_x0
                            if 30.0 <= seg_w <= page_w * 0.85:
                                h_lines.append((seg_x0, seg_x1, (float(p1.y) + float(p2.y)) / 2.0))

            # Text-based layout discovery (PDF_TEXT_LAYOUT)
            text_dict = page.get_text("dict") or {}
            page_spans: list[tuple[str, float, float, float, float]] = []
            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans") or []
                    if not spans:
                        continue
                    line_text = "".join(s.get("text", "") for s in spans)
                    lx0, ly0, lx1, ly1 = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
                    for s in spans:
                        st = (s.get("text") or "").strip()
                        if st:
                            sb = s.get("bbox", (lx0, ly0, lx1, ly1))
                            page_spans.append((st, float(sb[0]), float(sb[1]), float(sb[2]), float(sb[3])))

                    if "_" not in line_text:
                        continue
                    line_len = max(len(line_text), 1)
                    px_per_char = (lx1 - lx0) / line_len

                    for match in _PDF_BLANK_LINE_RE.finditer(line_text):
                        raw_label = match.group(1)
                        label = re.sub(
                            r"\s+", " ", raw_label.strip().rstrip(":：")
                        ).strip()
                        if not _is_text_label_candidate(label):
                            continue

                        val_start_x = lx0 + match.start(2) * px_per_char
                        val_end_x = lx0 + match.end(2) * px_per_char
                        clamped = _clamp_bbox(
                            val_start_x, ly0, val_end_x, ly1, page_w, page_h
                        )
                        if not clamped:
                            continue
                        val_rect = pymupdf.Rect(*clamped)
                        if any(_rects_overlap(val_rect, dr) for dr in discovered_rects):
                            continue
                        discovered_rects.append(val_rect)

                        lbl_clamped = _clamp_bbox(
                            lx0 + match.start(1) * px_per_char,
                            ly0,
                            lx0 + match.end(1) * px_per_char,
                            ly1,
                            page_w,
                            page_h,
                        )
                        warnings: list[str] = []
                        unique_key, is_dup = _next_unique_key(sanitize_field_key(label))
                        if is_dup:
                            warnings.append("duplicate_label")

                        suggestions.append(
                            {
                                "detectionId": _make_detection_id(
                                    "PDF_TEXT_LAYOUT",
                                    page_idx + 1,
                                    clamped[0],
                                    clamped[1],
                                    clamped[2],
                                    clamped[3],
                                    label,
                                ),
                                "suggestedKey": unique_key,
                                "label": label,
                                "suggestedFieldType": infer_field_type(label),
                                "detectionMethod": "PDF_TEXT_LAYOUT",
                                "confidence": 0.85,
                                "location": {
                                    "mappingType": "pdf_bbox",
                                    "page": page_idx + 1,
                                    "pageWidth": round(page_w, 2),
                                    "pageHeight": round(page_h, 2),
                                    "x0": clamped[0],
                                    "y0": clamped[1],
                                    "x1": clamped[2],
                                    "y1": clamped[3],
                                    "labelBbox": list(lbl_clamped) if lbl_clamped else None,
                                    "labelText": label,
                                },
                                "warnings": warnings,
                                "requiresReview": True,
                            }
                        )

            # Pass 2 & 3: Vector-drawn underlines and colon-label whitespace regions
            for s_text, sx0, sy0, sx1, sy1 in page_spans:
                if "_" in s_text or not s_text.rstrip().endswith((":", "：")):
                    continue
                label = re.sub(r"\s+", " ", s_text.strip().rstrip(":：")).strip()
                if not _is_text_label_candidate(label):
                    continue

                # Check if label itself overlaps an existing widget/discovered value region
                lbl_rect = pymupdf.Rect(sx0, sy0, sx1, sy1)
                if any(_rects_overlap(lbl_rect, dr) for dr in widget_rects):
                    continue

                # Find matching vector underline to the right of this label
                matched_line = None
                for seg_x0, seg_x1, seg_y in h_lines:
                    if seg_x0 >= sx1 - 4.0 and seg_x0 <= sx1 + 40.0 and abs(seg_y - sy1) <= 6.0:
                        matched_line = (seg_x0, sy0, seg_x1, sy1)
                        break

                if matched_line is not None:
                    clamped = _clamp_bbox(*matched_line, page_w, page_h)
                    if clamped:
                        val_rect = pymupdf.Rect(*clamped)
                        if not any(_rects_overlap(val_rect, dr) for dr in discovered_rects):
                            discovered_rects.append(val_rect)
                            lbl_clamped = _clamp_bbox(sx0, sy0, sx1, sy1, page_w, page_h)
                            warnings = ["vector_underline"]
                            unique_key, is_dup = _next_unique_key(sanitize_field_key(label))
                            if is_dup:
                                warnings.append("duplicate_label")
                            suggestions.append(
                                {
                                    "detectionId": _make_detection_id(
                                        "PDF_TEXT_LAYOUT",
                                        page_idx + 1,
                                        clamped[0],
                                        clamped[1],
                                        clamped[2],
                                        clamped[3],
                                        label,
                                    ),
                                    "suggestedKey": unique_key,
                                    "label": label,
                                    "suggestedFieldType": infer_field_type(label),
                                    "detectionMethod": "PDF_TEXT_LAYOUT",
                                    "confidence": 0.80,
                                    "location": {
                                        "mappingType": "pdf_bbox",
                                        "page": page_idx + 1,
                                        "pageWidth": round(page_w, 2),
                                        "pageHeight": round(page_h, 2),
                                        "x0": clamped[0],
                                        "y0": clamped[1],
                                        "x1": clamped[2],
                                        "y1": clamped[3],
                                        "labelBbox": list(lbl_clamped) if lbl_clamped else None,
                                        "labelText": label,
                                    },
                                    "warnings": warnings,
                                    "requiresReview": True,
                                }
                            )
                            continue

                # Whitespace region to the right of a colon-terminated label
                next_x = page_w - 36.0
                for o_text, ox0, oy0, ox1, oy1 in page_spans:
                    if ox0 > sx1 + 2.0 and abs((oy0 + oy1) / 2.0 - (sy0 + sy1) / 2.0) <= 6.0:
                        if ox0 - 8.0 < next_x:
                            next_x = ox0 - 8.0
                if next_x - (sx1 + 4.0) >= 60.0:
                    clamped = _clamp_bbox(sx1 + 4.0, sy0, next_x, sy1, page_w, page_h)
                    if clamped:
                        val_rect = pymupdf.Rect(*clamped)
                        if not any(_rects_overlap(val_rect, dr) for dr in discovered_rects):
                            discovered_rects.append(val_rect)
                            lbl_clamped = _clamp_bbox(sx0, sy0, sx1, sy1, page_w, page_h)
                            warnings = ["whitespace_region"]
                            unique_key, is_dup = _next_unique_key(sanitize_field_key(label))
                            if is_dup:
                                warnings.append("duplicate_label")
                            suggestions.append(
                                {
                                    "detectionId": _make_detection_id(
                                        "PDF_TEXT_LAYOUT",
                                        page_idx + 1,
                                        clamped[0],
                                        clamped[1],
                                        clamped[2],
                                        clamped[3],
                                        label,
                                    ),
                                    "suggestedKey": unique_key,
                                    "label": label,
                                    "suggestedFieldType": infer_field_type(label),
                                    "detectionMethod": "PDF_TEXT_LAYOUT",
                                    "confidence": 0.70,
                                    "location": {
                                        "mappingType": "pdf_bbox",
                                        "page": page_idx + 1,
                                        "pageWidth": round(page_w, 2),
                                        "pageHeight": round(page_h, 2),
                                        "x0": clamped[0],
                                        "y0": clamped[1],
                                        "x1": clamped[2],
                                        "y1": clamped[3],
                                        "labelBbox": list(lbl_clamped) if lbl_clamped else None,
                                        "labelText": label,
                                    },
                                    "warnings": warnings,
                                    "requiresReview": True,
                                }
                            )

            # Pass 4: Section-aware Wingdings checkbox glyphs and non-colon indented form labels
            page_lines: list[tuple[str, float, float, float, float]] = []
            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans") or []
                    if not spans:
                        continue
                    lt = re.sub(r"\s+", " ", "".join(s.get("text", "") for s in spans)).strip()
                    if lt:
                        lb = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
                        page_lines.append((lt, float(lb[0]), float(lb[1]), float(lb[2]), float(lb[3])))
            page_lines.sort(key=lambda item: (round(item[2], 1), item[1]))

            current_section = ""
            covered_label_rects = list(discovered_rects)

            for i, (lt, lx0, ly0, lx1, ly1) in enumerate(page_lines):
                if _FOOTER_SKIP_RE.search(lt):
                    continue
                if _SECTION_HEADING_RE.match(lt):
                    current_section = _section_prefix(lt)
                    continue

                if lt in _CHECKBOX_GLYPHS:
                    next_label = ""
                    for j in range(i + 1, min(i + 3, len(page_lines))):
                        nt, nx0, ny0, nx1, ny1 = page_lines[j]
                        if abs((ny0 + ny1) / 2.0 - (ly0 + ly1) / 2.0) <= 8.0 and nx0 >= lx1 - 4.0:
                            next_label = nt
                            break
                    if not next_label:
                        continue
                    clamped = _clamp_bbox(lx0, ly0, lx1, ly1, page_w, page_h)
                    if not clamped:
                        continue
                    val_rect = pymupdf.Rect(*clamped)
                    if any(_rects_overlap(val_rect, dr) for dr in covered_label_rects):
                        continue
                    covered_label_rects.append(val_rect)
                    discovered_rects.append(val_rect)

                    base_key = sanitize_field_key(next_label)
                    if current_section and not next_label.lower().startswith("do not"):
                        base_key = f"{current_section}_{base_key}"
                    unique_key, is_dup = _next_unique_key(base_key)
                    warnings = ["checkbox_glyph"]
                    if is_dup:
                        warnings.append("duplicate_label")
                    suggestions.append(
                        {
                            "detectionId": _make_detection_id(
                                "PDF_TEXT_LAYOUT",
                                page_idx + 1,
                                clamped[0],
                                clamped[1],
                                clamped[2],
                                clamped[3],
                                next_label,
                            ),
                            "suggestedKey": unique_key,
                            "label": next_label,
                            "suggestedFieldType": "BOOLEAN",
                            "detectionMethod": "PDF_TEXT_LAYOUT",
                            "confidence": 0.78,
                            "location": {
                                "mappingType": "pdf_bbox",
                                "page": page_idx + 1,
                                "pageWidth": round(page_w, 2),
                                "pageHeight": round(page_h, 2),
                                "x0": clamped[0],
                                "y0": clamped[1],
                                "x1": clamped[2],
                                "y1": clamped[3],
                                "labelText": next_label,
                            },
                            "warnings": warnings,
                            "requiresReview": True,
                        }
                    )
                    continue

                if (
                    current_section
                    and not lt.endswith((":", "："))
                    and "_" not in lt
                    and _is_text_label_candidate(lt)
                    and ly0 < page_h - 100.0
                ):
                    has_checkbox_left = any(
                        pl_t in _CHECKBOX_GLYPHS
                        and abs((pl_y0 + pl_y1) / 2.0 - (ly0 + ly1) / 2.0) <= 8.0
                        and pl_x1 <= lx0 + 4.0
                        for pl_t, pl_x0, pl_y0, pl_x1, pl_y1 in page_lines
                    )
                    if has_checkbox_left:
                        continue

                    next_x = page_w - 36.0
                    for ot, ox0, oy0, ox1, oy1 in page_lines:
                        if ox0 > lx1 + 2.0 and abs((oy0 + oy1) / 2.0 - (ly0 + ly1) / 2.0) <= 6.0:
                            if ox0 - 8.0 < next_x:
                                next_x = ox0 - 8.0
                    if next_x - (lx1 + 4.0) < 60.0:
                        continue

                    clamped = _clamp_bbox(lx1 + 4.0, ly0, next_x, ly1, page_w, page_h)
                    if not clamped:
                        continue
                    val_rect = pymupdf.Rect(*clamped)
                    if any(_rects_overlap(val_rect, dr) for dr in covered_label_rects):
                        continue
                    covered_label_rects.append(val_rect)
                    discovered_rects.append(val_rect)

                    lbl_clamped = _clamp_bbox(lx0, ly0, lx1, ly1, page_w, page_h)
                    base_key = f"{current_section}_{sanitize_field_key(lt)}"
                    unique_key, is_dup = _next_unique_key(base_key)
                    warnings = ["label_without_colon"]
                    if is_dup:
                        warnings.append("duplicate_label")
                    suggestions.append(
                        {
                            "detectionId": _make_detection_id(
                                "PDF_TEXT_LAYOUT",
                                page_idx + 1,
                                clamped[0],
                                clamped[1],
                                clamped[2],
                                clamped[3],
                                lt,
                            ),
                            "suggestedKey": unique_key,
                            "label": lt,
                            "suggestedFieldType": infer_field_type(lt),
                            "detectionMethod": "PDF_TEXT_LAYOUT",
                            "confidence": 0.72,
                            "location": {
                                "mappingType": "pdf_bbox",
                                "page": page_idx + 1,
                                "pageWidth": round(page_w, 2),
                                "pageHeight": round(page_h, 2),
                                "x0": clamped[0],
                                "y0": clamped[1],
                                "x1": clamped[2],
                                "y1": clamped[3],
                                "labelBbox": list(lbl_clamped) if lbl_clamped else None,
                                "labelText": lt,
                            },
                            "warnings": warnings,
                            "requiresReview": True,
                        }
                    )

        return {
            "detectedFields": detected_fields,
            "suggestions": suggestions,
        }
    finally:
        pdf.close()
