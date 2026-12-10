"""Focused unit tests for initial upload S3 key standardization and legacy compatibility."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.repositories.file_repository import FileRepository
from app.services.file_service import FileService


def _make_file_service():
    service = FileService()
    service.project_repo = MagicMock()
    service.file_repo = MagicMock()
    service.storage = MagicMock()
    return service


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "content_type", "expected_ext"),
    [
        ("contract.pdf", "application/pdf", ".pdf"),
        ("proposal.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    ],
)
async def test_upload_file_uses_standardized_key_and_persists_matching_file_id(
    filename: str,
    content_type: str,
    expected_ext: str,
):
    service = _make_file_service()
    project = SimpleNamespace(id="proj-123", organizationId="org-456")
    membership = SimpleNamespace(role="OWNER")

    service.project_repo.get_project_by_id = AsyncMock(return_value=project)
    service.project_repo.get_user_membership = AsyncMock(return_value=membership)
    service.storage.generate_upload_url = AsyncMock(return_value="https://s3.example/presigned")

    async def fake_create_file(**kwargs):
        return SimpleNamespace(
            id=kwargs["file_id"],
            objectKey=kwargs["object_key"],
            contentType=kwargs["content_type"],
            size=kwargs["size"],
        )

    service.file_repo.create_file = AsyncMock(side_effect=fake_create_file)

    data = SimpleNamespace(name=filename, content_type=content_type, size=1024)
    result = await service.upload_file(project_id="proj-123", user_id="user-1", data=data)

    create_kwargs = service.file_repo.create_file.await_args.kwargs
    presign_kwargs = service.storage.generate_upload_url.await_args.kwargs

    generated_id = create_kwargs["file_id"]
    expected_key = f"organizations/org-456/projects/proj-123/files/{generated_id}/original{expected_ext}"

    assert generated_id
    assert result["file_id"] == generated_id
    assert result["object_key"] == expected_key
    assert create_kwargs["object_key"] == expected_key
    assert presign_kwargs["object_key"] == expected_key
    assert result["upload_url"] == "https://s3.example/presigned"


@pytest.mark.asyncio
async def test_verify_upload_creates_v1_with_same_object_key_as_project_file():
    service = _make_file_service()
    object_key = "organizations/org-456/projects/proj-123/files/file789/original.pdf"

    pending_file = SimpleNamespace(
        id="file789",
        name="contract.pdf",
        originalName="contract.pdf",
        objectKey=object_key,
        contentType="application/pdf",
        size=10,
        status="PENDING",
        projectId="proj-123",
        uploadedById="user-1",
        createdAt=datetime.now(timezone.utc),
        updatedAt=datetime.now(timezone.utc),
        currentVersion=1,
        versions=[],
    )
    project = SimpleNamespace(id="proj-123", organizationId="org-456")
    membership = SimpleNamespace(role="OWNER")

    service.file_repo.get_file_by_id = AsyncMock(return_value=pending_file)
    service.project_repo.get_project_by_id = AsyncMock(return_value=project)
    service.project_repo.get_user_membership = AsyncMock(return_value=membership)

    service.storage.check_file_exists = AsyncMock(return_value=True)
    service.storage.get_file_metadata = AsyncMock(
        return_value={"file_size": 10, "content_type": "application/pdf"}
    )
    service.storage.get_file_content = AsyncMock(return_value=b"%PDF-1.4\n")

    uploaded_file = SimpleNamespace(
        **{
            **pending_file.__dict__,
            "status": "UPLOADED",
            "versions": [
                SimpleNamespace(
                    id="ver-1",
                    fileId="file789",
                    versionNumber=1,
                    objectKey=object_key,
                    contentType="application/pdf",
                    size=10,
                    uploadedById="user-1",
                    createdAt=datetime.now(timezone.utc),
                )
            ],
        }
    )
    service.file_repo.mark_file_uploaded_with_version = AsyncMock(return_value=uploaded_file)

    response = await service.verify_upload(file_id="file789", user_id="user-1")

    mark_kwargs = service.file_repo.mark_file_uploaded_with_version.await_args.kwargs
    assert mark_kwargs["file_id"] == "file789"
    assert mark_kwargs["version_number"] == 1
    assert mark_kwargs["object_key"] == object_key
    assert response["status"] == "UPLOADED"
    assert response["id"] == "file789"
    assert response["totalVersions"] == 1


@pytest.mark.asyncio
async def test_legacy_object_keys_remain_usable_for_download_and_versions():
    service = _make_file_service()
    legacy_key = "organizations/org-456/projects/proj-123/files/deadbeef1234_legacy.pdf"

    legacy_file = SimpleNamespace(
        id="legacy-file-1",
        name="legacy.pdf",
        originalName="legacy.pdf",
        objectKey=legacy_key,
        contentType="application/pdf",
        size=2048,
        status="UPLOADED",
        projectId="proj-123",
        uploadedById="user-1",
        createdAt=datetime.now(timezone.utc),
        updatedAt=datetime.now(timezone.utc),
        currentVersion=1,
    )
    project = SimpleNamespace(id="proj-123", organizationId="org-456")
    membership = SimpleNamespace(role="VIEWER")
    v1_record = SimpleNamespace(
        id="ver-legacy-1",
        fileId="legacy-file-1",
        versionNumber=1,
        objectKey=legacy_key,
        contentType="application/pdf",
        size=2048,
        uploadedById="user-1",
        createdAt=datetime.now(timezone.utc),
    )

    service.file_repo.get_file_by_id = AsyncMock(return_value=legacy_file)
    service.project_repo.get_project_by_id = AsyncMock(return_value=project)
    service.project_repo.get_user_membership = AsyncMock(return_value=membership)
    service.storage.check_file_exists = AsyncMock(return_value=True)
    service.storage.generate_download_url = AsyncMock(return_value="https://s3.example/legacy-dl")
    service.file_repo.list_file_versions = AsyncMock(return_value=[v1_record])

    dl = await service.download_file(file_id="legacy-file-1", user_id="user-1")
    assert dl["download_url"] == "https://s3.example/legacy-dl"
    service.storage.generate_download_url.assert_awaited_once_with(
        object_key=legacy_key,
        expires_in=300,
    )

    versions = await service.list_file_versions(file_id="legacy-file-1", user_id="user-1")
    assert len(versions) == 1
    assert versions[0].objectKey == legacy_key


@pytest.mark.asyncio
async def test_file_repository_create_file_passes_explicit_id_when_provided(monkeypatch):
    from app.repositories import file_repository as repo_mod

    create_mock = AsyncMock(return_value=SimpleNamespace(id="explicit-id-1"))
    monkeypatch.setattr(
        repo_mod,
        "prisma",
        SimpleNamespace(projectfile=SimpleNamespace(create=create_mock)),
    )

    repo = FileRepository()
    await repo.create_file(
        name="doc.pdf",
        original_name="doc.pdf",
        object_key="organizations/o/projects/p/files/explicit-id-1/original.pdf",
        content_type="application/pdf",
        size=100,
        project_id="p",
        uploaded_by_id="u",
        file_id="explicit-id-1",
    )
    assert create_mock.await_args.kwargs["data"]["id"] == "explicit-id-1"

    create_mock.reset_mock()
    await repo.create_file(
        name="doc.pdf",
        original_name="doc.pdf",
        object_key="organizations/o/projects/p/files/other/original.pdf",
        content_type="application/pdf",
        size=100,
        project_id="p",
        uploaded_by_id="u",
    )
    assert "id" not in create_mock.await_args.kwargs["data"]
