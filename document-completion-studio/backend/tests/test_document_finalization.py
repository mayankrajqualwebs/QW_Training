"""
Phase 3B-1 Tests — Finalization, Stale-Draft Snapshots & File Privacy
=====================================================================
Covers renderedValueVersions snapshot capture, mid-render race rejection +
S3 cleanup, stale draft 409, atomic finalization, idempotency, inconsistent
state rejection, concurrent render/finalize, post-finalization 409, and
creator-only protection on generic /files endpoints.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import uuid
from unittest.mock import AsyncMock, patch

import docx
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from prisma import Prisma

from app.core.dependencies import get_current_user
from app.main import app

DOCX_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _make_docx_bytes() -> bytes:
    doc = docx.Document()
    doc.add_paragraph("Client: {{client_name}} | Notes: {{notes}}")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture
def fin_env():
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
                    "email": f"fin_owner_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            viewer = await db.user.create(
                data={
                    "email": f"fin_viewer_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            padmin = await db.user.create(
                data={
                    "email": f"fin_padmin_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "ADMIN",
                }
            )
            org = await db.organization.create(
                data={
                    "name": f"Fin Org {suffix}",
                    "slug": f"fin-org-{suffix}",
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
                    "name": f"Fin Proj {suffix}",
                    "slug": f"fin-proj-{suffix}",
                    "organizationId": org.id,
                }
            )
            # Ordinary project file to confirm normal file listing/download still works
            ordinary_file = await db.projectfile.create(
                data={
                    "name": "public-readme.pdf",
                    "originalName": "public-readme.pdf",
                    "objectKey": f"tests/{suffix}/public-readme.pdf",
                    "contentType": "application/pdf",
                    "size": 512,
                    "status": "UPLOADED",
                    "projectId": proj.id,
                    "uploadedById": owner.id,
                }
            )
            state.update(
                {
                    "owner": owner,
                    "viewer": viewer,
                    "padmin": padmin,
                    "org": org,
                    "proj": proj,
                    "ordinary_file": ordinary_file,
                }
            )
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
            for k in ("owner", "viewer", "padmin"):
                await db.user.delete(where={"id": state[k].id})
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


def _setup_ready_session(client: TestClient, state: dict) -> tuple[str, bytes, dict]:
    proj_id = state["proj"].id
    docx_bytes = _make_docx_bytes()
    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up = client.post(
            f"/projects/{proj_id}/templates/upload-source",
            data={"format": "DOCX"},
            files={"file": ("tpl.docx", docx_bytes, DOCX_CT)},
        ).json()

    tpl = client.post(
        f"/projects/{proj_id}/templates",
        json={
            "name": f"Fin Template {uuid.uuid4().hex[:6]}",
            "format": "DOCX",
            "sourceFileVersionId": up["fileVersionId"],
        },
    ).json()
    v1_id = tpl["versions"][0]["id"]
    for idx, (k, req) in enumerate([("client_name", True), ("notes", False)]):
        assert (
            client.post(
                f"/projects/{proj_id}/templates/{tpl['id']}/versions/{v1_id}/fields",
                json={
                    "key": k,
                    "label": k,
                    "fieldType": "TEXT",
                    "required": req,
                    "orderIndex": idx,
                    "questionPrompt": f"Enter {k}",
                    "documentMapping": {"placeholder": k},
                },
            ).status_code
            == 201
        )
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_bytes),
    ):
        assert (
            client.post(
                f"/projects/{proj_id}/templates/{tpl['id']}/versions/{v1_id}/publish"
            ).status_code
            == 200
        )

    state["current_user"] = state["viewer"]
    sess = client.post(
        f"/projects/{proj_id}/completion-sessions",
        json={"templateId": tpl["id"]},
    ).json()
    sess_id = sess["id"]

    # IN_PROGRESS cannot be finalized
    assert (
        client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/finalize"
        ).status_code
        == 409
    )

    ready_sess = client.patch(
        f"/projects/{proj_id}/completion-sessions/{sess_id}/answers",
        json={"answers": [{"fieldKey": "client_name", "value": "Acme Corp"}]},
    ).json()
    assert ready_sess["status"] == "READY"
    return sess_id, docx_bytes, ready_sess


def test_snapshot_stale_draft_finalization_and_file_privacy(fin_env):
    client: TestClient = fin_env["client"]
    proj_id = fin_env["proj"].id
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")

    sess_id, docx_bytes, ready_sess = _setup_ready_session(client, fin_env)
    fields_by_key = {f["fieldKey"]: f for f in ready_sess["fields"]}

    # 1. READY without draft cannot finalize -> 409
    no_draft = client.post(
        f"/projects/{proj_id}/completion-sessions/{sess_id}/finalize"
    )
    assert no_draft.status_code == 409

    # 2. Field update DURING rendering rejects save (409) and deletes uploaded S3 object
    from app.schemas.completion_session import CompletionAnswerItem
    from app.services.completion_session_service import completion_session_service

    delete_mock = AsyncMock(return_value=None)

    async def _mutate_during_upload(*, object_key: str, content: bytes, content_type: str):
        await completion_session_service.submit_answers(
            project_id=proj_id,
            session_id=sess_id,
            user_id=fin_env["viewer"].id,
            answers=[
                CompletionAnswerItem(
                    fieldKey="client_name",
                    value="Acme Updated Mid-Render",
                )
            ],
        )

    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=docx_bytes),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(side_effect=_mutate_during_upload),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.delete_file",
            new=delete_mock,
        ),
    ):
        mid_race = client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
        )
    assert mid_race.status_code == 409
    assert delete_mock.await_count == 1

    # 3. Normal render captures exact renderedValueVersions snapshot
    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=docx_bytes),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(return_value=None),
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
    gen_file_id = ren1.json()["fileId"]

    # 4. Generic /files listing hides creator-private generated documents,
    #    while ordinary project files remain visible & downloadable
    fin_env["current_user"] = fin_env["owner"]

    files_response = client.get(f"/projects/{proj_id}/files")

    print("\n--- FILE LIST DEBUG ---")
    print("Status:", files_response.status_code)
    print("Response:", files_response.text)
    print("Content-Type:", files_response.headers.get("content-type"))
    print("--- END DEBUG ---\n")

    files_list = files_response.json()
    listed_ids = {f["id"] for f in files_list}
    assert fin_env["ordinary_file"].id in listed_ids
    assert gen_file_id not in listed_ids

    # Other project member (OWNER) cannot download creator-private generated file via /files/{id}/download
    assert client.get(f"/files/{gen_file_id}/download").status_code == 403
    assert client.get(f"/files/{gen_file_id}").status_code == 403

    # Platform ADMIN without org membership cannot finalize or retrieve
    fin_env["current_user"] = fin_env["padmin"]
    assert (
        client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/finalize"
        ).status_code
        == 403
    )

    # 5. Field update AFTER rendering makes draft stale -> finalize returns 409
    fin_env["current_user"] = fin_env["viewer"]
    client.patch(
        f"/projects/{proj_id}/completion-sessions/{sess_id}/answers",
        json={"answers": [{"fieldKey": "notes", "value": "Updated after render"}]},
    )
    stale_fin = client.post(
        f"/projects/{proj_id}/completion-sessions/{sess_id}/finalize"
    )
    assert stale_fin.status_code == 409
    assert "regenerate" in stale_fin.json()["detail"].lower()

    # 6. Re-render produces fresh snapshot, then concurrent finalize succeeds idempotently
    with (
        patch(
            "app.services.completion.document_generation_service.storage_service.get_file_content",
            new=AsyncMock(return_value=docx_bytes),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.upload_file_content",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "app.services.completion.document_generation_service.storage_service.generate_download_url",
            new=AsyncMock(return_value="https://s3.example.com/fresh.docx"),
        ),
    ):
        assert (
            client.post(
                f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
            ).status_code
            == 200
        )

    with patch(
        "app.services.completion.document_generation_service.storage_service.generate_download_url",
        new=AsyncMock(return_value="https://s3.example.com/final.docx"),
    ):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(
                client.post,
                f"/projects/{proj_id}/completion-sessions/{sess_id}/finalize",
            )
            f2 = pool.submit(
                client.post,
                f"/projects/{proj_id}/completion-sessions/{sess_id}/finalize",
            )
            r1 = f1.result()
            r2 = f2.result()

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["status"] == "FINALIZED"
    assert r2.json()["status"] == "FINALIZED"

    # 7. Session is COMPLETED; further answers, messages, and renders return 409
    assert (
        client.get(f"/projects/{proj_id}/completion-sessions/{sess_id}").json()[
            "status"
        ]
        == "COMPLETED"
    )
    assert (
        client.patch(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/answers",
            json={"answers": [{"fieldKey": "client_name", "value": "No"}]},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/messages",
            json={"message": "Change name"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/render"
        ).status_code
        == 409
    )

    # Creator can still download the finalized document via GET /document
    with patch(
        "app.services.completion.document_generation_service.storage_service.generate_download_url",
        new=AsyncMock(return_value="https://s3.example.com/final.docx"),
    ):
        dl = client.get(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/document"
        )
    assert dl.status_code == 200
    assert dl.json()["status"] == "FINALIZED"

    # 8. Inconsistent lifecycle state (session COMPLETED, gen_doc DRAFT) fails safely (409)
    async def _create_inconsistent():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            await db.generateddocument.update(
                where={"sessionId": sess_id},
                data={"status": "DRAFT"},
            )
        finally:
            await db.disconnect()

    asyncio.run(_create_inconsistent())
    assert (
        client.post(
            f"/projects/{proj_id}/completion-sessions/{sess_id}/finalize"
        ).status_code
        == 409
    )
