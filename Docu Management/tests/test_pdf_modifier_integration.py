"""Tests for PDF Modifier adapter, output validator, service, and router."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import fitz
import pytest

from app.integrations.pdf_modifier import (
    PDFInvalidPatternError,
    PDFModifierAdapter,
    PDFOutputValidator,
    PDFValidationError,
)
from app.main import app
from app.services.exceptions import ConflictError, ValidationError
from app.services.pdf_edit_service import PDFEditService


def _create_sample_pdf(path: Path, text: str = "Hello Acme Corp", pages: int = 1) -> Path:
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"{text} (page {i + 1})", fontsize=12)
    doc.save(str(path))
    doc.close()
    return path


def test_adapter_inspect_replace_and_verify(tmp_path: Path):
    src = _create_sample_pdf(tmp_path / "input.pdf", "Contract for Acme Corp")
    out = tmp_path / "output.pdf"

    adapter = PDFModifierAdapter()
    structure = adapter.inspect(src)
    assert structure.total_pages == 1

    result = adapter.replace_text(
        input_path=src,
        output_path=out,
        replacements={"Acme Corp": "Globex Inc"},
    )
    assert result.success is True
    assert result.replacements_made == 1
    assert result.pages_modified == 1

    validation = adapter.verify(out, expected_pages=1, require_non_empty_text=True)
    assert validation.valid is True
    assert validation.total_pages == 1
    assert "Globex Inc" in adapter.extract_text(out)


def test_adapter_invalid_regex_raises_integration_error(tmp_path: Path):
    src = _create_sample_pdf(tmp_path / "input.pdf", "Hello World")
    out = tmp_path / "output.pdf"

    adapter = PDFModifierAdapter()
    with pytest.raises(PDFInvalidPatternError):
        adapter.replace_text(
            input_path=src,
            output_path=out,
            replacements={"[unclosed": "Fixed"},
            use_regex=True,
        )


def test_validator_rejects_invalid_outputs(tmp_path: Path):
    validator = PDFOutputValidator()

    with pytest.raises(PDFValidationError, match="does not exist"):
        validator.validate(tmp_path / "missing.pdf")

    empty_file = tmp_path / "empty.pdf"
    empty_file.write_bytes(b"")
    with pytest.raises(PDFValidationError, match="empty"):
        validator.validate(empty_file)

    bad_header = tmp_path / "bad.pdf"
    bad_header.write_bytes(b"NOT_A_PDF")
    with pytest.raises(PDFValidationError, match="%PDF-"):
        validator.validate(bad_header)

    one_page = _create_sample_pdf(tmp_path / "one.pdf", "Single page", pages=1)
    with pytest.raises(PDFValidationError, match="page count mismatch"):
        validator.validate(one_page, expected_pages=2)


@pytest.mark.asyncio
async def test_pdf_edit_service_rejects_non_pdf_and_pending():
    user = SimpleNamespace(id="user-1")
    project = SimpleNamespace(id="proj-1", organizationId="org-1")

    file_service = MagicMock()
    file_service._get_project_and_check_access = AsyncMock(return_value=(project, SimpleNamespace(role="DEVELOPER")))
    file_service._check_upload_permission = MagicMock()

    service = PDFEditService(
        file_service=file_service,
        file_repo=MagicMock(),
        storage_service=MagicMock(),
        adapter=PDFModifierAdapter(),
    )

    file_service._get_file_and_check_access = AsyncMock(
        return_value=SimpleNamespace(
            id="file-1",
            projectId="proj-1",
            status="PENDING",
            contentType="application/pdf",
        )
    )
    with pytest.raises(ConflictError):
        await service.replace_text("file-1", user, {"a": "b"})

    file_service._get_file_and_check_access = AsyncMock(
        return_value=SimpleNamespace(
            id="file-1",
            projectId="proj-1",
            status="UPLOADED",
            contentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    )
    with pytest.raises(ValidationError, match="Only PDF files"):
        await service.replace_text("file-1", user, {"a": "b"})


@pytest.mark.asyncio
async def test_pdf_edit_service_creates_new_version_without_overwriting_original(tmp_path: Path):
    sample_pdf = _create_sample_pdf(tmp_path / "source.pdf", "Draft for OldClient")

    user = SimpleNamespace(id="user-1")
    project = SimpleNamespace(id="proj-1", organizationId="org-1")
    file_model = SimpleNamespace(
        id="file-1",
        projectId="proj-1",
        name="contract.pdf",
        originalName="contract.pdf",
        status="UPLOADED",
        contentType="application/pdf",
        objectKey=(
            "organizations/org-1/projects/proj-1/"
            "files/file-1/versions/v1_original.pdf"
        ),
        currentVersion=1,
    )

    file_service = MagicMock()
    file_service._get_file_and_check_access = AsyncMock(return_value=file_model)
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(project, SimpleNamespace(role="DEVELOPER"))
    )
    file_service._check_upload_permission = MagicMock()

    async def fake_download(object_key: str, destination_path: str) -> None:
        Path(destination_path).write_bytes(sample_pdf.read_bytes())

    storage_service = MagicMock()
    storage_service.download_file_to_path = AsyncMock(side_effect=fake_download)
    storage_service.upload_file_content = AsyncMock()
    storage_service.delete_file = AsyncMock()

    file_repo = MagicMock()
    file_repo.update_file_with_version = AsyncMock()

    service = PDFEditService(
        file_service=file_service,
        file_repo=file_repo,
        storage_service=storage_service,
        adapter=PDFModifierAdapter(),
    )

    res = await service.replace_text(
        file_id="file-1",
        user=user,
        replacements={"OldClient": "NewClient"},
    )

    assert res["version_created"] is True
    assert res["previous_version_number"] == 1
    assert res["new_version_number"] == 2
    assert res["replacements_made"] == 1
    assert res["new_object_key"] != file_model.objectKey
    assert res["new_object_key"].startswith(
        "organizations/org-1/projects/proj-1/"
        "files/file-1/versions/v2_edit_"
    )

    storage_service.upload_file_content.assert_awaited_once()
    file_repo.update_file_with_version.assert_awaited_once()


def test_pdf_edit_routes_registered_on_fastapi_app():
    paths = set(app.openapi()["paths"].keys())
    assert "/files/{file_id}/edit/replace-text" in paths
    assert "/files/{file_id}/inspect" in paths


def test_insert_replacement_falls_back_when_fontfile_missing(tmp_path: Path):
    from pdf_modifier import PDFModifier

    src = _create_sample_pdf(tmp_path / "in.pdf", "Hello World")
    out = tmp_path / "out.pdf"
    doc = fitz.open(str(src))
    page = doc[0]
    with PDFModifier(src, out) as modifier:
        modifier._insert_replacement(
            page,
            {
                "origin": (72, 100),
                "text": "Fallback OK",
                "size": 12,
                "color": 0,
                "fontname": "CustomMissingFont-Regular",
                "fontfile": None,
                "url": None,
            },
        )
    doc.close()
    assert out.parent.exists()
