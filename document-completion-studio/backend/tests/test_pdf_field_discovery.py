"""
Focused tests for SMART-DOCS-PDF-1A: AcroForm discovery hardening.
"""

from __future__ import annotations

import pymupdf
import pytest

from app.services.completion.pdf_field_discovery import discover_pdf_acroform_fields
from app.services.exceptions import ValidationError


def _make_pdf_with_widgets() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()

    # Text widget
    w_text = pymupdf.Widget()
    w_text.field_name = "employee_email"
    w_text.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w_text.rect = pymupdf.Rect(50, 50, 250, 75)
    page.add_widget(w_text)

    # Checkbox widget
    w_chk = pymupdf.Widget()
    w_chk.field_name = "remote_work"
    w_chk.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
    w_chk.rect = pymupdf.Rect(50, 90, 70, 110)
    page.add_widget(w_chk)

    # Combobox widget
    w_combo = pymupdf.Widget()
    w_combo.field_name = "department"
    w_combo.field_type = pymupdf.PDF_WIDGET_TYPE_COMBOBOX
    w_combo.choice_values = ["Engineering", "Sales", "HR"]
    w_combo.rect = pymupdf.Rect(50, 130, 250, 155)
    page.add_widget(w_combo)

    # Read-only text widget
    w_ro = pymupdf.Widget()
    w_ro.field_name = "internal_id"
    w_ro.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w_ro.field_flags = getattr(pymupdf, "PDF_FIELD_IS_READ_ONLY", 1)
    w_ro.rect = pymupdf.Rect(50, 170, 250, 195)
    page.add_widget(w_ro)

    # Signature widget (unsupported)
    w_sig = pymupdf.Widget()
    w_sig.field_name = "applicant_signature"
    w_sig.field_type = pymupdf.PDF_WIDGET_TYPE_SIGNATURE
    w_sig.rect = pymupdf.Rect(50, 210, 250, 250)
    page.add_widget(w_sig)

    data = doc.tobytes()
    doc.close()
    return data


def test_acroform_structured_discovery_and_widget_classification():
    raw = _make_pdf_with_widgets()
    res = discover_pdf_acroform_fields(raw)

    # Only editable, supported widgets are in backward-compatible detectedFields
    assert res["detectedFields"] == ["employee_email", "remote_work", "department"]

    by_name = {s["location"]["pdfFieldName"]: s for s in res["suggestions"]}
    assert by_name["employee_email"]["suggestedFieldType"] == "EMAIL"
    assert by_name["employee_email"]["detectionMethod"] == "PDF_ACROFORM"
    assert by_name["employee_email"]["location"]["page"] == 1
    assert by_name["employee_email"]["requiresReview"] is False

    assert by_name["remote_work"]["suggestedFieldType"] == "BOOLEAN"
    assert by_name["department"]["suggestedFieldType"] == "SELECT"
    assert by_name["department"]["location"]["options"] == ["Engineering", "Sales", "HR"]

    assert "read_only_field" in by_name["internal_id"]["warnings"]
    assert by_name["internal_id"]["requiresReview"] is True

    assert "unsupported_widget_type:signature" in by_name["applicant_signature"]["warnings"]
    assert by_name["applicant_signature"]["requiresReview"] is True


def test_plain_pdf_without_acroform_returns_empty_lists():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Employee Information")
    raw = doc.tobytes()
    doc.close()

    res = discover_pdf_acroform_fields(raw)
    assert res["detectedFields"] == []
    assert res["suggestions"] == []


def test_text_based_pdf_layout_discovery_multi_page_and_dedup():
    doc = pymupdf.open()
    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((72, 80), "First Name: ________________")
    p1.insert_text((72, 110), "Home Phone: ________   Cell Phone: ________")
    p1.insert_text((72, 140), "Email: ___________________")
    p1.insert_text((72, 170), "Signature: ________________")
    p1.insert_text((72, 200), "Please fill out this form completely before submitting.")

    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((72, 80), "Email: ___________________")
    p2.insert_text((72, 110), "Date of Birth: ____________")

    raw = doc.tobytes()
    doc.close()

    res = discover_pdf_acroform_fields(raw)
    # Legacy detectedFields remains AcroForm-only
    assert res["detectedFields"] == []

    suggestions = res["suggestions"]
    assert len(suggestions) == 6
    assert all(s["detectionMethod"] == "PDF_TEXT_LAYOUT" for s in suggestions)
    assert all(s["requiresReview"] is True for s in suggestions)

    labels = [s["label"] for s in suggestions]
    assert labels == [
        "First Name",
        "Home Phone",
        "Cell Phone",
        "Email",
        "Email",
        "Date of Birth",
    ]
    assert "Signature" not in labels

    keys = [s["suggestedKey"] for s in suggestions]
    assert keys == [
        "first_name",
        "home_phone",
        "cell_phone",
        "email",
        "email_2",
        "date_of_birth",
    ]
    assert "duplicate_label" in suggestions[4]["warnings"]
    assert suggestions[4]["location"]["page"] == 2
    assert suggestions[5]["location"]["pageWidth"] == 595.0
    assert suggestions[5]["location"]["pageHeight"] == 842.0
    assert suggestions[5]["suggestedFieldType"] == "DATE"

    # Bounds check for every bbox
    for s in suggestions:
        loc = s["location"]
        assert 0 <= loc["x0"] < loc["x1"] <= loc["pageWidth"]
        assert 0 <= loc["y0"] < loc["y1"] <= loc["pageHeight"]

    # Deterministic detection IDs
    res2 = discover_pdf_acroform_fields(raw)
    assert [s["detectionId"] for s in res2["suggestions"]] == [
        s["detectionId"] for s in suggestions
    ]


def test_text_layout_skips_regions_covered_by_acroform_widgets():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 65), "Full Name: ___________________")
    w = pymupdf.Widget()
    w.field_name = "full_name"
    w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect = pymupdf.Rect(100, 50, 280, 75)
    page.add_widget(w)
    raw = doc.tobytes()
    doc.close()

    res = discover_pdf_acroform_fields(raw)
    assert res["detectedFields"] == ["full_name"]
    assert len(res["suggestions"]) == 1
    assert res["suggestions"][0]["detectionMethod"] == "PDF_ACROFORM"


def test_encrypted_pdf_and_corrupted_pdf_rejected():
    doc = pymupdf.open()
    doc.new_page()
    enc_bytes = doc.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner123",
        user_pw="user123",
    )
    doc.close()

    with pytest.raises(ValidationError, match="encrypted|Password-protected"):
        discover_pdf_acroform_fields(enc_bytes)

    with pytest.raises(ValidationError, match="Invalid or corrupted"):
        discover_pdf_acroform_fields(b"not-a-pdf")


def test_whitespace_two_column_and_vector_underline_discovery():
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)

    # Vector-drawn underline
    page.insert_text((72, 80), "Permanent Address:")
    page.draw_line((195, 81), (420, 81))

    # Full-width decorative separator (must NOT be detected)
    page.draw_line((36, 120), (576, 120))

    # Two-column whitespace-based form (no underscores)
    page.insert_text((72, 160), "First Name:")
    page.insert_text((320, 160), "Last Name:")
    page.insert_text((72, 195), "Home Phone:")
    page.insert_text((320, 195), "Cell Phone:")
    page.insert_text((72, 230), "Email:")

    raw = doc.tobytes()
    doc.close()

    res = discover_pdf_acroform_fields(raw)
    assert res["detectedFields"] == []

    by_label = {s["label"]: s for s in res["suggestions"]}
    assert "Permanent Address" in by_label
    assert "vector_underline" in by_label["Permanent Address"]["warnings"]
    assert by_label["Permanent Address"]["confidence"] == 0.80

    for lbl in ("First Name", "Last Name", "Home Phone", "Cell Phone", "Email"):
        assert lbl in by_label
        assert "whitespace_region" in by_label[lbl]["warnings"]
        loc = by_label[lbl]["location"]
        assert 0 <= loc["x0"] < loc["x1"] <= loc["pageWidth"]
        assert 0 <= loc["y0"] < loc["y1"] <= loc["pageHeight"]

    # First Name bbox must end before Last Name bbox starts
    assert (
        by_label["First Name"]["location"]["x1"]
        < by_label["Last Name"]["location"]["x0"]
    )


def test_pdf_bbox_mapping_schema_validation():
    from app.schemas.template import validate_document_mapping

    valid = validate_document_mapping(
        "FILLABLE_PDF",
        {
            "mappingType": "pdf_bbox",
            "page": 1,
            "x0": 100.0,
            "y0": 50.0,
            "x1": 280.0,
            "y1": 70.0,
            "labelText": "First Name",
            "fontSize": 10,
            "alignment": "left",
        },
    )
    assert valid["mappingType"] == "pdf_bbox"
    assert valid["page"] == 1

    # Invalid reversed bounds
    with pytest.raises(ValueError, match="x1 must be greater than x0"):
        validate_document_mapping(
            "FILLABLE_PDF",
            {
                "mappingType": "pdf_bbox",
                "page": 1,
                "x0": 200.0,
                "y0": 50.0,
                "x1": 100.0,
                "y1": 70.0,
                "labelText": "Bad",
            },
        )

    # Extra property rejected
    with pytest.raises(ValueError):
        validate_document_mapping(
            "FILLABLE_PDF",
            {
                "mappingType": "pdf_bbox",
                "page": 1,
                "x0": 10.0,
                "y0": 10.0,
                "x1": 100.0,
                "y1": 30.0,
                "labelText": "Bad",
                "extra": "nope",
            },
        )

    # Backward-compatible AcroForm mapping still works
    acro = validate_document_mapping("FILLABLE_PDF", {"pdfFieldName": "ClientName"})
    assert acro == {"pdfFieldName": "ClientName"}


def test_pdf_bbox_text_rendering_multi_page_and_errors():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((72, 80), "First Name:")
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((72, 80), "City:")
    source_bytes = doc.tobytes()
    doc.close()

    def _f(fid, key, mapping, required=True):
        return SimpleNamespace(
            id=fid,
            key=key,
            fieldType="TEXT",
            required=required,
            documentMapping=mapping,
        )

    def _v(fid, val, status="VALID"):
        return SimpleNamespace(templateFieldId=fid, value=val, status=status)

    fields = [
        _f(
            "f1",
            "first_name",
            {
                "mappingType": "pdf_bbox",
                "page": 1,
                "x0": 150,
                "y0": 68,
                "x1": 350,
                "y1": 90,
                "labelText": "First Name",
                "fontSize": 10,
            },
        ),
        _f(
            "f2",
            "city",
            {
                "mappingType": "pdf_bbox",
                "page": 2,
                "x0": 120,
                "y0": 68,
                "x1": 320,
                "y1": 90,
                "labelText": "City",
                "fontSize": 10,
            },
        ),
        _f(
            "f3",
            "optional_note",
            {
                "mappingType": "pdf_bbox",
                "page": 2,
                "x0": 120,
                "y0": 120,
                "x1": 320,
                "y1": 142,
                "labelText": "Note",
            },
            required=False,
        ),
    ]
    values = {
        "f1": _v("f1", "Maya"),
        "f2": _v("f2", "Pune"),
        "f3": _v("f3", None),
    }

    rendered = render_pdf_document(
        source_bytes=source_bytes,
        fields=fields,
        values_by_field_id=values,
    )

    out = pymupdf.open(stream=rendered, filetype="pdf")
    try:
        assert len(out) == 2
        p1_text = out[0].get_text("text")
        p2_text = out[1].get_text("text")
        assert "First Name:" in p1_text
        assert "Maya" in p1_text
        assert "City:" in p2_text
        assert "Pune" in p2_text
        assert "None" not in p2_text
    finally:
        out.close()

    # Original source bytes remain unchanged
    orig = pymupdf.open(stream=source_bytes, filetype="pdf")
    assert "Maya" not in orig[0].get_text("text")
    orig.close()

    # Invalid page number -> ValidationError
    with pytest.raises(ValidationError, match="Invalid page number"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[
                _f(
                    "f1",
                    "bad_page",
                    {
                        "mappingType": "pdf_bbox",
                        "page": 9,
                        "x0": 10,
                        "y0": 10,
                        "x1": 100,
                        "y1": 30,
                        "labelText": "Bad",
                    },
                )
            ],
            values_by_field_id={"f1": _v("f1", "x")},
        )


def test_pdf_bbox_missing_required_overflow_and_mixed_acroform():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    w = pymupdf.Widget()
    w.field_name = "client_id"
    w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect = pymupdf.Rect(50, 50, 200, 75)
    page.add_widget(w)
    page.insert_text((50, 120), "Full Name:")
    source_bytes = doc.tobytes()
    doc.close()

    def _f(fid, key, mapping, required=True):
        return SimpleNamespace(
            id=fid,
            key=key,
            fieldType="TEXT",
            required=required,
            documentMapping=mapping,
        )

    def _v(fid, val, status="VALID"):
        return SimpleNamespace(templateFieldId=fid, value=val, status=status)

    # 1. Mixed AcroForm + pdf_bbox on the same page
    mixed = render_pdf_document(
        source_bytes=source_bytes,
        fields=[
            _f("fa", "client_id", {"pdfFieldName": "client_id"}),
            _f(
                "fb",
                "full_name",
                {
                    "mappingType": "pdf_bbox",
                    "page": 1,
                    "x0": 130,
                    "y0": 108,
                    "x1": 350,
                    "y1": 130,
                    "labelText": "Full Name",
                    "fontSize": 10,
                },
            ),
        ],
        values_by_field_id={"fa": _v("fa", "C-101"), "fb": _v("fb", "Neha Verma")},
    )
    out = pymupdf.open(stream=mixed, filetype="pdf")
    try:
        assert "Neha Verma" in out[0].get_text("text")
        vals = {w.field_name: w.field_value for w in (out[0].widgets() or [])}
        assert vals["client_id"] == "C-101"
    finally:
        out.close()

    # 2. Missing required value rejected
    with pytest.raises(ValidationError, match="Required field"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[
                _f(
                    "fb",
                    "full_name",
                    {
                        "mappingType": "pdf_bbox",
                        "page": 1,
                        "x0": 130,
                        "y0": 108,
                        "x1": 350,
                        "y1": 130,
                        "labelText": "Full Name",
                    },
                    required=True,
                )
            ],
            values_by_field_id={},
        )

    # 3. Text that cannot fit in tiny rectangle rejected
    with pytest.raises(ValidationError, match="does not fit"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[
                _f(
                    "fb",
                    "tiny_box",
                    {
                        "mappingType": "pdf_bbox",
                        "page": 1,
                        "x0": 130,
                        "y0": 108,
                        "x1": 150,
                        "y1": 115,
                        "labelText": "Tiny",
                        "fontSize": 12,
                    },
                )
            ],
            values_by_field_id={"fb": _v("fb", "A very long value that cannot fit")},
        )


def test_pdf_bbox_auto_font_shrink_wrap_and_alignment():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    doc.new_page(width=612, height=792)
    source_bytes = doc.tobytes()
    doc.close()

    def _f(fid, key, mapping):
        return SimpleNamespace(
            id=fid, key=key, fieldType="TEXT", required=True, documentMapping=mapping
        )

    def _v(fid, val):
        return SimpleNamespace(templateFieldId=fid, value=val, status="VALID")

    long_addr = "42 Mahatma Gandhi Road, Indiranagar, Bengaluru, Karnataka 560038"
    rendered = render_pdf_document(
        source_bytes=source_bytes,
        fields=[
            _f(
                "f1",
                "address",
                {
                    "mappingType": "pdf_bbox",
                    "page": 1,
                    "x0": 72,
                    "y0": 100,
                    "x1": 240,
                    "y1": 135,
                    "labelText": "Address",
                    "fontSize": 11,
                    "alignment": "left",
                },
            ),
            _f(
                "f2",
                "centered",
                {
                    "mappingType": "pdf_bbox",
                    "page": 1,
                    "x0": 72,
                    "y0": 160,
                    "x1": 300,
                    "y1": 182,
                    "labelText": "Name",
                    "alignment": "center",
                },
            ),
        ],
        values_by_field_id={
            "f1": _v("f1", long_addr),
            "f2": _v("f2", "José Álvarez"),
        },
    )
    out = pymupdf.open(stream=rendered, filetype="pdf")
    try:
        txt = out[0].get_text("text")
        assert "Mahatma Gandhi Road" in txt
        assert "560038" in txt
        assert "José Álvarez" in txt
    finally:
        out.close()


def test_pdf_bbox_boolean_checkbox_vector_rendering():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    doc.new_page(width=612, height=792)
    source_bytes = doc.tobytes()
    doc.close()

    def _cb(fid, key, x0, y0, x1, y1, required=True):
        return SimpleNamespace(
            id=fid,
            key=key,
            fieldType="BOOLEAN",
            required=required,
            documentMapping={
                "mappingType": "pdf_bbox",
                "page": 1,
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
                "labelText": key,
            },
        )

    def _v(fid, val):
        return SimpleNamespace(templateFieldId=fid, value=val, status="VALID")

    rendered = render_pdf_document(
        source_bytes=source_bytes,
        fields=[
            _cb("c1", "checked_bool", 100, 100, 118, 118),
            _cb("c2", "checked_str", 100, 130, 112, 142),
            _cb("c3", "unchecked_bool", 100, 160, 118, 178),
            _cb("c4", "unset_opt", 100, 190, 118, 208, required=False),
        ],
        values_by_field_id={
            "c1": _v("c1", True),
            "c2": _v("c2", "yes"),
            "c3": _v("c3", False),
            "c4": _v("c4", None),
        },
    )

    out = pymupdf.open(stream=rendered, filetype="pdf")
    try:
        drawings = list(out[0].get_drawings() or [])
        # Exactly 2 checkmarks drawn (c1 and c2); c3 and c4 untouched
        assert len(drawings) == 2
        for d in drawings:
            r = d["rect"]
            assert 100 <= r.x0 < r.x1 <= 118
            assert 100 <= r.y0 < r.y1 <= 142
    finally:
        out.close()

    # Original source bytes remain untouched
    orig = pymupdf.open(stream=source_bytes, filetype="pdf")
    assert len(list(orig[0].get_drawings() or [])) == 0
    orig.close()

    # Ambiguous string rejected (no truthiness bug)
    with pytest.raises(ValidationError, match="Invalid boolean value"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[_cb("c1", "bad_bool", 100, 100, 118, 118)],
            values_by_field_id={"c1": _v("c1", "maybe")},
        )


def test_pdf_bbox_checkbox_matrix_geometry_and_mixed_rendering():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    # Baseline decorative drawing in source PDF
    page.draw_line((50, 40), (300, 40))
    # AcroForm checkbox
    w_chk = pymupdf.Widget()
    w_chk.field_name = "acro_chk"
    w_chk.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
    w_chk.rect = pymupdf.Rect(50, 60, 68, 78)
    page.add_widget(w_chk)
    page.insert_text((50, 120), "Name:")
    source_bytes = doc.tobytes()
    doc.close()

    def _f(fid, key, ftype, mapping, required=True):
        return SimpleNamespace(
            id=fid, key=key, fieldType=ftype, required=required, documentMapping=mapping
        )

    def _cb(fid, key, x0, y0, x1, y1, required=True):
        return _f(
            fid,
            key,
            "BOOLEAN",
            {
                "mappingType": "pdf_bbox",
                "page": 1,
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
                "labelText": key,
            },
            required=required,
        )

    def _v(fid, val, status="VALID"):
        return SimpleNamespace(templateFieldId=fid, value=val, status=status)

    orig = pymupdf.open(stream=source_bytes, filetype="pdf")
    baseline_drawings = len(list(orig[0].get_drawings() or []))
    orig.close()

    # All accepted TRUE representations draw +1 vector mark each
    for idx, val in enumerate([True, "true", "yes", "1"]):
        out_b = render_pdf_document(
            source_bytes=source_bytes,
            fields=[_cb("c", "cb", 100, 150 + idx * 20, 114, 164 + idx * 20)],
            values_by_field_id={"c": _v("c", val)},
        )
        out = pymupdf.open(stream=out_b, filetype="pdf")
        try:
            assert len(list(out[0].get_drawings() or [])) == baseline_drawings + 1
        finally:
            out.close()

    # All accepted FALSE / None representations draw 0 additional marks
    for val in [False, "false", "no", "0", "", None]:
        out_b = render_pdf_document(
            source_bytes=source_bytes,
            fields=[_cb("c", "cb", 100, 150, 114, 164, required=False)],
            values_by_field_id={"c": _v("c", val)},
        )
        out = pymupdf.open(stream=out_b, filetype="pdf")
        try:
            assert len(list(out[0].get_drawings() or [])) == baseline_drawings
        finally:
            out.close()

    # Invalid / ambiguous values rejected
    for bad in ["maybe", "on", "enabled", object(), 2]:
        with pytest.raises(ValidationError, match="Invalid boolean value"):
            render_pdf_document(
                source_bytes=source_bytes,
                fields=[_cb("c", "cb", 100, 150, 114, 164)],
                values_by_field_id={"c": _v("c", bad)},
            )

    # Required missing BOOLEAN rejected
    with pytest.raises(ValidationError, match="Required field"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[_cb("c", "req_cb", 100, 150, 114, 164, required=True)],
            values_by_field_id={},
        )

    # Mixed rendering: AcroForm checkbox + pdf_bbox checkbox + pdf_bbox text
    mixed_b = render_pdf_document(
        source_bytes=source_bytes,
        fields=[
            _f("a1", "acro_chk", "BOOLEAN", {"pdfFieldName": "acro_chk"}),
            _cb("b1", "bbox_cb", 100, 150, 120, 170),
            _f(
                "t1",
                "name",
                "TEXT",
                {
                    "mappingType": "pdf_bbox",
                    "page": 1,
                    "x0": 100,
                    "y0": 108,
                    "x1": 280,
                    "y1": 130,
                    "labelText": "Name",
                },
            ),
        ],
        values_by_field_id={
            "a1": _v("a1", True),
            "b1": _v("b1", True),
            "t1": _v("t1", "Riya Kapoor"),
        },
    )
    out = pymupdf.open(stream=mixed_b, filetype="pdf")
    try:
        assert "Riya Kapoor" in out[0].get_text("text")
        assert len(list(out[0].get_drawings() or [])) == baseline_drawings + 1
    finally:
        out.close()

    # Out-of-bounds rectangle -> ValidationError
    with pytest.raises(ValidationError, match="Out-of-bounds"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[
                _f(
                    "f1",
                    "oob",
                    {
                        "mappingType": "pdf_bbox",
                        "page": 1,
                        "x0": 500,
                        "y0": 10,
                        "x1": 900,
                        "y1": 30,
                        "labelText": "OOB",
                    },
                )
            ],
            values_by_field_id={"f1": _v("f1", "x")},
        )


def test_pdf_bbox_missing_required_overflow_and_mixed_acroform():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    w = pymupdf.Widget()
    w.field_name = "client_id"
    w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect = pymupdf.Rect(50, 50, 200, 75)
    page.add_widget(w)
    page.insert_text((50, 120), "Full Name:")
    source_bytes = doc.tobytes()
    doc.close()

    def _f(fid, key, mapping, required=True):
        return SimpleNamespace(
            id=fid,
            key=key,
            fieldType="TEXT",
            required=required,
            documentMapping=mapping,
        )

    def _v(fid, val, status="VALID"):
        return SimpleNamespace(templateFieldId=fid, value=val, status=status)

    # 1. Mixed AcroForm + pdf_bbox on the same page
    mixed = render_pdf_document(
        source_bytes=source_bytes,
        fields=[
            _f("fa", "client_id", {"pdfFieldName": "client_id"}),
            _f(
                "fb",
                "full_name",
                {
                    "mappingType": "pdf_bbox",
                    "page": 1,
                    "x0": 130,
                    "y0": 108,
                    "x1": 350,
                    "y1": 130,
                    "labelText": "Full Name",
                    "fontSize": 10,
                },
            ),
        ],
        values_by_field_id={"fa": _v("fa", "C-101"), "fb": _v("fb", "Neha Verma")},
    )
    out = pymupdf.open(stream=mixed, filetype="pdf")
    try:
        assert "Neha Verma" in out[0].get_text("text")
        vals = {w.field_name: w.field_value for w in (out[0].widgets() or [])}
        assert vals["client_id"] == "C-101"
    finally:
        out.close()

    # 2. Missing required value rejected
    with pytest.raises(ValidationError, match="Required field"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[
                _f(
                    "fb",
                    "full_name",
                    {
                        "mappingType": "pdf_bbox",
                        "page": 1,
                        "x0": 130,
                        "y0": 108,
                        "x1": 350,
                        "y1": 130,
                        "labelText": "Full Name",
                    },
                    required=True,
                )
            ],
            values_by_field_id={},
        )

    # 3. Text that cannot fit in tiny rectangle rejected
    with pytest.raises(ValidationError, match="does not fit"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[
                _f(
                    "fb",
                    "tiny_box",
                    {
                        "mappingType": "pdf_bbox",
                        "page": 1,
                        "x0": 130,
                        "y0": 108,
                        "x1": 150,
                        "y1": 115,
                        "labelText": "Tiny",
                        "fontSize": 12,
                    },
                )
            ],
            values_by_field_id={"fb": _v("fb", "A very long value that cannot fit")},
        )


def test_pdf_bbox_auto_font_shrink_wrap_and_alignment():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    doc.new_page(width=612, height=792)
    source_bytes = doc.tobytes()
    doc.close()

    def _f(fid, key, mapping):
        return SimpleNamespace(
            id=fid, key=key, fieldType="TEXT", required=True, documentMapping=mapping
        )

    def _v(fid, val):
        return SimpleNamespace(templateFieldId=fid, value=val, status="VALID")

    long_addr = "42 Mahatma Gandhi Road, Indiranagar, Bengaluru, Karnataka 560038"
    rendered = render_pdf_document(
        source_bytes=source_bytes,
        fields=[
            _f(
                "f1",
                "address",
                {
                    "mappingType": "pdf_bbox",
                    "page": 1,
                    "x0": 72,
                    "y0": 100,
                    "x1": 240,
                    "y1": 135,
                    "labelText": "Address",
                    "fontSize": 11,
                    "alignment": "left",
                },
            ),
            _f(
                "f2",
                "centered",
                {
                    "mappingType": "pdf_bbox",
                    "page": 1,
                    "x0": 72,
                    "y0": 160,
                    "x1": 300,
                    "y1": 182,
                    "labelText": "Name",
                    "alignment": "center",
                },
            ),
        ],
        values_by_field_id={
            "f1": _v("f1", long_addr),
            "f2": _v("f2", "José Álvarez"),
        },
    )
    out = pymupdf.open(stream=rendered, filetype="pdf")
    try:
        txt = out[0].get_text("text")
        assert "Mahatma Gandhi Road" in txt
        assert "560038" in txt
        assert "José Álvarez" in txt
    finally:
        out.close()


def test_pdf_bbox_boolean_checkbox_vector_rendering():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    doc.new_page(width=612, height=792)
    source_bytes = doc.tobytes()
    doc.close()

    def _cb(fid, key, x0, y0, x1, y1, required=True):
        return SimpleNamespace(
            id=fid,
            key=key,
            fieldType="BOOLEAN",
            required=required,
            documentMapping={
                "mappingType": "pdf_bbox",
                "page": 1,
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
                "labelText": key,
            },
        )

    def _v(fid, val):
        return SimpleNamespace(templateFieldId=fid, value=val, status="VALID")

    rendered = render_pdf_document(
        source_bytes=source_bytes,
        fields=[
            _cb("c1", "checked_bool", 100, 100, 118, 118),
            _cb("c2", "checked_str", 100, 130, 112, 142),
            _cb("c3", "unchecked_bool", 100, 160, 118, 178),
            _cb("c4", "unset_opt", 100, 190, 118, 208, required=False),
        ],
        values_by_field_id={
            "c1": _v("c1", True),
            "c2": _v("c2", "yes"),
            "c3": _v("c3", False),
            "c4": _v("c4", None),
        },
    )

    out = pymupdf.open(stream=rendered, filetype="pdf")
    try:
        drawings = list(out[0].get_drawings() or [])
        # Exactly 2 checkmarks drawn (c1 and c2); c3 and c4 untouched
        assert len(drawings) == 2
        for d in drawings:
            r = d["rect"]
            assert 100 <= r.x0 < r.x1 <= 118
            assert 100 <= r.y0 < r.y1 <= 142
    finally:
        out.close()

    # Original source bytes remain untouched
    orig = pymupdf.open(stream=source_bytes, filetype="pdf")
    assert len(list(orig[0].get_drawings() or [])) == 0
    orig.close()

    # Ambiguous string rejected (no truthiness bug)
    with pytest.raises(ValidationError, match="Invalid boolean value"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[_cb("c1", "bad_bool", 100, 100, 118, 118)],
            values_by_field_id={"c1": _v("c1", "maybe")},
        )


def test_pdf_bbox_checkbox_matrix_geometry_and_mixed_rendering():
    from types import SimpleNamespace
    from app.services.completion.document_renderer import render_pdf_document

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    # Baseline decorative drawing in source PDF
    page.draw_line((50, 40), (300, 40))
    # AcroForm checkbox
    w_chk = pymupdf.Widget()
    w_chk.field_name = "acro_chk"
    w_chk.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
    w_chk.rect = pymupdf.Rect(50, 60, 68, 78)
    page.add_widget(w_chk)
    page.insert_text((50, 120), "Name:")
    source_bytes = doc.tobytes()
    doc.close()

    def _f(fid, key, ftype, mapping, required=True):
        return SimpleNamespace(
            id=fid, key=key, fieldType=ftype, required=required, documentMapping=mapping
        )

    def _cb(fid, key, x0, y0, x1, y1, required=True):
        return _f(
            fid,
            key,
            "BOOLEAN",
            {
                "mappingType": "pdf_bbox",
                "page": 1,
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
                "labelText": key,
            },
            required=required,
        )

    def _v(fid, val, status="VALID"):
        return SimpleNamespace(templateFieldId=fid, value=val, status=status)

    orig = pymupdf.open(stream=source_bytes, filetype="pdf")
    baseline_drawings = len(list(orig[0].get_drawings() or []))
    orig.close()

    # All accepted TRUE representations draw +1 vector mark each
    for idx, val in enumerate([True, "true", "yes", "1"]):
        out_b = render_pdf_document(
            source_bytes=source_bytes,
            fields=[_cb("c", "cb", 100, 150 + idx * 20, 114, 164 + idx * 20)],
            values_by_field_id={"c": _v("c", val)},
        )
        out = pymupdf.open(stream=out_b, filetype="pdf")
        try:
            assert len(list(out[0].get_drawings() or [])) == baseline_drawings + 1
        finally:
            out.close()

    # All accepted FALSE / None representations draw 0 additional marks
    for val in [False, "false", "no", "0", "", None]:
        out_b = render_pdf_document(
            source_bytes=source_bytes,
            fields=[_cb("c", "cb", 100, 150, 114, 164, required=False)],
            values_by_field_id={"c": _v("c", val)},
        )
        out = pymupdf.open(stream=out_b, filetype="pdf")
        try:
            assert len(list(out[0].get_drawings() or [])) == baseline_drawings
        finally:
            out.close()

    # Invalid / ambiguous values rejected
    for bad in ["maybe", "on", "enabled", object(), 2]:
        with pytest.raises(ValidationError, match="Invalid boolean value"):
            render_pdf_document(
                source_bytes=source_bytes,
                fields=[_cb("c", "cb", 100, 150, 114, 164)],
                values_by_field_id={"c": _v("c", bad)},
            )

    # Required missing BOOLEAN rejected
    with pytest.raises(ValidationError, match="Required field"):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=[_cb("c", "req_cb", 100, 150, 114, 164, required=True)],
            values_by_field_id={},
        )

    # Mixed rendering: AcroForm checkbox + pdf_bbox checkbox + pdf_bbox text
    mixed_b = render_pdf_document(
        source_bytes=source_bytes,
        fields=[
            _f("a1", "acro_chk", "BOOLEAN", {"pdfFieldName": "acro_chk"}),
            _cb("b1", "bbox_cb", 100, 150, 120, 170),
            _f(
                "t1",
                "name",
                "TEXT",
                {
                    "mappingType": "pdf_bbox",
                    "page": 1,
                    "x0": 100,
                    "y0": 108,
                    "x1": 280,
                    "y1": 130,
                    "labelText": "Name",
                },
            ),
        ],
        values_by_field_id={
            "a1": _v("a1", True),
            "b1": _v("b1", True),
            "t1": _v("t1", "Riya Kapoor"),
        },
    )
    out = pymupdf.open(stream=mixed_b, filetype="pdf")
    try:
        assert "Riya Kapoor" in out[0].get_text("text")
        assert len(list(out[0].get_drawings() or [])) == baseline_drawings + 1
    finally:
        out.close()

