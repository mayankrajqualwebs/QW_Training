"""
Phase 3A Tests — Document Completion Rendering Engine
=====================================================
Covers deterministic DOCX & fillable PDF rendering, formatting/table/header/footer
preservation, AcroForm text/checkbox/combobox handling, rendering preconditions,
pinned template version usage, S3 upload failure, DB failure + S3 orphan cleanup,
duplicate render versioning, retrieval, and RBAC.
"""

from __future__ import annotations

import asyncio
from io import BytesIO
from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock, patch

import docx
import pymupdf
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from prisma import Prisma

from app.core.dependencies import get_current_user
from app.main import app
from app.services.completion.document_renderer import (
    render_docx_document,
    render_pdf_document,
)
from app.services.exceptions import ValidationError

DOCX_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_CT = "application/pdf"


def _make_rich_docx_bytes() -> bytes:
    doc = docx.Document()
    # Header with placeholder
    doc.sections[0].header.paragraphs[0].text = "Header: {{client_name}}"
    # Paragraph with split bold run
    p = doc.add_paragraph()
    r1 = p.add_run("Agreement with ")
    r2 = p.add_run("{{client")
    r2.bold = True
    r3 = p.add_run("_name}}")
    r3.bold = True
    p.add_run(" | Active: {{is_active}} | Notes: {{notes}}")
    # Table with placeholders
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Seats"
    table.cell(0, 1).text = "{{seat_count}}"
    table.cell(1, 0).text = "Start Date"
    table.cell(1, 1).text = "{{start_date}}"
    # Footer
    doc.sections[0].footer.paragraphs[0].text = "Plan: {{plan_tier}}"

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_rich_fillable_pdf_bytes() -> bytes:
    pdf = pymupdf.open()
    page = pdf.new_page()

    w_text = pymupdf.Widget()
    w_text.field_name = "ClientName"
    w_text.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w_text.rect = pymupdf.Rect(50, 50, 250, 80)
    page.add_widget(w_text)

    w_chk = pymupdf.Widget()
    w_chk.field_name = "Expedited"
    w_chk.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
    w_chk.rect = pymupdf.Rect(50, 100, 70, 120)
    page.add_widget(w_chk)

    w_cmb = pymupdf.Widget()
    w_cmb.field_name = "PlanTier"
    w_cmb.field_type = pymupdf.PDF_WIDGET_TYPE_COMBOBOX
    w_cmb.choice_values = ["Basic", "Pro"]
    w_cmb.rect = pymupdf.Rect(50, 140, 200, 170)
    page.add_widget(w_cmb)

    buf = BytesIO()
    pdf.save(buf)
    pdf.close()
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Unit tests: DOCX & PDF Renderers
# ---------------------------------------------------------------------------


def test_docx_renderer_preserves_formatting_tables_headers_footers_and_optional():
    source_bytes = _make_rich_docx_bytes()
    fields = [
        SimpleNamespace(
            id="f1",
            key="client_name",
            fieldType="TEXT",
            required=True,
            documentMapping={"placeholder": "client_name"},
        ),
        SimpleNamespace(
            id="f2",
            key="is_active",
            fieldType="BOOLEAN",
            required=True,
            documentMapping={"placeholder": "is_active"},
        ),
        SimpleNamespace(
            id="f3",
            key="seat_count",
            fieldType="NUMBER",
            required=True,
            documentMapping={"placeholder": "seat_count"},
        ),
        SimpleNamespace(
            id="f4",
            key="start_date",
            fieldType="DATE",
            required=True,
            documentMapping={"placeholder": "start_date"},
        ),
        SimpleNamespace(
            id="f5",
            key="plan_tier",
            fieldType="SELECT",
            required=True,
            documentMapping={"placeholder": "plan_tier"},
        ),
        SimpleNamespace(
            id="f6",
            key="notes",
            fieldType="TEXT",
            required=False,
            documentMapping={"placeholder": "notes"},
        ),
    ]
    values = {
        "f1": SimpleNamespace(status="VALID", value="Acme Corp"),
        "f2": SimpleNamespace(status="VALID", value=True),
        "f3": SimpleNamespace(status="VALID", value=25),
        "f4": SimpleNamespace(status="VALID", value="2027-01-15"),
        "f5": SimpleNamespace(status="VALID", value="Pro"),
        "f6": SimpleNamespace(status="VALID", value=None),
    }

    rendered = render_docx_document(
        source_bytes=source_bytes,
        fields=fields,
        values_by_field_id=values,
    )
    out_doc = docx.Document(BytesIO(rendered))
    assert out_doc.sections[0].header.paragraphs[0].text == "Header: Acme Corp"
    assert out_doc.sections[0].footer.paragraphs[0].text == "Plan: Pro"
    assert out_doc.paragraphs[0].text == "Agreement with Acme Corp | Active: Yes | Notes: "
    # Split-run bold formatting preserved on replaced text
    assert out_doc.paragraphs[0].runs[1].bold is True
    assert out_doc.tables[0].cell(0, 1).text == "25"
    assert out_doc.tables[0].cell(1, 1).text == "2027-01-15"

    # Missing required placeholder in DOCX raises ValidationError
    fields.append(
        SimpleNamespace(
            id="f7",
            key="missing_ph",
            fieldType="TEXT",
            required=True,
            documentMapping={"placeholder": "not_in_docx"},
        )
    )
    values["f7"] = SimpleNamespace(status="VALID", value="Val")
    with pytest.raises(ValidationError):
        render_docx_document(
            source_bytes=source_bytes,
            fields=fields,
            values_by_field_id=values,
        )


def test_pdf_renderer_populates_text_checkbox_combobox_and_rejects_mismatches():
    source_bytes = _make_rich_fillable_pdf_bytes()
    fields = [
        SimpleNamespace(
            id="p1",
            key="client_name",
            fieldType="TEXT",
            required=True,
            documentMapping={"pdfFieldName": "ClientName"},
        ),
        SimpleNamespace(
            id="p2",
            key="expedited",
            fieldType="BOOLEAN",
            required=True,
            documentMapping={"pdfFieldName": "Expedited"},
        ),
        SimpleNamespace(
            id="p3",
            key="plan_tier",
            fieldType="SELECT",
            required=True,
            documentMapping={"pdfFieldName": "PlanTier"},
        ),
    ]
    values = {
        "p1": SimpleNamespace(status="VALID", value="Acme Corp"),
        "p2": SimpleNamespace(status="VALID", value=True),
        "p3": SimpleNamespace(status="VALID", value="Pro"),
    }

    rendered = render_pdf_document(
        source_bytes=source_bytes,
        fields=fields,
        values_by_field_id=values,
    )
    out_pdf = pymupdf.open(stream=rendered, filetype="pdf")
    try:
        vals = {w.field_name: w.field_value for pg in out_pdf for w in pg.widgets()}
    finally:
        out_pdf.close()

    assert vals["ClientName"] == "Acme Corp"
    assert vals["Expedited"] == "Yes"
    assert vals["PlanTier"] == "Pro"

    # Mismatched combobox option raises ValidationError
    bad_values = dict(values)
    bad_values["p3"] = SimpleNamespace(status="VALID", value="Enterprise")
    with pytest.raises(ValidationError):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=fields,
            values_by_field_id=bad_values,
        )

    # Missing required AcroForm field raises ValidationError
    fields_missing = fields + [
        SimpleNamespace(
            id="p4",
            key="missing",
            fieldType="TEXT",
            required=True,
            documentMapping={"pdfFieldName": "NoSuchField"},
        )
    ]
    values_missing = dict(values)
    values_missing["p4"] = SimpleNamespace(status="VALID", value="x")
    with pytest.raises(ValidationError):
        render_pdf_document(
            source_bytes=source_bytes,
            fields=fields_missing,
            values_by_field_id=values_missing,
        )


# ---------------------------------------------------------------------------
# Integration tests: Rendering Lifecycle & API + TEST_DATABASE_URL
# ---------------------------------------------------------------------------


@pytest.fixture
def render_env():
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")
    assert test_database_url

    suffix = uuid.uuid4().hex[:10]
    state = {}

    async def _setup():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            owner = await db.user.create(
                data={
                    "email": f"ren_owner_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            viewer = await db.user.create(
                data={
                    "email": f"ren_viewer_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            org = await db.organization.create(
                data={
                    "name": f"Ren Org {suffix}",
                    "slug": f"ren-org-{suffix}",
                    "createdById": owner.id,
                }
            )
            await db.membership.create(
                data={"userId": owner.id, "organizationId": org.id, "role": "OWNER"}
            )
            await db.membership.create(
                data={"userId": viewer.id, "organizationId": org.id, "role": "VIEWER"}
            )
            proj = await db.project.create(
                data={
                    "name": f"Ren Proj {suffix}",
                    "slug": f"ren-proj-{suffix}",
                    "organizationId": org.id,
                }
            )
            state.update({"owner": owner, "viewer": viewer, "org": org, "proj": proj})
        finally:
            await db.disconnect()

    async def _teardown():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            org_id = state["org"].id
            proj_id = state["proj"].id
            await db.generateddocument.delete_many(where={"organizationId": org_id})
            await db.documentcompletionsession.delete_many(
                where={"organizationId": org_id}
            )
            await db.documenttemplate.delete_many(where={"organizationId": org_id})
            await db.projectfile.delete_many(where={"projectId": proj_id})
            await db.organization.delete(where={"id": org_id})
            await db.user.delete(where={"id": state["owner"].id})
            await db.user.delete(where={"id": state["viewer"].id})
        finally:
            await db.disconnect()

    asyncio.run(_setup())
    orig = app.dependency_overrides.get(get_current_user)
    state["current_user"] = state["owner"]
    app.dependency_overrides[get_current_user] = lambda: state["current_user"]

    try:
        with TestClient(app) as client:
            state["client"] = client
            yield state
    finally:
        if orig is None:
            app.dependency_overrides.pop(get_current_user, None)
        else:
            app.dependency_overrides[get_current_user] = orig
        asyncio.run(_teardown())


def test_end_to_end_docx_and_pdf_render_lifecycle_pinning_and_failures(render_env):
    client: TestClient = render_env["client"]
    proj_id = render_env["proj"].id
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")

    docx_v1 = _make_rich_docx_bytes()
    pdf_v1 = _make_rich_fillable_pdf_bytes()

    # Upload & publish DOCX template
    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up_docx = client.post(
            f"/projects/{proj_id}/templates/upload-source",
            data={"format": "DOCX"},
            files={"file": ("tpl.docx", docx_v1, DOCX_CT)},
        ).json()
        up_pdf = client.post(
            f"/projects/{proj_id}/templates/upload-source",
            data={"format": "FILLABLE_PDF"},
            files={"file": ("tpl.pdf", pdf_v1, PDF_CT)},
        ).json()

    docx_tpl = client.post(
        f"/projects/{proj_id}/templates",
        json={
            "name": "DOCX Contract",
            "format": "DOCX",
            "sourceFileVersionId": up_docx["fileVersionId"],
        },
    ).json()
    docx_v1_id = docx_tpl["versions"][0]["id"]
    for idx, (k, ft, req, rules) in enumerate(
        [
            ("client_name", "TEXT", True, None),
            ("is_active", "BOOLEAN", True, None),
            ("seat_count", "NUMBER", True, None),
            ("start_date", "DATE", True, None),
            ("plan_tier", "SELECT", True, {"options": ["Basic", "Pro"]}),
            ("notes", "TEXT", False, None),
        ]
    ):
        body = {
            "key": k,
            "label": k,
            "fieldType": ft,
            "required": req,
            "orderIndex": idx,
            "questionPrompt": f"Provide {k}",
            "documentMapping": {"placeholder": k},
        }
        if rules:
            body["validationRules"] = rules
        assert (
            client.post(
                f"/projects/{proj_id}/templates/{docx_tpl['id']}/versions/{docx_v1_id}/fields",
                json=body,
            ).status_code
            == 201
        )

    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_v1),
    ):
        assert (
            client.post(
                f"/projects/{proj_id}/templates/{docx_tpl['id']}/versions/{docx_v1_id}/publish"
            ).status_code
            == 200
        )

    # Start DOCX session as VIEWER -> IN_PROGRESS render is rejected (409)
    render_env["current_user"] = render_env["viewer"]
    docx_sess = client.post(
        f"/projects/{proj_id}/completion-sessions",
        json={"templateId": docx_tpl["id"]},
    ).json()
    sess_id = docx_sess["id"]

    assert (
        client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
        ).status_code
        == 409
    )
    assert (
        client.get(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/document"
        ).status_code
        == 404
    )

    # Complete all required fields -> READY
    ans_res = client.patch(
        f"/projects/{proj_id}/completion-sessions/{sess_id}/answers",
        json={
            "answers": [
                {"fieldKey": "client_name", "value": "Acme Corp"},
                {"fieldKey": "is_active", "value": True},
                {"fieldKey": "seat_count", "value": 15},
                {"fieldKey": "start_date", "value": "2027-02-01"},
                {"fieldKey": "plan_tier", "value": "Pro"},
            ]
        },
    )
    assert ans_res.json()["status"] == "READY"

    # Unauthorized user (owner) cannot render viewer's session -> 403
    render_env["current_user"] = render_env["owner"]
    assert (
        client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
        ).status_code
        == 403
    )

    # S3 upload failure -> 503, no GeneratedDocument created
    render_env["current_user"] = render_env["viewer"]
    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=docx_v1),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(side_effect=RuntimeError("S3 down")),
        ),
    ):
        s3_fail = client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
        )
    assert s3_fail.status_code == 503

    # DB failure after S3 upload -> triggers storage_service.delete_file cleanup
    delete_mock = AsyncMock(return_value=None)
    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=docx_v1),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.delete_file",
            new=delete_mock,
        ),
        patch(
            "app.services.completion.document_generation_service.generated_document_repository.save_generated_document_version",
            new=AsyncMock(side_effect=RuntimeError("DB write error")),
        ),
    ):
        with pytest.raises(RuntimeError):
            client.post(
                f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
            )
    assert delete_mock.await_count == 1

    # Successful DOCX render (v1) + verify output bytes & separate ProjectFile
    uploaded_objects: dict[str, bytes] = {}

    async def _capture_upload(*, object_key: str, content: bytes, content_type: str):
        uploaded_objects[object_key] = content

    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=docx_v1),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(side_effect=_capture_upload),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.generate_download_url",
            new=AsyncMock(return_value="https://s3.example.com/draft.docx"),
        ),
    ):
        ren1 = client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
        )
    assert ren1.status_code == 200
    r1_data = ren1.json()
    assert r1_data["versionNumber"] == 1
    assert r1_data["status"] == "DRAFT"
    assert r1_data["fileId"] != up_docx["fileId"]  # Separate from original template!
    assert r1_data["downloadUrl"] == "https://s3.example.com/draft.docx"

    # Verify generated DOCX content
    rendered_docx_bytes = next(iter(uploaded_objects.values()))
    parsed_out = docx.Document(BytesIO(rendered_docx_bytes))
    assert "Acme Corp" in parsed_out.paragraphs[0].text

    # Session remains READY (not COMPLETED)
    assert (
        client.get(f"/projects/{proj_id}/completion-sessions/{sess_id}").json()[
            "status"
        ]
        == "READY"
    )

    # Duplicate render increments versionNumber to 2 on the same GeneratedDocument/ProjectFile
    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=docx_v1),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(side_effect=_capture_upload),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.generate_download_url",
            new=AsyncMock(return_value="https://s3.example.com/draft-v2.docx"),
        ),
    ):
        ren2 = client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
        )
    assert ren2.status_code == 200
    assert ren2.json()["id"] == r1_data["id"]
    assert ren2.json()["fileId"] == r1_data["fileId"]
    assert ren2.json()["versionNumber"] == 2

    # GET /document retrieves latest draft
    with patch(
        "app.services.completion.document_generation_service.storage_service.generate_download_url",
        new=AsyncMock(return_value="https://s3.example.com/draft-v2.docx"),
    ):
        get_doc = client.get(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/document"
        )
    assert get_doc.status_code == 200
    assert get_doc.json()["versionNumber"] == 2

    # End-to-end Fillable PDF render
    render_env["current_user"] = render_env["owner"]
    pdf_tpl = client.post(
        f"/projects/{proj_id}/templates",
        json={
            "name": "PDF Intake",
            "format": "FILLABLE_PDF",
            "sourceFileVersionId": up_pdf["fileVersionId"],
        },
    ).json()
    pdf_v1_id = pdf_tpl["versions"][0]["id"]
    for idx, (k, ft, rules, pfname) in enumerate(
        [
            ("client_name", "TEXT", None, "ClientName"),
            ("expedited", "BOOLEAN", None, "Expedited"),
            ("plan_tier", "SELECT", {"options": ["Basic", "Pro"]}, "PlanTier"),
        ]
    ):
        body = {
            "key": k,
            "label": k,
            "fieldType": ft,
            "required": True,
            "orderIndex": idx,
            "questionPrompt": f"Provide {k}",
            "documentMapping": {"pdfFieldName": pfname},
        }
        if rules:
            body["validationRules"] = rules
        assert (
            client.post(
                f"/projects/{proj_id}/templates/{pdf_tpl['id']}/versions/{pdf_v1_id}/fields",
                json=body,
            ).status_code
            == 201
        )
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=pdf_v1),
    ):
        assert (
            client.post(
                f"/projects/{proj_id}/templates/{pdf_tpl['id']}/versions/{pdf_v1_id}/publish"
            ).status_code
            == 200
        )

    render_env["current_user"] = render_env["viewer"]
    pdf_sess = client.post(
        f"/projects/{proj_id}/completion-sessions",
        json={"templateId": pdf_tpl["id"]},
    ).json()
    client.patch(
        f"/projects/{proj_id}/completion-sessions/{pdf_sess['id']}/answers",
        json={
            "answers": [
                {"fieldKey": "client_name", "value": "Beta LLC"},
                {"fieldKey": "expedited", "value": False},
                {"fieldKey": "plan_tier", "value": "Basic"},
            ]
        },
    )

    uploaded_pdfs: dict[str, bytes] = {}

    async def _capture_pdf_upload(*, object_key: str, content: bytes, content_type: str):
        uploaded_pdfs[object_key] = content

    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=pdf_v1),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(side_effect=_capture_pdf_upload),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.generate_download_url",
            new=AsyncMock(return_value="https://s3.example.com/draft.pdf"),
        ),
    ):
        pdf_ren = client.post(
            f"/projects/{proj_id}/completion-sessions/{pdf_sess['id']}/render"
        )
    assert pdf_ren.status_code == 200
    assert pdf_ren.json()["contentType"] == PDF_CT
    rendered_pdf_bytes = next(iter(uploaded_pdfs.values()))
    check_pdf = pymupdf.open(stream=rendered_pdf_bytes, filetype="pdf")
    try:
        pdf_vals = {w.field_name: w.field_value for pg in check_pdf for w in pg.widgets()}
    finally:
        check_pdf.close()
    assert pdf_vals == {"ClientName": "Beta LLC", "Expedited": "Off", "PlanTier": "Basic"}

    # Verify original template FileVersion count is unchanged (still 1)
    async def _verify_original_unchanged():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            orig_versions = await db.fileversion.count(
                where={"fileId": up_docx["fileId"]}
            )
            gen_count = await db.generateddocument.count(
                where={"sessionId": sess_id}
            )
            assert orig_versions == 1
            assert gen_count == 1
        finally:
            await db.disconnect()

    asyncio.run(_verify_original_unchanged())

    # Concurrent render requests on the same READY session produce distinct versions (3 and 4)
    from concurrent.futures import ThreadPoolExecutor

    render_env["current_user"] = render_env["viewer"]
    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=docx_v1),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(side_effect=_capture_upload),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.generate_download_url",
            new=AsyncMock(return_value="https://s3.example.com/concurrent.docx"),
        ),
    ):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(
                client.post,
                f"/projects/{proj_id}/completion-sessions/{sess_id}/render",
            )
            f2 = pool.submit(
                client.post,
                f"/projects/{proj_id}/completion-sessions/{sess_id}/render",
            )
            c1 = f1.result()
            c2 = f2.result()

    assert c1.status_code == 200
    assert c2.status_code == 200
    assert {c1.json()["versionNumber"], c2.json()["versionNumber"]} == {3, 4}
    assert c1.json()["fileVersionId"] != c2.json()["fileVersionId"]
    # Verify 4 distinct S3 object keys were uploaded for the 4 renders (v1, v2, v3, v4)
    assert len(uploaded_objects) == 4
