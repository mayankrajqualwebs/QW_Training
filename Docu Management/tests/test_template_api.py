"""
Phase 1 API Tests — Template Management
=======================================
End-to-end FastAPI TestClient integration tests against TEST_DATABASE_URL
(with S3 storage mocked) covering template upload, CRUD, field validation,
RBAC (OWNER/ADMIN vs DEVELOPER/VIEWER vs Platform ADMIN), versioning,
publishing immutability, archival, and cross-project/org isolation.
"""

from __future__ import annotations

from io import BytesIO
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


DOCX_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_CT = "application/pdf"


def _make_docx_bytes(text: str = "Hello {{client_name}} on {{effective_date}}") -> bytes:
    doc = docx.Document()
    doc.add_paragraph(text)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_fillable_pdf_bytes(field_names: list[str] | None = None) -> bytes:
    pdf = pymupdf.open()
    page = pdf.new_page()
    for idx, name in enumerate(field_names or ["ClientName", "EffectiveDate"]):
        widget = pymupdf.Widget()
        widget.field_name = name
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.rect = pymupdf.Rect(50, 50 + idx * 40, 250, 80 + idx * 40)
        page.add_widget(widget)
    buf = BytesIO()
    pdf.save(buf)
    pdf.close()
    return buf.getvalue()


def _make_flat_pdf_bytes() -> bytes:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((50, 50), "Non-fillable PDF")
    buf = BytesIO()
    pdf.save(buf)
    pdf.close()
    return buf.getvalue()


@pytest.fixture
def api_env():
    """Provision real test users/orgs/projects in TEST_DATABASE_URL and clean up."""
    import asyncio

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
                    "email": f"owner_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            admin = await db.user.create(
                data={
                    "email": f"admin_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            dev = await db.user.create(
                data={
                    "email": f"dev_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            viewer = await db.user.create(
                data={
                    "email": f"viewer_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            platform_admin = await db.user.create(
                data={
                    "email": f"padmin_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "ADMIN",
                }
            )

            org1 = await db.organization.create(
                data={
                    "name": f"Org1 {suffix}",
                    "slug": f"org1-{suffix}",
                    "createdById": owner.id,
                }
            )
            org2 = await db.organization.create(
                data={
                    "name": f"Org2 {suffix}",
                    "slug": f"org2-{suffix}",
                    "createdById": owner.id,
                }
            )

            for u, role in [
                (owner, "OWNER"),
                (admin, "ADMIN"),
                (dev, "DEVELOPER"),
                (viewer, "VIEWER"),
            ]:
                await db.membership.create(
                    data={
                        "userId": u.id,
                        "organizationId": org1.id,
                        "role": role,
                    }
                )

            proj1 = await db.project.create(
                data={
                    "name": f"Proj1 {suffix}",
                    "slug": f"proj1-{suffix}",
                    "organizationId": org1.id,
                }
            )
            proj2 = await db.project.create(
                data={
                    "name": f"Proj2 {suffix}",
                    "slug": f"proj2-{suffix}",
                    "organizationId": org2.id,
                }
            )

            state.update(
                {
                    "owner": owner,
                    "admin": admin,
                    "dev": dev,
                    "viewer": viewer,
                    "platform_admin": platform_admin,
                    "org1": org1,
                    "org2": org2,
                    "proj1": proj1,
                    "proj2": proj2,
                }
            )
        finally:
            await db.disconnect()

    async def _teardown():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            for org_key in ("org1", "org2"):
                org = state[org_key]
                await db.documenttemplate.delete_many(where={"organizationId": org.id})
            for proj_key in ("proj1", "proj2"):
                proj = state[proj_key]
                await db.projectfile.delete_many(where={"projectId": proj.id})
            for org_key in ("org1", "org2"):
                await db.organization.delete(where={"id": state[org_key].id})
            for user_key in ("owner", "admin", "dev", "viewer", "platform_admin"):
                await db.user.delete(where={"id": state[user_key].id})
        finally:
            await db.disconnect()

    asyncio.run(_setup())
    original_override = app.dependency_overrides.get(get_current_user)
    state["current_user"] = state["owner"]
    app.dependency_overrides[get_current_user] = lambda: state["current_user"]

    try:
        with TestClient(app) as client:
            state["client"] = client
            yield state
    finally:
        if original_override is None:
            app.dependency_overrides.pop(get_current_user, None)
        else:
            app.dependency_overrides[get_current_user] = original_override
        asyncio.run(_teardown())


def test_upload_source_create_configure_publish_and_immutability(api_env):
    client: TestClient = api_env["client"]
    proj1_id = api_env["proj1"].id

    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        # 1. Accept valid flat PDF without AcroForm fields with empty detections (prepares for PDF-1B)
        flat_res = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "FILLABLE_PDF"},
            files={"file": ("flat.pdf", _make_flat_pdf_bytes(), PDF_CT)},
        )
        assert flat_res.status_code == 201
        assert flat_res.json()["detectedFields"] == []
        assert flat_res.json()["detectedFieldDetails"] == []

        # 2. Upload valid DOCX
        up_res = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "DOCX"},
            files={"file": ("nda.docx", _make_docx_bytes(), DOCX_CT)},
        )
        assert up_res.status_code == 201
        up_data = up_res.json()
        assert up_data["versionNumber"] == 1
        assert "{{client_name}}" in up_data["detectedFields"]
        fv_id = up_data["fileVersionId"]

    # 3. Create template as ADMIN
    api_env["current_user"] = api_env["admin"]
    create_res = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "Mutual NDA",
            "description": "Standard NDA",
            "format": "DOCX",
            "sourceFileVersionId": fv_id,
        },
    )
    assert create_res.status_code == 201
    tpl = create_res.json()
    tpl_id = tpl["id"]
    v1_id = tpl["versions"][0]["id"]
    assert tpl["status"] == "DRAFT"
    assert tpl["versions"][0]["sourceFileVersionId"] == fv_id

    # 4. Update draft metadata
    patch_res = client.patch(
        f"/projects/{proj1_id}/templates/{tpl_id}",
        json={"description": "Updated NDA description"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["description"] == "Updated NDA description"

    # 5. Publishing without fields is rejected
    empty_pub = client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/publish"
    )
    assert empty_pub.status_code == 422

    # 6. Invalid document mappings are rejected
    bad_map = client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/fields",
        json={
            "key": "client_name",
            "label": "Client Name",
            "fieldType": "TEXT",
            "questionPrompt": "What is the client name?",
            "documentMapping": {"pdfFieldName": "ClientName"},
        },
    )
    assert bad_map.status_code == 422

    bad_extra = client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/fields",
        json={
            "key": "client_name",
            "label": "Client Name",
            "fieldType": "TEXT",
            "questionPrompt": "What is the client name?",
            "documentMapping": {"placeholder": "client_name", "arbitrary": True},
        },
    )
    assert bad_extra.status_code == 422

    # 7. Add valid fields & reorder
    f1_res = client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/fields",
        json={
            "key": "client_name",
            "label": "Client Name",
            "fieldType": "TEXT",
            "required": True,
            "orderIndex": 0,
            "questionPrompt": "What is the client legal name?",
            "documentMapping": {"placeholder": "client_name"},
        },
    )
    assert f1_res.status_code == 201
    f1_id = f1_res.json()["id"]
    assert f1_res.json()["documentMapping"] == {"placeholder": "{{client_name}}"}

    f2_res = client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/fields",
        json={
            "key": "entity_type",
            "label": "Entity Type",
            "fieldType": "SELECT",
            "required": True,
            "orderIndex": 1,
            "questionPrompt": "Select entity type",
            "validationRules": {"options": ["LLC", "Corp"]},
            "documentMapping": {"placeholder": "{{entity_type}}"},
        },
    )
    assert f2_res.status_code == 201
    f2_id = f2_res.json()["id"]

    reorder_res = client.put(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/fields/reorder",
        json={"fieldIds": [f2_id, f1_id]},
    )
    assert reorder_res.status_code == 200
    assert [f["id"] for f in reorder_res.json()] == [f2_id, f1_id]

    # 8. Publish v1 (S3-backed DOCX verification)
    docx_bytes = _make_docx_bytes("Hello {{client_name}} {{entity_type}}")
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_bytes),
    ):
        pub_res = client.post(
            f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/publish"
        )
    assert pub_res.status_code == 200
    pub_tpl = pub_res.json()
    assert pub_tpl["status"] == "PUBLISHED"
    assert pub_tpl["publishedVersionId"] == v1_id

    # 9. Published version is immutable
    mut_res = client.patch(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/fields/{f1_id}",
        json={"label": "Mutated"},
    )
    assert mut_res.status_code == 409

    # 10. Create v2 draft from published template (cloning fields) and publish v2
    v2_res = client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions",
        json={},
    )
    assert v2_res.status_code == 201
    v2 = v2_res.json()
    assert v2["versionNumber"] == 2
    assert v2["status"] == "DRAFT"
    assert len(v2["fields"]) == 2

    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_bytes),
    ):
        pub_v2_res = client.post(
            f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v2['id']}/publish"
        )
    assert pub_v2_res.status_code == 200
    assert pub_v2_res.json()["publishedVersionId"] == v2["id"]

    # 11. Archive template
    arch_res = client.post(f"/projects/{proj1_id}/templates/{tpl_id}/archive")
    assert arch_res.status_code == 200
    assert arch_res.json()["status"] == "ARCHIVED"

    # Archived template blocks new versions
    v3_res = client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions",
        json={},
    )
    assert v3_res.status_code == 409


def test_rbac_platform_admin_non_bypass_and_cross_org_isolation(api_env):
    client: TestClient = api_env["client"]
    proj1_id = api_env["proj1"].id
    proj2_id = api_env["proj2"].id

    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up_res = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "FILLABLE_PDF"},
            files={"file": ("form.pdf", _make_fillable_pdf_bytes(), PDF_CT)},
        )
        assert up_res.status_code == 201
        fv_id = up_res.json()["fileVersionId"]

    # VIEWER & DEVELOPER cannot upload, create, edit, or archive
    for non_manager in (api_env["viewer"], api_env["dev"]):
        api_env["current_user"] = non_manager
        res = client.post(
            f"/projects/{proj1_id}/templates",
            json={
                "name": "Unauthorized Template",
                "format": "FILLABLE_PDF",
                "sourceFileVersionId": fv_id,
            },
        )
        assert res.status_code == 403

    # Platform ADMIN without org membership cannot access project templates
    api_env["current_user"] = api_env["platform_admin"]
    padmin_list = client.get(f"/projects/{proj1_id}/templates")
    assert padmin_list.status_code == 403

    # OWNER creates a draft template in proj1
    api_env["current_user"] = api_env["owner"]
    draft_tpl = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "Onboarding PDF",
            "format": "FILLABLE_PDF",
            "sourceFileVersionId": fv_id,
        },
    ).json()
    draft_id = draft_tpl["id"]
    draft_v1_id = draft_tpl["versions"][0]["id"]

    # Cross-project sourceFileVersionId is rejected
    cross_res = client.post(
        f"/projects/{proj2_id}/templates",
        json={
            "name": "Cross Project",
            "format": "FILLABLE_PDF",
            "sourceFileVersionId": fv_id,
        },
    )
    assert cross_res.status_code == 403

    # VIEWER cannot see DRAFT template
    api_env["current_user"] = api_env["viewer"]
    assert client.get(f"/projects/{proj1_id}/templates/{draft_id}").status_code == 403
    assert client.get(f"/projects/{proj1_id}/templates").json()["total"] == 0

    # OWNER adds AcroForm field and publishes
    api_env["current_user"] = api_env["owner"]
    add_field = client.post(
        f"/projects/{proj1_id}/templates/{draft_id}/versions/{draft_v1_id}/fields",
        json={
            "key": "client_name",
            "label": "Client Name",
            "fieldType": "TEXT",
            "questionPrompt": "Client name?",
            "documentMapping": {"pdfFieldName": "ClientName"},
        },
    )
    assert add_field.status_code == 201
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=_make_fillable_pdf_bytes()),
    ):
        pub = client.post(
            f"/projects/{proj1_id}/templates/{draft_id}/versions/{draft_v1_id}/publish"
        )
    assert pub.status_code == 200

    # DEVELOPER & VIEWER can now view/list the PUBLISHED template
    for member in (api_env["dev"], api_env["viewer"]):
        api_env["current_user"] = member
        list_res = client.get(f"/projects/{proj1_id}/templates")
        assert list_res.status_code == 200
        assert list_res.json()["total"] == 1
        get_res = client.get(f"/projects/{proj1_id}/templates/{draft_id}")
        assert get_res.status_code == 200
        assert get_res.json()["publishedVersion"]["id"] == draft_v1_id

    # Cross-org GET returns 403
    api_env["current_user"] = api_env["owner"]
    assert client.get(f"/projects/{proj2_id}/templates/{draft_id}").status_code == 403


def test_publish_time_s3_mapping_verification_and_failure_cases(api_env):
    import asyncio

    client: TestClient = api_env["client"]
    proj1_id = api_env["proj1"].id
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")

    docx_bytes = _make_docx_bytes("Agreement for {{client_name}}")
    pdf_bytes = _make_fillable_pdf_bytes(["ClientName"])

    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up_docx = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "DOCX"},
            files={"file": ("doc.docx", docx_bytes, DOCX_CT)},
        ).json()
        up_pdf = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "FILLABLE_PDF"},
            files={"file": ("form.pdf", pdf_bytes, PDF_CT)},
        ).json()

    # Create DOCX and PDF templates
    docx_tpl = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "DOCX Verify",
            "format": "DOCX",
            "sourceFileVersionId": up_docx["fileVersionId"],
        },
    ).json()
    docx_v1 = docx_tpl["versions"][0]["id"]

    pdf_tpl = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "PDF Verify",
            "format": "FILLABLE_PDF",
            "sourceFileVersionId": up_pdf["fileVersionId"],
        },
    ).json()
    pdf_v1 = pdf_tpl["versions"][0]["id"]

    # Add missing placeholder to DOCX and missing AcroForm field to PDF
    docx_bad_field = client.post(
        f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/fields",
        json={
            "key": "missing_ph",
            "label": "Missing",
            "fieldType": "TEXT",
            "questionPrompt": "Missing?",
            "documentMapping": {"placeholder": "does_not_exist"},
        },
    ).json()
    pdf_bad_field = client.post(
        f"/projects/{proj1_id}/templates/{pdf_tpl['id']}/versions/{pdf_v1}/fields",
        json={
            "key": "missing_pdf",
            "label": "Missing PDF",
            "fieldType": "TEXT",
            "questionPrompt": "Missing?",
            "documentMapping": {"pdfFieldName": "NoSuchPdfField"},
        },
    ).json()

    # 1. Missing DOCX placeholder -> 422
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_bytes),
    ):
        res_docx_fail = client.post(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/publish"
        )
    assert res_docx_fail.status_code == 422
    assert "{{does_not_exist}}" in res_docx_fail.json()["detail"]

    # 2. Missing PDF AcroForm field -> 422
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=pdf_bytes),
    ):
        res_pdf_fail = client.post(
            f"/projects/{proj1_id}/templates/{pdf_tpl['id']}/versions/{pdf_v1}/publish"
        )
    assert res_pdf_fail.status_code == 422
    assert "NoSuchPdfField" in res_pdf_fail.json()["detail"]

    # 3. S3 download failure -> 503
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(side_effect=RuntimeError("S3 timeout")),
    ):
        res_s3_fail = client.post(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/publish"
        )
    assert res_s3_fail.status_code == 503

    # Fix fields to match actual document targets
    client.patch(
        f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/fields/{docx_bad_field['id']}",
        json={"documentMapping": {"placeholder": "client_name"}},
    )
    client.patch(
        f"/projects/{proj1_id}/templates/{pdf_tpl['id']}/versions/{pdf_v1}/fields/{pdf_bad_field['id']}",
        json={"documentMapping": {"pdfFieldName": "ClientName"}},
    )

    async def _count_files_and_versions():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            files = await db.projectfile.count(where={"projectId": proj1_id})
            fvs = await db.fileversion.count(
                where={"file": {"projectId": proj1_id}}
            )
            return files, fvs
        finally:
            await db.disconnect()

    before_files, before_fvs = asyncio.run(_count_files_and_versions())

    # 4. Valid DOCX & PDF publish succeed and do not create ProjectFile/FileVersion records
    get_docx_mock = AsyncMock(return_value=docx_bytes)
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=get_docx_mock,
    ):
        ok_docx = client.post(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/publish"
        )
    assert ok_docx.status_code == 200
    assert get_docx_mock.await_count == 1

    get_pdf_mock = AsyncMock(return_value=pdf_bytes)
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=get_pdf_mock,
    ):
        ok_pdf = client.post(
            f"/projects/{proj1_id}/templates/{pdf_tpl['id']}/versions/{pdf_v1}/publish"
        )
    assert ok_pdf.status_code == 200
    assert get_pdf_mock.await_count == 1

    after_files, after_fvs = asyncio.run(_count_files_and_versions())
    assert (after_files, after_fvs) == (before_files, before_fvs)


def test_get_version_detected_fields_and_permissions(api_env):
    import asyncio

    client: TestClient = api_env["client"]
    proj1_id = api_env["proj1"].id
    proj2_id = api_env["proj2"].id
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")

    docx_bytes = _make_docx_bytes(
        "Hello {{employee_name}}, contact {{contact_no}} on {{start_date}}"
    )
    pdf_bytes = _make_fillable_pdf_bytes(["FullName", "EmailAddress"])

    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up_docx = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "DOCX"},
            files={"file": ("offer.docx", docx_bytes, DOCX_CT)},
        ).json()
        up_pdf = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "FILLABLE_PDF"},
            files={"file": ("intake.pdf", pdf_bytes, PDF_CT)},
        ).json()

    docx_tpl = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "DOCX Detected Test",
            "format": "DOCX",
            "sourceFileVersionId": up_docx["fileVersionId"],
        },
    ).json()
    docx_v1 = docx_tpl["versions"][0]["id"]

    pdf_tpl = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "PDF Detected Test",
            "format": "FILLABLE_PDF",
            "sourceFileVersionId": up_pdf["fileVersionId"],
        },
    ).json()
    pdf_v1 = pdf_tpl["versions"][0]["id"]

    async def _count_files_and_versions():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            files = await db.projectfile.count(where={"projectId": proj1_id})
            fvs = await db.fileversion.count(
                where={"file": {"projectId": proj1_id}}
            )
            return files, fvs
        finally:
            await db.disconnect()

    before_files, before_fvs = asyncio.run(_count_files_and_versions())

    # 1. OWNER can inspect DOCX & PDF versions without DB/S3 mutations
    upload_mock = AsyncMock()
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_bytes),
    ), patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=upload_mock,
    ):
        res_owner_docx = client.get(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/detected-fields"
        )
    assert res_owner_docx.status_code == 200
    assert res_owner_docx.json()["detectedFields"] == [
        "{{employee_name}}",
        "{{contact_no}}",
        "{{start_date}}",
    ]
    assert upload_mock.await_count == 0

    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=pdf_bytes),
    ):
        res_owner_pdf = client.get(
            f"/projects/{proj1_id}/templates/{pdf_tpl['id']}/versions/{pdf_v1}/detected-fields"
        )
    assert res_owner_pdf.status_code == 200
    assert res_owner_pdf.json()["detectedFields"] == ["FullName", "EmailAddress"]

    after_files, after_fvs = asyncio.run(_count_files_and_versions())
    assert (after_files, after_fvs) == (before_files, before_fvs)

    # 2. Organization ADMIN can inspect
    api_env["current_user"] = api_env["admin"]
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_bytes),
    ):
        res_admin = client.get(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/detected-fields"
        )
    assert res_admin.status_code == 200

    # 3. DEVELOPER, VIEWER, and Platform ADMIN without org membership are rejected (403)
    for role_key in ("dev", "viewer", "platform_admin"):
        api_env["current_user"] = api_env[role_key]
        res_denied = client.get(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/detected-fields"
        )
        assert res_denied.status_code == 403

    # 4. Cross-org project -> 403; wrong template / version combinations -> 404
    api_env["current_user"] = api_env["owner"]
    assert (
        client.get(
            f"/projects/{proj2_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/detected-fields"
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/projects/{proj1_id}/templates/nonexistent-tpl/versions/{docx_v1}/detected-fields"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{pdf_v1}/detected-fields"
        ).status_code
        == 404
    )

    # 5. S3 download failure -> 503
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(side_effect=RuntimeError("S3 unavailable")),
    ):
        res_s3_err = client.get(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/detected-fields"
        )
    assert res_s3_err.status_code == 503

    # 6. Publishing still rejects nonexistent mappings
    client.post(
        f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/fields",
        json={
            "key": "nonexistent_field",
            "label": "Nonexistent",
            "fieldType": "TEXT",
            "questionPrompt": "Missing?",
            "documentMapping": {"placeholder": "missing_placeholder"},
        },
    )
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_bytes),
    ):
        res_pub_fail = client.post(
            f"/projects/{proj1_id}/templates/{docx_tpl['id']}/versions/{docx_v1}/publish"
        )
    assert res_pub_fail.status_code == 422
    assert "{{missing_placeholder}}" in res_pub_fail.json()["detail"]


def test_get_version_source_url_permissions_and_validation(api_env):
    client: TestClient = api_env["client"]
    proj1_id = api_env["proj1"].id
    proj2_id = api_env["proj2"].id

    pdf_bytes = _make_fillable_pdf_bytes(["ClientName"])
    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up_pdf = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "FILLABLE_PDF"},
            files={"file": ("source_url_test.pdf", pdf_bytes, PDF_CT)},
        ).json()

    tpl = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "Source URL Test",
            "format": "FILLABLE_PDF",
            "sourceFileVersionId": up_pdf["fileVersionId"],
        },
    ).json()
    v1_id = tpl["versions"][0]["id"]

    # OWNER and organization ADMIN succeed
    for role_key in ("owner", "admin"):
        api_env["current_user"] = api_env[role_key]
        with patch(
            "app.services.template_service.storage_service.generate_download_url",
            new=AsyncMock(return_value="https://signed.example.com/test.pdf"),
        ):
            res = client.get(
                f"/projects/{proj1_id}/templates/{tpl['id']}/versions/{v1_id}/source-url"
            )
        assert res.status_code == 200
        assert res.json()["downloadUrl"] == "https://signed.example.com/test.pdf"

    # DEVELOPER, VIEWER, and Platform ADMIN without org membership are rejected (403)
    for role_key in ("dev", "viewer", "platform_admin"):
        api_env["current_user"] = api_env[role_key]
        res = client.get(
            f"/projects/{proj1_id}/templates/{tpl['id']}/versions/{v1_id}/source-url"
        )
        assert res.status_code == 403

    # Cross-org project -> 403; invalid template/version -> 404
    api_env["current_user"] = api_env["owner"]
    assert (
        client.get(
            f"/projects/{proj2_id}/templates/{tpl['id']}/versions/{v1_id}/source-url"
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/projects/{proj1_id}/templates/missing-tpl/versions/{v1_id}/source-url"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/projects/{proj1_id}/templates/{tpl['id']}/versions/missing-ver/source-url"
        ).status_code
        == 404
    )
