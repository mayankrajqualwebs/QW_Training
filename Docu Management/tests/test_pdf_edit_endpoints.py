"""FastAPI endpoint tests for PDF Modifier routes (/files/{file_id}/edit/replace-text, /inspect)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fitz
import pytest

from app.core.dependencies import get_current_user
from app.main import app
from app.services.exceptions import ForbiddenError, NotFoundError
from app.services.pdf_edit_service import pdf_edit_service


def _build_pdf_bytes(text: str = "Hello Acme Corp") -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture(autouse=True)
def _cleanup_dependency_overrides():
    had_override = get_current_user in app.dependency_overrides
    previous_override = app.dependency_overrides.get(get_current_user)
    try:
        yield
    finally:
        if had_override:
            app.dependency_overrides[get_current_user] = previous_override
        else:
            app.dependency_overrides.pop(get_current_user, None)


def _setup_auth_and_mocks(
    monkeypatch,
    role: str = "OWNER",
    file_status: str = "UPLOADED",
    content_type: str = "application/pdf",
    has_membership: bool = True,
):
    user = SimpleNamespace(id="user-1", email="tester@example.com")
    app.dependency_overrides[get_current_user] = lambda: user

    file_model = SimpleNamespace(
        id="file-1",
        projectId="proj-1",
        name="sample.pdf",
        originalName="sample.pdf",
        status=file_status,
        contentType=content_type,
        objectKey="files/file-1/versions/v1_original.pdf",
        currentVersion=1,
    )
    project = SimpleNamespace(id="proj-1", organizationId="org-1")
    membership = SimpleNamespace(role=role) if has_membership else None

    monkeypatch.setattr(
        pdf_edit_service.file_service,
        "_get_file_and_check_access",
        AsyncMock(return_value=file_model),
    )
    monkeypatch.setattr(
        pdf_edit_service.file_service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(project, membership)),
    )

    sample_bytes = _build_pdf_bytes("Hello Acme Corp")

    async def fake_download(object_key: str, destination_path: str) -> None:
        Path(destination_path).write_bytes(sample_bytes)

    monkeypatch.setattr(
        pdf_edit_service.storage_service,
        "download_file_to_path",
        AsyncMock(side_effect=fake_download),
    )
    upload_mock = AsyncMock()
    monkeypatch.setattr(
        pdf_edit_service.storage_service,
        "upload_file_content",
        upload_mock,
    )
    update_version_mock = AsyncMock()
    monkeypatch.setattr(
        pdf_edit_service.file_repo,
        "update_file_with_version",
        update_version_mock,
    )
    return upload_mock, update_version_mock


def test_unauthenticated_requests_are_rejected(client):
    res_edit = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Hello": "Hi"}},
    )
    assert res_edit.status_code == 401

    res_inspect = client.post("/files/file-1/inspect")
    assert res_inspect.status_code == 401


def test_authorized_user_can_inspect_uploaded_pdf(client, monkeypatch):
    _setup_auth_and_mocks(monkeypatch, role="VIEWER")

    res = client.post(
        "/files/file-1/inspect",
        json={"terms": ["Acme"]},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["file_id"] == "file-1"
    assert body["total_pages"] == 1
    assert len(body["pages"]) == 1
    assert len(body["font_matches"]) >= 1


@pytest.mark.parametrize("role", ["OWNER", "ADMIN", "DEVELOPER"])
def test_allowed_roles_can_edit_uploaded_pdf(client, monkeypatch, role):
    upload_mock, update_version_mock = _setup_auth_and_mocks(monkeypatch, role=role)

    res = client.post(
        "/files/file-1/edit/replace-text",
        json={
            "replacements": {"Acme Corp": "Globex Inc"},
            "reprocess_ai": False,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["file_id"] == "file-1"
    assert body["project_id"] == "proj-1"
    assert body["organization_id"] == "org-1"
    assert body["version_created"] is True
    assert body["previous_version_number"] == 1
    assert body["new_version_number"] == 2
    assert body["replacements_made"] == 1
    assert body["pages_modified"] == 1
    assert body["reprocess_queued"] is False
    upload_mock.assert_awaited_once()
    update_version_mock.assert_awaited_once()


def test_viewer_cannot_edit_pdf(client, monkeypatch):
    upload_mock, update_version_mock = _setup_auth_and_mocks(monkeypatch, role="VIEWER")

    res = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Acme Corp": "Globex Inc"}, "reprocess_ai": False},
    )
    assert res.status_code == 403
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()


def test_non_pdf_file_cannot_be_edited(client, monkeypatch):
    upload_mock, update_version_mock = _setup_auth_and_mocks(
        monkeypatch,
        role="OWNER",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

    res = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Acme Corp": "Globex Inc"}, "reprocess_ai": False},
    )
    assert res.status_code == 422
    assert "Only PDF files" in res.json()["detail"]
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()


def test_non_uploaded_file_cannot_be_edited(client, monkeypatch):
    upload_mock, update_version_mock = _setup_auth_and_mocks(
        monkeypatch, role="OWNER", file_status="PENDING"
    )

    res = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Acme Corp": "Globex Inc"}, "reprocess_ai": False},
    )
    assert res.status_code == 409
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()


def test_invalid_replacement_requests_return_422(client, monkeypatch):
    upload_mock, update_version_mock = _setup_auth_and_mocks(monkeypatch, role="OWNER")

    # Empty replacements dict
    res_empty = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {}},
    )
    assert res_empty.status_code == 422

    # Invalid page range (start > end)
    res_pages = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Acme": "Globex"}, "pages": [3, 1]},
    )
    assert res_pages.status_code == 422

    # Invalid regex pattern
    res_regex = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"[unclosed": "Globex"}, "use_regex": True, "reprocess_ai": False},
    )
    assert res_regex.status_code == 422
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()


def test_project_and_file_access_restrictions_enforced(client, monkeypatch):
    upload_mock, update_version_mock = _setup_auth_and_mocks(
        monkeypatch, role="OWNER", has_membership=False
    )
    res_forbidden_membership = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Acme": "Globex"}, "reprocess_ai": False},
    )
    assert res_forbidden_membership.status_code == 403
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()

    monkeypatch.setattr(
        pdf_edit_service.file_service,
        "_get_file_and_check_access",
        AsyncMock(side_effect=NotFoundError("File not found")),
    )
    res_not_found = client.post(
        "/files/missing-file/edit/replace-text",
        json={"replacements": {"Acme": "Globex"}, "reprocess_ai": False},
    )
    assert res_not_found.status_code == 404

    monkeypatch.setattr(
        pdf_edit_service.file_service,
        "_get_file_and_check_access",
        AsyncMock(side_effect=ForbiddenError("Access denied")),
    )
    res_forbidden = client.post(
        "/files/file-1/inspect",
    )
    assert res_forbidden.status_code == 403
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()


def _setup_real_access_control(monkeypatch, membership):
    user = SimpleNamespace(id="user-1", email="tester@example.com")
    app.dependency_overrides[get_current_user] = lambda: user

    file_model = SimpleNamespace(
        id="file-1",
        projectId="proj-1",
        name="sample.pdf",
        originalName="sample.pdf",
        status="UPLOADED",
        contentType="application/pdf",
        objectKey="files/file-1/versions/v1_original.pdf",
        currentVersion=1,
    )
    project = SimpleNamespace(id="proj-1", organizationId="org-1")

    monkeypatch.setattr(
        pdf_edit_service.file_service.file_repo,
        "get_file_by_id",
        AsyncMock(return_value=file_model),
    )
    monkeypatch.setattr(
        pdf_edit_service.file_service.project_repo,
        "get_project_by_id",
        AsyncMock(return_value=project),
    )
    monkeypatch.setattr(
        pdf_edit_service.file_service.project_repo,
        "get_user_membership",
        AsyncMock(return_value=membership),
    )

    download_mock = AsyncMock()
    upload_mock = AsyncMock()
    update_version_mock = AsyncMock()
    monkeypatch.setattr(
        pdf_edit_service.storage_service,
        "download_file_to_path",
        download_mock,
    )
    monkeypatch.setattr(
        pdf_edit_service.storage_service,
        "upload_file_content",
        upload_mock,
    )
    monkeypatch.setattr(
        pdf_edit_service.file_repo,
        "update_file_with_version",
        update_version_mock,
    )
    return download_mock, upload_mock, update_version_mock


def test_real_access_control_viewer_membership_cannot_edit(client, monkeypatch):
    download_mock, upload_mock, update_version_mock = _setup_real_access_control(
        monkeypatch, membership=SimpleNamespace(role="VIEWER")
    )

    res = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Acme Corp": "Globex Inc"}, "reprocess_ai": False},
    )
    assert res.status_code == 403
    download_mock.assert_not_awaited()
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()


def test_real_access_control_no_membership_cannot_edit(client, monkeypatch):
    download_mock, upload_mock, update_version_mock = _setup_real_access_control(
        monkeypatch, membership=None
    )

    res = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Acme Corp": "Globex Inc"}, "reprocess_ai": False},
    )
    assert res.status_code == 403
    download_mock.assert_not_awaited()
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()


def test_real_access_control_unauthorized_project_cannot_access_file(client, monkeypatch):
    download_mock, upload_mock, update_version_mock = _setup_real_access_control(
        monkeypatch, membership=None
    )

    res_inspect = client.post("/files/file-1/inspect")
    assert res_inspect.status_code == 403

    res_edit = client.post(
        "/files/file-1/edit/replace-text",
        json={"replacements": {"Acme Corp": "Globex Inc"}, "reprocess_ai": False},
    )
    assert res_edit.status_code == 403
    download_mock.assert_not_awaited()
    upload_mock.assert_not_awaited()
    update_version_mock.assert_not_awaited()
