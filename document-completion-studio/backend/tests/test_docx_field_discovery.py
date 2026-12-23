"""
Focused tests for SMART-DOCS-FD-1: General-purpose DOCX field discovery,
strict structural mapping validation, and deterministic rendering.
"""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

from docx import Document as DocxDocument
import pytest

from app.schemas.template import validate_document_mapping
from app.services.completion.document_renderer import render_docx_document
from app.services.completion.docx_field_discovery import (
    discover_docx_fields,
    verify_docx_mapping,
)


def _to_bytes(doc: DocxDocument) -> bytes:
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_field(field_id: str, key: str, mapping: dict, field_type: str = "TEXT", required: bool = True):
    return SimpleNamespace(
        id=field_id,
        key=key,
        fieldType=field_type,
        required=required,
        documentMapping=mapping,
    )


def _make_val(field_id: str, value: str, status: str = "VALID"):
    return SimpleNamespace(
        templateFieldId=field_id,
        value=value,
        status=status,
    )


def test_explicit_placeholder_discovery_and_backward_compatibility():
    doc = DocxDocument()
    doc.add_paragraph("Employee Name: {{employee_name}}")
    raw = _to_bytes(doc)

    res = discover_docx_fields(raw)
    assert res["detectedFields"] == ["{{employee_name}}"]
    assert len(res["suggestions"]) == 1
    s = res["suggestions"][0]
    assert s["detectionMethod"] == "PLACEHOLDER"
    assert s["confidence"] == 1.0
    assert s["requiresReview"] is False

    rendered = render_docx_document(
        source_bytes=raw,
        fields=[_make_field("f1", "employee_name", {"placeholder": "employee_name"})],
        values_by_field_id={"f1": _make_val("f1", "Alice Johnson")},
    )
    out = DocxDocument(BytesIO(rendered))
    assert "Alice Johnson" in out.paragraphs[0].text


def test_table_form_two_column_and_multi_pair_row_discovery_and_rendering():
    doc = DocxDocument()
    tbl = doc.add_table(rows=6, cols=4)
    rows_data = [
        ("First Name", "", "", ""),
        ("Last Name", "", "", ""),
        ("Address", "", "", ""),
        ("City/State/Zip", "", "", ""),
        ("Home Phone", "", "Cell Phone", ""),
        ("Email", "", "", ""),
    ]
    for r_idx, row in enumerate(rows_data):
        for c_idx, text in enumerate(row):
            tbl.rows[r_idx].cells[c_idx].text = text

    raw = _to_bytes(doc)
    res = discover_docx_fields(raw)
    assert res["detectedFields"] == []
    labels = [s["label"] for s in res["suggestions"]]
    assert labels == [
        "First Name",
        "Last Name",
        "Address",
        "City/State/Zip",
        "Home Phone",
        "Cell Phone",
        "Email",
    ]
    assert all(s["detectionMethod"] == "DOCX_TABLE_CELL" for s in res["suggestions"])

    by_label = {s["label"]: s for s in res["suggestions"]}
    assert by_label["Email"]["suggestedFieldType"] == "EMAIL"
    assert by_label["Home Phone"]["suggestedFieldType"] == "PHONE"
    assert by_label["Cell Phone"]["suggestedFieldType"] == "PHONE"

    fields = [
        _make_field("f_fn", "first_name", by_label["First Name"]["location"]),
        _make_field("f_hp", "home_phone", by_label["Home Phone"]["location"]),
        _make_field("f_cp", "cell_phone", by_label["Cell Phone"]["location"]),
        _make_field("f_em", "email", by_label["Email"]["location"]),
    ]
    vals = [
        _make_val("f_fn", "Priya"),
        _make_val("f_hp", "555-0100"),
        _make_val("f_cp", "555-0199"),
        _make_val("f_em", "priya@example.com"),
    ]
    rendered = render_docx_document(
        source_bytes=raw,
        fields=fields,
        values_by_field_id={v.templateFieldId: v for v in vals},
    )
    out = DocxDocument(BytesIO(rendered))
    assert out.tables[0].rows[0].cells[1].text == "Priya"
    assert out.tables[0].rows[4].cells[1].text == "555-0100"
    assert out.tables[0].rows[4].cells[3].text == "555-0199"
    assert out.tables[0].rows[5].cells[1].text == "priya@example.com"


def test_paragraph_blank_line_and_empty_paragraph_discovery_and_rendering():
    doc = DocxDocument()
    doc.add_paragraph("First Name: __________________")
    doc.add_paragraph("Additional Notes:")
    doc.add_paragraph("")

    raw = _to_bytes(doc)
    res = discover_docx_fields(raw)
    methods = {s["label"]: s["detectionMethod"] for s in res["suggestions"]}
    assert methods == {
        "First Name": "DOCX_BLANK_LINE",
        "Additional Notes": "DOCX_EMPTY_PARAGRAPH",
    }

    by_label = {s["label"]: s for s in res["suggestions"]}
    rendered = render_docx_document(
        source_bytes=raw,
        fields=[
            _make_field("f1", "first_name", by_label["First Name"]["location"]),
            _make_field("f2", "notes", by_label["Additional Notes"]["location"]),
        ],
        values_by_field_id={
            "f1": _make_val("f1", "Rohan"),
            "f2": _make_val("f2", "Prefers remote onboarding"),
        },
    )
    out = DocxDocument(BytesIO(rendered))
    assert "Rohan" in out.paragraphs[0].text
    assert "____" not in out.paragraphs[0].text
    assert out.paragraphs[2].text == "Prefers remote onboarding"


def test_duplicate_labels_and_non_form_document():
    doc = DocxDocument()
    tbl = doc.add_table(rows=2, cols=2)
    tbl.rows[0].cells[0].text = "Date"
    tbl.rows[0].cells[1].text = ""
    tbl.rows[1].cells[0].text = "Date"
    tbl.rows[1].cells[1].text = ""

    res = discover_docx_fields(_to_bytes(doc))
    assert len(res["suggestions"]) == 2
    assert all("duplicate_label" in s["warnings"] for s in res["suggestions"])
    assert all(s["requiresReview"] is True for s in res["suggestions"])

    prose = DocxDocument()
    prose.add_paragraph(
        "This agreement explains the general terms and conditions of employment for all staff members."
    )
    prose_res = discover_docx_fields(_to_bytes(prose))
    assert prose_res["detectedFields"] == []
    assert prose_res["suggestions"] == []


def test_mapping_schema_validation_and_stale_verification():
    doc = DocxDocument()
    tbl = doc.add_table(rows=1, cols=2)
    tbl.rows[0].cells[0].text = "Full Name"
    tbl.rows[0].cells[1].text = ""
    raw = _to_bytes(doc)

    valid = validate_document_mapping(
        "DOCX",
        {
            "mappingType": "docx_table_cell",
            "tableIndex": 0,
            "rowIndex": 0,
            "cellIndex": 1,
            "labelText": "Full Name",
        },
    )
    assert verify_docx_mapping(raw, valid) is True

    stale = {**valid, "rowIndex": 9}
    assert verify_docx_mapping(raw, stale) is False

    with pytest.raises(ValueError):
        validate_document_mapping(
            "DOCX",
            {
                "mappingType": "docx_table_cell",
                "tableIndex": 0,
                "rowIndex": 0,
                "cellIndex": 1,
                "labelText": "Full Name",
                "extraField": "nope",
            },
        )


def test_realistic_employee_form_long_labels_and_empty_optional():
    doc = DocxDocument()
    tbl = doc.add_table(rows=8, cols=4)
    rows_data = [
        ("First Name", "", "", ""),
        ("Last Name", "", "", ""),
        ("Permanent Residential Address", "", "", ""),
        ("City / State / ZIP", "", "", ""),
        ("Home Phone", "", "Cell Phone", ""),
        ("Email", "", "", ""),
        ("Name of Emergency Contact Person", "", "", ""),
        ("Details of Previous Employment", "", "", ""),
    ]
    for r_idx, row in enumerate(rows_data):
        for c_idx, text in enumerate(row):
            tbl.rows[r_idx].cells[c_idx].text = text

    original_bytes = _to_bytes(doc)
    res = discover_docx_fields(original_bytes)
    labels = [s["label"] for s in res["suggestions"]]
    assert labels == [
        "First Name",
        "Last Name",
        "Permanent Residential Address",
        "City / State / ZIP",
        "Home Phone",
        "Cell Phone",
        "Email",
        "Name of Emergency Contact Person",
        "Details of Previous Employment",
    ]

    by_label = {s["label"]: s for s in res["suggestions"]}
    for s in res["suggestions"]:
        assert verify_docx_mapping(original_bytes, s["location"]) is True

    fields = [
        _make_field("f1", "first_name", by_label["First Name"]["location"]),
        _make_field("f2", "last_name", by_label["Last Name"]["location"]),
        _make_field("f3", "address", by_label["Permanent Residential Address"]["location"]),
        _make_field("f4", "city_state_zip", by_label["City / State / ZIP"]["location"]),
        _make_field("f5", "home_phone", by_label["Home Phone"]["location"]),
        _make_field("f6", "cell_phone", by_label["Cell Phone"]["location"]),
        _make_field("f7", "email", by_label["Email"]["location"]),
        _make_field("f8", "emergency_contact", by_label["Name of Emergency Contact Person"]["location"], required=False),
        _make_field("f9", "previous_employment", by_label["Details of Previous Employment"]["location"], required=False),
    ]
    values_by_id = {
        "f1": _make_val("f1", "Ananya"),
        "f2": _make_val("f2", "Sharma"),
        "f3": _make_val("f3", "42 MG Road"),
        "f4": _make_val("f4", "Bengaluru / KA / 560001"),
        "f5": _make_val("f5", "080-555-0101"),
        "f6": _make_val("f6", "+91-98765-43210"),
        "f7": _make_val("f7", "ananya@example.com"),
        "f8": _make_val("f8", "Vikram Sharma"),
        "f9": _make_val("f9", ""),
    }

    rendered_bytes = render_docx_document(
        source_bytes=original_bytes,
        fields=fields,
        values_by_field_id=values_by_id,
    )

    # Verify original source bytes were never mutated
    orig_check = DocxDocument(BytesIO(original_bytes))
    assert orig_check.tables[0].rows[0].cells[1].text == ""

    # Inspect actual rendered DOCX contents
    out = DocxDocument(BytesIO(rendered_bytes))
    t = out.tables[0]
    assert t.rows[0].cells[0].text == "First Name"
    assert t.rows[0].cells[1].text == "Ananya"
    assert t.rows[1].cells[1].text == "Sharma"
    assert t.rows[2].cells[1].text == "42 MG Road"
    assert t.rows[3].cells[1].text == "Bengaluru / KA / 560001"
    assert t.rows[4].cells[1].text == "080-555-0101"
    assert t.rows[4].cells[2].text == "Cell Phone"
    assert t.rows[4].cells[3].text == "+91-98765-43210"
    assert t.rows[5].cells[1].text == "ananya@example.com"
    assert t.rows[6].cells[1].text == "Vikram Sharma"
    assert t.rows[7].cells[1].text == ""


def test_four_column_form_with_nbsp_and_unicode_whitespace_cells():
    doc = DocxDocument()
    tbl = doc.add_table(rows=6, cols=4)
    rows_data = [
        ("First Name", "\u00A0", "", ""),
        ("Last Name", "\u00A0\u202F", "", ""),
        ("Address", "\u00A0", "\u200B", ""),
        ("City/State/Zip", "  \t\u00A0  ", "", ""),
        ("Home Phone", "\u00A0", "Cell Phone", "\u00A0"),
        ("Email", "\u00A0", "", ""),
    ]
    for r_idx, row in enumerate(rows_data):
        for c_idx, text in enumerate(row):
            tbl.rows[r_idx].cells[c_idx].text = text

    original_bytes = _to_bytes(doc)
    res = discover_docx_fields(original_bytes)
    keys = [s["suggestedKey"] for s in res["suggestions"]]
    assert keys == [
        "first_name",
        "last_name",
        "address",
        "city_state_zip",
        "home_phone",
        "cell_phone",
        "email",
    ]
    assert len(res["suggestions"]) == 7

    by_key = {s["suggestedKey"]: s for s in res["suggestions"]}
    fields = [
        _make_field(k, k, by_key[k]["location"]) for k in keys
    ]
    vals = {
        "first_name": _make_val("first_name", "Aarav"),
        "last_name": _make_val("last_name", "Patel"),
        "address": _make_val("address", "100 Main St"),
        "city_state_zip": _make_val("city_state_zip", "Austin, TX 78701"),
        "home_phone": _make_val("home_phone", "512-555-0111"),
        "cell_phone": _make_val("cell_phone", "512-555-0199"),
        "email": _make_val("email", "aarav@example.com"),
    }

    rendered = render_docx_document(
        source_bytes=original_bytes,
        fields=fields,
        values_by_field_id=vals,
    )
    out = DocxDocument(BytesIO(rendered))
    assert out.tables[0].rows[0].cells[1].text == "Aarav"
    assert out.tables[0].rows[1].cells[1].text == "Patel"
    assert out.tables[0].rows[2].cells[1].text == "100 Main St"
    assert out.tables[0].rows[3].cells[1].text == "Austin, TX 78701"
    assert out.tables[0].rows[4].cells[1].text == "512-555-0111"
    assert out.tables[0].rows[4].cells[3].text == "512-555-0199"
    assert out.tables[0].rows[5].cells[1].text == "aarav@example.com"
