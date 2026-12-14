"""Tests for safe conversational PDF edit confirmation, cancellation, and recovery."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import fitz
import pytest

from app.core.dependencies import get_current_user
from app.integrations.pdf_modifier import PDFModifierAdapter
from app.main import app
from app.repositories.file_repository import FileRepository
from app.services.document_edit_execution_service import DocumentEditExecutionService
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.services.pdf_edit_service import PDFEditService


def _create_pdf_bytes(text: str = "Hello [Author Name 1]") -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    raw = doc.tobytes()
    doc.close()
    return raw


@pytest.fixture
def restore_current_user_override():
    had_override = get_current_user in app.dependency_overrides
    prev = app.dependency_overrides.get(get_current_user)
    try:
        yield
    finally:
        if had_override:
            app.dependency_overrides[get_current_user] = prev
        else:
            app.dependency_overrides.pop(get_current_user, None)


def _make_plan(
    *,
    plan_id: str = "plan-1",
    user_id: str = "user-1",
    project_id: str = "proj-1",
    org_id: str = "org-1",
    file_id: str = "file-1",
    source_version: int = 1,
    status: str = "PENDING",
    expires_at: datetime | None = None,
    claimed_at: datetime | None = None,
):
    return SimpleNamespace(
        id=plan_id,
        userId=user_id,
        organizationId=org_id,
        projectId=project_id,
        fileId=file_id,
        sourceVersion=source_version,
        status=status,
        editPayload={
            "replacements": {"[Author Name 1]": "Mayankraj Panwar"},
            "use_regex": False,
            "whole_span": False,
            "pages": [1, 1],
            "reprocess_ai": True,
        },
        expectedReplacements=1,
        expectedModifiedPages=[1],
        expiresAt=expires_at or (datetime.now(timezone.utc) + timedelta(minutes=10)),
        claimedAt=claimed_at,
    )


def _build_execution_stack(plan, current_version: int = 1, role: str = "OWNER"):
    pdf_bytes = _create_pdf_bytes()
    file_model = SimpleNamespace(
        id=plan.fileId,
        projectId=plan.projectId,
        name="paper.pdf",
        originalName="paper.pdf",
        status="UPLOADED",
        contentType="application/pdf",
        objectKey=f"organizations/{plan.organizationId}/projects/{plan.projectId}/files/{plan.fileId}/original.pdf",
        currentVersion=current_version,
    )
    project = SimpleNamespace(id=plan.projectId, organizationId=plan.organizationId)

    file_service = MagicMock()
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(project, SimpleNamespace(role=role))
    )
    file_service._get_file_and_check_access = AsyncMock(return_value=file_model)

    def real_perm_check(membership):
        if membership.role not in ("OWNER", "ADMIN", "DEVELOPER"):
            raise ForbiddenError("You do not have permission to manage project files")

    file_service._check_upload_permission = MagicMock(side_effect=real_perm_check)

    file_repo = MagicMock()
    file_repo.get_file_by_id = AsyncMock(return_value=file_model)
    file_repo.update_file_with_version = AsyncMock()
    file_repo.list_file_versions = AsyncMock(return_value=[])

    storage_service = MagicMock()

    async def fake_download(object_key: str, destination_path: str) -> None:
        Path(destination_path).write_bytes(pdf_bytes)

    storage_service.download_file_to_path = AsyncMock(side_effect=fake_download)
    storage_service.upload_file_content = AsyncMock()
    storage_service.delete_file = AsyncMock()

    edit_plan_repo = MagicMock()
    edit_plan_repo.get_plan_by_id = AsyncMock(return_value=plan)
    edit_plan_repo.claim_plan_for_execution = AsyncMock(return_value=True)
    edit_plan_repo.mark_executed = AsyncMock(return_value=True)
    edit_plan_repo.mark_failed = AsyncMock(return_value=True)
    edit_plan_repo.mark_expired = AsyncMock(return_value=True)
    edit_plan_repo.cancel_plan = AsyncMock(return_value=True)

    pdf_edit_svc = PDFEditService(
        file_service=file_service,
        file_repo=file_repo,
        storage_service=storage_service,
        adapter=PDFModifierAdapter(),
    )

    exec_svc = DocumentEditExecutionService(
        file_service=file_service,
        file_repo=file_repo,
        edit_plan_repo=edit_plan_repo,
        pdf_edit_service=pdf_edit_svc,
    )
    return exec_svc, file_repo, edit_plan_repo, storage_service, file_model


@pytest.mark.asyncio
async def test_confirm_plan_creates_single_new_version_and_preserves_original():
    plan = _make_plan(source_version=1)
    exec_svc, file_repo, edit_plan_repo, storage_service, file_model = _build_execution_stack(plan)
    user = SimpleNamespace(id="user-1")

    res = await exec_svc.confirm_plan("plan-1", "proj-1", user)

    assert res["version_created"] is True
    assert res["previous_version_number"] == 1
    assert res["new_version_number"] == 2
    assert res["replacements_made"] == 1
    assert res["new_object_key"] != file_model.objectKey

    storage_service.upload_file_content.assert_awaited_once()
    update_kwargs = file_repo.update_file_with_version.await_args.kwargs
    assert update_kwargs["expected_current_version"] == 1
    assert update_kwargs["version_number"] == 2
    edit_plan_repo.claim_plan_for_execution.assert_awaited_once()
    edit_plan_repo.mark_executed.assert_awaited_once()


@pytest.mark.asyncio
async def test_confirm_plan_rejects_stale_version_with_conflict():
    plan = _make_plan(source_version=1)
    exec_svc, _, edit_plan_repo, storage_service, _ = _build_execution_stack(
        plan, current_version=2
    )
    user = SimpleNamespace(id="user-1")

    with pytest.raises(ConflictError, match="version"):
        await exec_svc.confirm_plan("plan-1", "proj-1", user)

    edit_plan_repo.claim_plan_for_execution.assert_not_awaited()
    storage_service.upload_file_content.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirm_plan_rejects_expired_plan():
    expired = datetime.now(timezone.utc) - timedelta(minutes=1)
    plan = _make_plan(expires_at=expired)
    exec_svc, _, edit_plan_repo, storage_service, _ = _build_execution_stack(plan)

    with pytest.raises(ConflictError, match="expired"):
        await exec_svc.confirm_plan("plan-1", "proj-1", SimpleNamespace(id="user-1"))

    edit_plan_repo.mark_expired.assert_awaited_once_with("plan-1")
    edit_plan_repo.claim_plan_for_execution.assert_not_awaited()
    storage_service.upload_file_content.assert_not_awaited()


@pytest.mark.asyncio
async def test_wrong_user_and_wrong_project_and_viewer_rejected():
    plan = _make_plan(user_id="user-1", project_id="proj-1")

    # Wrong user
    exec_svc, _, _, storage_service, _ = _build_execution_stack(plan)
    with pytest.raises(ForbiddenError):
        await exec_svc.confirm_plan("plan-1", "proj-1", SimpleNamespace(id="user-2"))
    with pytest.raises(ForbiddenError):
        await exec_svc.cancel_plan("plan-1", "proj-1", SimpleNamespace(id="user-2"))
    storage_service.upload_file_content.assert_not_awaited()

    # Wrong project
    with pytest.raises(NotFoundError):
        await exec_svc.confirm_plan("plan-1", "proj-other", SimpleNamespace(id="user-1"))
    with pytest.raises(NotFoundError):
        await exec_svc.cancel_plan("plan-1", "proj-other", SimpleNamespace(id="user-1"))

    # VIEWER role
    viewer_exec, _, _, viewer_storage, _ = _build_execution_stack(plan, role="VIEWER")
    with pytest.raises(ForbiddenError):
        await viewer_exec.confirm_plan("plan-1", "proj-1", SimpleNamespace(id="user-1"))
    viewer_storage.upload_file_content.assert_not_awaited()


@pytest.mark.asyncio
async def test_concurrent_confirm_claims_allow_only_single_execution():
    plan = _make_plan(source_version=1)
    exec_svc, _, edit_plan_repo, storage_service, _ = _build_execution_stack(plan)

    claimed_once = False

    async def atomic_claim(**kwargs):
        nonlocal claimed_once
        await asyncio.sleep(0.01)
        if claimed_once:
            return False
        claimed_once = True
        return True

    edit_plan_repo.claim_plan_for_execution = AsyncMock(side_effect=atomic_claim)
    user = SimpleNamespace(id="user-1")

    r1, r2 = await asyncio.gather(
        exec_svc.confirm_plan("plan-1", "proj-1", user),
        exec_svc.confirm_plan("plan-1", "proj-1", user),
        return_exceptions=True,
    )
    successes = [r for r in (r1, r2) if isinstance(r, dict)]
    conflicts = [r for r in (r1, r2) if isinstance(r, ConflictError)]
    assert len(successes) == 1
    assert len(conflicts) == 1
    storage_service.upload_file_content.assert_awaited_once()


@pytest.mark.asyncio
async def test_duplicate_confirmation_on_executed_plan_rejected():
    plan = _make_plan(status="EXECUTED")
    exec_svc, _, edit_plan_repo, storage_service, _ = _build_execution_stack(plan)

    with pytest.raises(ConflictError, match="already been executed"):
        await exec_svc.confirm_plan("plan-1", "proj-1", SimpleNamespace(id="user-1"))

    edit_plan_repo.claim_plan_for_execution.assert_not_awaited()
    storage_service.upload_file_content.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancel_pending_succeeds_and_non_pending_fails():
    pending_plan = _make_plan(status="PENDING")
    exec_svc, _, edit_plan_repo, _, _ = _build_execution_stack(pending_plan)
    res = await exec_svc.cancel_plan("plan-1", "proj-1", SimpleNamespace(id="user-1"))
    assert res["status"] == "CANCELLED"
    edit_plan_repo.cancel_plan.assert_awaited_once()

    for bad_status in ("EXECUTING", "EXECUTED", "CANCELLED", "FAILED", "EXPIRED"):
        bad_plan = _make_plan(status=bad_status)
        bad_svc, _, _, _, _ = _build_execution_stack(bad_plan)
        with pytest.raises(ConflictError):
            await bad_svc.cancel_plan("plan-1", "proj-1", SimpleNamespace(id="user-1"))


@pytest.mark.asyncio
async def test_db_failure_after_s3_upload_rolls_back_and_marks_plan_failed():
    plan = _make_plan(source_version=1)
    exec_svc, file_repo, edit_plan_repo, storage_service, _ = _build_execution_stack(plan)
    file_repo.update_file_with_version = AsyncMock(
        side_effect=ConflictError("Document version changed concurrently")
    )

    with pytest.raises(ConflictError):
        await exec_svc.confirm_plan("plan-1", "proj-1", SimpleNamespace(id="user-1"))

    storage_service.upload_file_content.assert_awaited_once()
    storage_service.delete_file.assert_awaited_once()
    edit_plan_repo.mark_failed.assert_awaited_once()
    edit_plan_repo.mark_executed.assert_not_awaited()


@pytest.mark.asyncio
async def test_file_repository_conditional_version_update_enforces_optimistic_lock(monkeypatch):
    from app.repositories import file_repository as repo_mod

    tx = MagicMock()
    tx.projectfile = MagicMock()
    tx.projectfile.update_many = AsyncMock(return_value=0)
    tx.fileversion = MagicMock()
    tx.fileversion.create = AsyncMock()

    tx_ctx = MagicMock()
    tx_ctx.__aenter__ = AsyncMock(return_value=tx)
    tx_ctx.__aexit__ = AsyncMock(return_value=False)

    monkeypatch.setattr(repo_mod, "prisma", SimpleNamespace(tx=lambda: tx_ctx))

    repo = FileRepository()
    with pytest.raises(ConflictError, match="changed concurrently"):
        await repo.update_file_with_version(
            file_id="file-1",
            version_number=2,
            object_key="k2",
            content_type="application/pdf",
            size=123,
            uploaded_by_id="user-1",
            expected_current_version=1,
        )
    tx.fileversion.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovery_reconciles_uncertain_executing_plan_without_duplicating_version():
    claimed_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    plan = _make_plan(status="EXECUTING", source_version=1, claimed_at=claimed_at)
    exec_svc, file_repo, edit_plan_repo, storage_service, _ = _build_execution_stack(plan)

    # Case 1: v2 was already persisted -> mark EXECUTED without S3 upload or duplicate version
    file_repo.list_file_versions = AsyncMock(
        return_value=[
            SimpleNamespace(
                versionNumber=2,
                uploadedById="user-1",
                objectKey="organizations/org-1/projects/proj-1/files/file-1/versions/v2_edit_abc.pdf",
                createdAt=claimed_at + timedelta(seconds=5),
            )
        ]
    )
    outcome = await exec_svc.recover_stale_executing_plan("plan-1", lease_seconds=300)
    assert outcome == "EXECUTED"
    edit_plan_repo.mark_executed.assert_awaited_once()
    storage_service.upload_file_content.assert_not_awaited()

    # Case 2: No new version exists -> mark FAILED cleanly
    edit_plan_repo.mark_executed.reset_mock()
    file_repo.list_file_versions = AsyncMock(return_value=[])
    outcome2 = await exec_svc.recover_stale_executing_plan("plan-1", lease_seconds=300)
    assert outcome2 == "FAILED"
    edit_plan_repo.mark_failed.assert_awaited_once()


def test_confirm_and_cancel_endpoints_and_payload_validation(
    client, monkeypatch, restore_current_user_override
):
    from app.services import document_edit_execution_service as exec_mod

    # Unauthenticated rejected
    assert (
        client.post("/projects/proj-1/ai/edit/confirm", json={"plan_id": "p1"}).status_code
        == 401
    )
    assert (
        client.post("/projects/proj-1/ai/edit/cancel", json={"plan_id": "p1"}).status_code
        == 401
    )

    user = SimpleNamespace(id="user-1", email="owner@example.com")
    app.dependency_overrides[get_current_user] = lambda: user

    # Reject extra payload fields (e.g. replacements supplied from frontend)
    res_extra = client.post(
        "/projects/proj-1/ai/edit/confirm",
        json={"plan_id": "p1", "replacements": {"A": "B"}},
    )
    assert res_extra.status_code == 422

    monkeypatch.setattr(
        exec_mod.document_edit_execution_service,
        "confirm_plan",
        AsyncMock(
            return_value={
                "file_id": "file-1",
                "project_id": "proj-1",
                "organization_id": "org-1",
                "version_created": True,
                "previous_version_number": 1,
                "new_version_number": 2,
                "replacements_made": 1,
                "pages_modified": 1,
                "warnings": [],
                "reprocess_ai": False,
                "new_object_key": "k2",
                "file_name": "paper.pdf",
                "content_type": "application/pdf",
                "original_name": "paper.pdf",
            }
        ),
    )
    res_ok = client.post("/projects/proj-1/ai/edit/confirm", json={"plan_id": "plan-1"})
    assert res_ok.status_code == 200, res_ok.text
    assert res_ok.json()["new_version_number"] == 2
    assert res_ok.json()["reprocess_queued"] is False

    monkeypatch.setattr(
        exec_mod.document_edit_execution_service,
        "cancel_plan",
        AsyncMock(
            return_value={
                "plan_id": "plan-1",
                "status": "CANCELLED",
                "file_id": "file-1",
                "source_version": 1,
                "message": "Edit plan cancelled successfully.",
            }
        ),
    )
    res_cancel = client.post("/projects/proj-1/ai/edit/cancel", json={"plan_id": "plan-1"})
    assert res_cancel.status_code == 200
    assert res_cancel.json()["status"] == "CANCELLED"
