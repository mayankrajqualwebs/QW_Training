"""
DOCX Field Discovery
====================
Deterministic, structural discovery of fillable fields in ordinary DOCX forms:
1. Explicit `{{placeholder}}` tokens (paragraphs, tables, nested tables, headers, footers)
2. Empty adjacent table cells (`Label | [empty cell]`, including multi-pair rows)
3. Paragraphs containing underscore blank lines (`First Name: ___________`)
4. Short labels ending with `:` followed immediately by an empty paragraph

No LLM dependency. Never mutates source bytes.
"""

from __future__ import annotations

from hashlib import sha1
from io import BytesIO
import re
from typing import Any

from docx import Document as DocxDocument
from docx.oxml.ns import qn

_W_TC = qn("w:tc")
_W_T = qn("w:t")
_W_P = qn("w:p")
_W_R = qn("w:r")
_W_SDT = qn("w:sdt")
_W_SDT_CONTENT = qn("w:sdtContent")
_W_TBL = qn("w:tbl")


def _get_row_tcs(container_el: Any) -> list[Any]:
    """Return all w:tc elements in document order, including those wrapped in w:sdt/w:sdtContent."""
    tcs: list[Any] = []
    for child in container_el:
        if child.tag == _W_TC:
            tcs.append(child)
        elif child.tag == _W_SDT:
            sdt_content = child.find(_W_SDT_CONTENT)
            if sdt_content is not None:
                tcs.extend(_get_row_tcs(sdt_content))
    return tcs


def _get_tc_text(tc_el: Any) -> str:
    """Extract all visible w:t text inside a w:tc (excluding nested tables)."""
    parts: list[str] = []
    for elem in tc_el.iter():
        if elem.tag == _W_TBL:
            continue
        if elem.tag == _W_T and elem.text:
            parts.append(elem.text)
    return "".join(parts)


def _tc_has_nested_table(tc_el: Any) -> bool:
    return tc_el.find(f".//{_W_TBL}") is not None


def _resolve_tc_cell(table: Any, row_index: int, cell_index: int) -> Any | None:
    """Resolve a table cell by visual index including w:sdt-wrapped w:tc elements."""
    try:
        tr = table.rows[row_index]._tr
        tcs = _get_row_tcs(tr)
        return tcs[cell_index]
    except (IndexError, AttributeError):
        return None

_DOCX_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z][a-zA-Z0-9_.-]*)\s*\}\}")
_BLANK_LINE_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9\s/()&.,'-]{0,60}?)\s*[:：]?\s*(_{3,})\s*$"
)
_TRAILING_COLON_LABEL_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9\s/()&.,'-]{0,60}?)\s*[:：]\s*$"
)


_INVISIBLE_WHITESPACE_RE = re.compile(
    r"[\s\u00A0\u2007\u200B\u200C\u200D\u202F\u2060\uFEFF]+"
)


def _clean_cell_text(text: str) -> str:
    """Collapse and strip all ASCII/Unicode whitespace including NBSP (U+00A0) and zero-width chars."""
    return _INVISIBLE_WHITESPACE_RE.sub(" ", text or "").strip()


def _normalize_label(text: str) -> str:
    return _clean_cell_text(text).rstrip(":：").strip()


def sanitize_field_key(label: str) -> str:
    cleaned = _normalize_label(label).lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    if not cleaned:
        return "field"
    if not cleaned[0].isalpha():
        cleaned = f"field_{cleaned}"
    return cleaned[:64]


def infer_field_type(label: str) -> str:
    low = _normalize_label(label).lower()
    if "email" in low or "e-mail" in low:
        return "EMAIL"
    if "phone" in low or "mobile" in low or "cell" in low or "tel" in low:
        return "PHONE"
    if "date" in low or "dob" in low or "birth" in low:
        return "DATE"
    if any(
        tok in low
        for tok in ("amount", "salary", "price", "total", "count", "age", "qty", "quantity", "number")
    ):
        return "NUMBER"
    return "TEXT"


def _is_label_candidate(text: str) -> bool:
    norm = _normalize_label(text)
    if not norm or len(norm) > 64:
        return False
    if len(norm.split()) > 7:
        return False
    if norm.endswith((".", "!", "?")):
        return False
    if not any(ch.isalpha() for ch in norm):
        return False
    return True


def _make_detection_id(*parts: Any) -> str:
    raw = "|".join(str(p) for p in parts)
    return sha1(raw.encode("utf-8")).hexdigest()[:12]


def _resolve_table(
    doc: Any,
    *,
    container: str,
    section_index: int,
    table_index: int,
    nested_path: list[int] | None = None,
) -> Any | None:
    try:
        if container == "body":
            tables = doc.tables
        elif container == "header":
            tables = doc.sections[section_index].header.tables
        elif container == "footer":
            tables = doc.sections[section_index].footer.tables
        else:
            return None
        table = tables[table_index]
        for step in nested_path or []:
            # nested_path encodes triplets: (row_idx, cell_idx, nested_tbl_idx)
            # OR simple cell-nested-table lookup is not needed if we keep triplets.
            if not isinstance(step, (list, tuple)) or len(step) != 3:
                return None
            r_idx, c_idx, t_idx = step
            table = table.rows[r_idx].cells[c_idx].tables[t_idx]
        return table
    except (IndexError, AttributeError):
        return None


def _resolve_paragraph(
    doc: Any,
    *,
    container: str,
    section_index: int,
    paragraph_index: int,
) -> Any | None:
    try:
        if container == "body":
            paragraphs = doc.paragraphs
        elif container == "header":
            paragraphs = doc.sections[section_index].header.paragraphs
        elif container == "footer":
            paragraphs = doc.sections[section_index].footer.paragraphs
        else:
            return None
        return paragraphs[paragraph_index]
    except (IndexError, AttributeError):
        return None


def discover_docx_fields(content: bytes) -> dict[str, Any]:
    """
    Inspect DOCX bytes and return:
    - detectedFields: list of explicit `{{placeholder}}` tokens (backward-compatible)
    - suggestions: unified list of structured field discovery dicts
    """
    doc = DocxDocument(BytesIO(content))

    placeholders: list[str] = []
    seen_placeholders: set[str] = set()
    suggestions: list[dict[str, Any]] = []

    def _record_placeholder(
        text: str,
        *,
        container: str,
        section_index: int,
        paragraph_index: int | None = None,
        table_index: int | None = None,
        row_index: int | None = None,
        cell_index: int | None = None,
    ) -> None:
        for match in _DOCX_PLACEHOLDER_RE.findall(text or ""):
            token = f"{{{{{match}}}}}"
            if token not in seen_placeholders:
                seen_placeholders.add(token)
                placeholders.append(token)
                suggestions.append(
                    {
                        "detectionId": _make_detection_id("PLACEHOLDER", token),
                        "suggestedKey": sanitize_field_key(match),
                        "label": _normalize_label(match.replace("_", " ").replace(".", " ")).title(),
                        "suggestedFieldType": infer_field_type(match),
                        "detectionMethod": "PLACEHOLDER",
                        "confidence": 1.0,
                        "location": {
                            "mappingType": "placeholder",
                            "placeholder": token,
                            "container": container,
                            "sectionIndex": section_index,
                            "paragraphIndex": paragraph_index,
                            "tableIndex": table_index,
                            "rowIndex": row_index,
                            "cellIndex": cell_index,
                        },
                        "warnings": [],
                        "requiresReview": False,
                    }
                )

    def _scan_paragraphs(paragraphs: list[Any], *, container: str, section_index: int) -> None:
        for p_idx, paragraph in enumerate(paragraphs):
            text = paragraph.text or ""
            _record_placeholder(
                text,
                container=container,
                section_index=section_index,
                paragraph_index=p_idx,
            )

            # Skip if this paragraph already uses an explicit placeholder
            if "{{" in text:
                continue

            blank_match = _BLANK_LINE_RE.match(text)
            if blank_match:
                label = _normalize_label(blank_match.group(1))
                if _is_label_candidate(label):
                    suggestions.append(
                        {
                            "detectionId": _make_detection_id(
                                "DOCX_BLANK_LINE", container, section_index, p_idx, label
                            ),
                            "suggestedKey": sanitize_field_key(label),
                            "label": label,
                            "suggestedFieldType": infer_field_type(label),
                            "detectionMethod": "DOCX_BLANK_LINE",
                            "confidence": 0.85,
                            "location": {
                                "mappingType": "docx_blank_line",
                                "container": container,
                                "sectionIndex": section_index,
                                "paragraphIndex": p_idx,
                                "anchorText": label,
                            },
                            "warnings": [],
                            "requiresReview": True,
                        }
                    )
                continue

            # Label ending with ":" followed immediately by an empty paragraph
            colon_match = _TRAILING_COLON_LABEL_RE.match(text)
            if colon_match and p_idx + 1 < len(paragraphs):
                next_text = _clean_cell_text(paragraphs[p_idx + 1].text or "")
                label = _normalize_label(colon_match.group(1))
                if not next_text and _is_label_candidate(label):
                    suggestions.append(
                        {
                            "detectionId": _make_detection_id(
                                "DOCX_EMPTY_PARAGRAPH", container, section_index, p_idx, label
                            ),
                            "suggestedKey": sanitize_field_key(label),
                            "label": label,
                            "suggestedFieldType": infer_field_type(label),
                            "detectionMethod": "DOCX_EMPTY_PARAGRAPH",
                            "confidence": 0.7,
                            "location": {
                                "mappingType": "docx_blank_line",
                                "container": container,
                                "sectionIndex": section_index,
                                "paragraphIndex": p_idx + 1,
                                "anchorText": label,
                            },
                            "warnings": ["target_is_next_empty_paragraph"],
                            "requiresReview": True,
                        }
                    )

    def _scan_table(
        table: Any,
        *,
        container: str,
        section_index: int,
        table_index: int,
        nested_path: list[list[int]] | None = None,
    ) -> None:
        current_path = list(nested_path or [])
        for r_idx, row in enumerate(table.rows):
            tcs = _get_row_tcs(row._tr)
            seen_tc_ids: set[int] = set()

            c_idx = 0
            while c_idx < len(tcs):
                tc = tcs[c_idx]
                tc_id = id(tc)
                if tc_id in seen_tc_ids:
                    c_idx += 1
                    continue
                seen_tc_ids.add(tc_id)

                cell_text = _clean_cell_text(_get_tc_text(tc))

                # Check placeholders inside cell paragraphs (including w:sdt)
                for p_el in tc.findall(f".//{_W_P}"):
                    p_txt = "".join(t.text or "" for t in p_el.iter(_W_T))
                    _record_placeholder(
                        p_txt,
                        container=container,
                        section_index=section_index,
                        table_index=table_index,
                        row_index=r_idx,
                        cell_index=c_idx,
                    )

                # Recurse into nested tables if present
                from docx.table import Table as DocxTable
                for n_idx, nested_tbl_el in enumerate(tc.findall(f"./{_W_TBL}")):
                    _scan_table(
                        DocxTable(nested_tbl_el, table._parent),
                        container=container,
                        section_index=section_index,
                        table_index=table_index,
                        nested_path=[*current_path, [r_idx, c_idx, n_idx]],
                    )

                # Label | [empty adjacent cell] detection
                if (
                    "{{" not in cell_text
                    and _is_label_candidate(cell_text)
                    and c_idx + 1 < len(tcs)
                ):
                    next_tc = tcs[c_idx + 1]
                    next_tc_id = id(next_tc)
                    if next_tc_id != tc_id and not _clean_cell_text(_get_tc_text(next_tc)):
                        # Skip if next cell contains a nested table
                        if not _tc_has_nested_table(next_tc):
                            label = _normalize_label(cell_text)
                            warnings: list[str] = []
                            suggestions.append(
                                {
                                    "detectionId": _make_detection_id(
                                        "DOCX_TABLE_CELL",
                                        container,
                                        section_index,
                                        table_index,
                                        current_path,
                                        r_idx,
                                        c_idx + 1,
                                        label,
                                    ),
                                    "suggestedKey": sanitize_field_key(label),
                                    "label": label,
                                    "suggestedFieldType": infer_field_type(label),
                                    "detectionMethod": "DOCX_TABLE_CELL",
                                    "confidence": 0.9,
                                    "location": {
                                        "mappingType": "docx_table_cell",
                                        "container": container,
                                        "sectionIndex": section_index,
                                        "tableIndex": table_index,
                                        "nestedPath": current_path,
                                        "rowIndex": r_idx,
                                        "cellIndex": c_idx + 1,
                                        "labelCellIndex": c_idx,
                                        "labelText": label,
                                    },
                                    "warnings": warnings,
                                    "requiresReview": True,
                                }
                            )
                            seen_tc_ids.add(next_tc_id)
                            c_idx += 2
                            continue

                c_idx += 1

    # Body
    _scan_paragraphs(doc.paragraphs, container="body", section_index=0)
    for t_idx, table in enumerate(doc.tables):
        _scan_table(table, container="body", section_index=0, table_index=t_idx)

    # Headers & footers (including their tables)
    for s_idx, section in enumerate(doc.sections):
        for container, hf in (("header", section.header), ("footer", section.footer)):
            _scan_paragraphs(hf.paragraphs, container=container, section_index=s_idx)
            for t_idx, table in enumerate(getattr(hf, "tables", None) or []):
                _scan_table(
                    table,
                    container=container,
                    section_index=s_idx,
                    table_index=t_idx,
                )

    # Flag duplicate labels so managers review carefully
    label_counts: dict[str, int] = {}
    for s in suggestions:
        key = s["label"].lower()
        label_counts[key] = label_counts.get(key, 0) + 1
    for s in suggestions:
        if label_counts[s["label"].lower()] > 1:
            if "duplicate_label" not in s["warnings"]:
                s["warnings"].append("duplicate_label")
            s["requiresReview"] = True

    return {
        "detectedFields": placeholders,
        "suggestions": suggestions,
    }


def verify_docx_mapping(content: bytes, mapping: dict[str, Any]) -> bool:
    """Verify that a single normalized DOCX mapping exists in the given DOCX bytes."""
    m_type = mapping.get("mappingType")
    if not m_type or m_type == "placeholder":
        token = mapping.get("placeholder")
        if not token:
            return False
        discovery = discover_docx_fields(content)
        return token in set(discovery["detectedFields"])

    doc = DocxDocument(BytesIO(content))
    if m_type == "docx_table_cell":
        table = _resolve_table(
            doc,
            container=mapping.get("container", "body"),
            section_index=int(mapping.get("sectionIndex", 0)),
            table_index=int(mapping["tableIndex"]),
            nested_path=mapping.get("nestedPath") or [],
        )
        if table is None:
            return False
        tc = _resolve_tc_cell(table, int(mapping["rowIndex"]), int(mapping["cellIndex"]))
        return tc is not None

    if m_type == "docx_blank_line":
        paragraph = _resolve_paragraph(
            doc,
            container=mapping.get("container", "body"),
            section_index=int(mapping.get("sectionIndex", 0)),
            paragraph_index=int(mapping["paragraphIndex"]),
        )
        if paragraph is None:
            return False
        return True

    return False
