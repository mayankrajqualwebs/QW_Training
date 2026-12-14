"""
Real End-to-End Integration Test for PDF Modifier + PostgreSQL + AWS S3.

Gated behind RUN_REAL_S3_E2E=1 so it never writes to AWS S3 without explicit approval.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path

import fitz
import pytest

from app.db.client import prisma
from app.integrations.pdf_modifier import PDFModifierAdapter
from app.repositories.admin_repository import AdminRepository
from app.repositories.file_repository import FileRepository
from app.repositories.organization_repository import OrganizationRepository
from app.repositories.project_repository import ProjectRepository
from app.services.pdf_edit_service import PDFEditService
from app.services.storage_service import StorageService

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_REAL_S3_E2E") != "1",
    reason="Real S3 E2E test requires explicit approval (set RUN_REAL_S3_E2E=1).",
)


def _build_synthetic_pdf(path: Path, text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    doc.save(str(path))
    doc.close()
    return path.read_bytes()


@pytest.mark.asyncio
async def test_pdf_modifier_real_e2e_postgres_and_s3(tmp_path: Path):
    run_id = uuid.uuid4().hex[:12]
    admin_repo = AdminRepository()
    org_repo = OrganizationRepository()
    project_repo = ProjectRepository()
    file_repo = FileRepository()
    storage_service = StorageService()
    adapter = PDFModifierAdapter()
    pdf_edit_service = PDFEditService(
        file_repo=file_repo,
        storage_service=storage_service,
        adapter=adapter,
    )

    created_s3_keys: list[str] = []
    created_org_id: str | None = None
    created_user_id: str | None = None
    cleanup_errors: list[str] = []
    test_failed = False

    await prisma.connect()
    try:
        try:
            # 1. Create unique test user, organization (OWNER), and project
            user = await admin_repo.create_user(
                email=f"pdf_e2e_{run_id}@example.com",
                password_hash="e2e-test-hash-not-for-login",
                platform_role="USER",
            )
            created_user_id = str(user.id)

            org = await org_repo.create_with_owner(
                name=f"PDF E2E Org {run_id}",
                slug=f"pdf-e2e-org-{run_id}",
                user_id=created_user_id,
            )
            created_org_id = str(org.id)

            project = await project_repo.create(
                organization_id=created_org_id,
                name=f"PDF E2E Project {run_id}",
                slug=f"pdf-e2e-proj-{run_id}",
            )

            # 2. Generate synthetic PDF and upload v1 to S3 under unique test-only key.
            # Note: AdminRepository.create_document_with_initial_version() generates the
            # ProjectFile ID inside its transaction and requires object_key up front, so
            # we use a unique run_id namespace for v1 instead of modifying production code.
            original_pdf_path = tmp_path / f"e2e_original_{run_id}.pdf"
            original_bytes = _build_synthetic_pdf(
                original_pdf_path,
                "Original phrase: Hello World",
            )
            original_object_key = (
                f"organizations/{created_org_id}/projects/{project.id}/"
                f"files/e2e_{run_id}/versions/v1_original.pdf"
            )
            created_s3_keys.append(original_object_key)
            await storage_service.upload_file_content(
                object_key=original_object_key,
                content=original_bytes,
                content_type="application/pdf",
            )

            # 3. Create initial ProjectFile + FileVersion (v1) in test PostgreSQL
            file_record = await admin_repo.create_document_with_initial_version(
                name=f"e2e_test_{run_id}.pdf",
                original_name=f"e2e_test_{run_id}.pdf",
                object_key=original_object_key,
                content_type="application/pdf",
                size=len(original_bytes),
                project_id=str(project.id),
                uploaded_by_id=created_user_id,
            )

            # 4. Execute real PDFEditService.replace_text (no AI/RAG triggered)
            result = await pdf_edit_service.replace_text(
                file_id=str(file_record.id),
                user=user,
                replacements={"Original phrase: Hello World": "Updated phrase: Hello Integration"},
            )

            new_object_key = result["new_object_key"]
            if result["version_created"] and new_object_key not in created_s3_keys:
                created_s3_keys.append(new_object_key)

            assert result["version_created"] is True
            assert result["previous_version_number"] == 1
            assert result["new_version_number"] == 2
            assert result["replacements_made"] == 1
            assert result["pages_modified"] == 1
            assert new_object_key != original_object_key

            # 5. Verify both S3 objects exist and contain expected PDF text
            assert await storage_service.check_file_exists(original_object_key) is True
            assert await storage_service.check_file_exists(new_object_key) is True

            with tempfile.TemporaryDirectory(prefix="e2e_verify_") as verify_dir:
                v1_check = Path(verify_dir) / "v1.pdf"
                v2_check = Path(verify_dir) / "v2.pdf"
                await storage_service.download_file_to_path(original_object_key, str(v1_check))
                await storage_service.download_file_to_path(new_object_key, str(v2_check))

                assert "Original phrase: Hello World" in adapter.extract_text(v1_check)
                v2_text = adapter.extract_text(v2_check)
                assert "Updated phrase: Hello Integration" in v2_text

            # 6. Verify PostgreSQL ProjectFile and FileVersion records
            updated_file = await file_repo.get_file_by_id(str(file_record.id))
            assert updated_file is not None
            assert updated_file.currentVersion == 2
            assert updated_file.objectKey == new_object_key
            assert updated_file.size > 0

            versions = await file_repo.list_file_versions(str(file_record.id))
            assert len(versions) == 2
            version_map = {v.versionNumber: v for v in versions}
            assert version_map[1].objectKey == original_object_key
            assert version_map[2].objectKey == new_object_key
        except Exception:
            test_failed = True
            raise
        finally:
            # Clean up only exact S3 object keys created by this test
            for key in created_s3_keys:
                try:
                    await storage_service.delete_file(key)
                except Exception as exc:
                    cleanup_errors.append(f"S3 delete failed for '{key}': {exc}")

            # Clean up DB in strict FK order: Organization (cascades) -> User
            if created_org_id:
                try:
                    await prisma.organization.delete(where={"id": created_org_id})
                except Exception as exc:
                    cleanup_errors.append(
                        f"DB organization delete failed for '{created_org_id}': {exc}"
                    )
            if created_user_id:
                try:
                    await prisma.user.delete(where={"id": created_user_id})
                except Exception as exc:
                    cleanup_errors.append(
                        f"DB user delete failed for '{created_user_id}': {exc}"
                    )

            if cleanup_errors and not test_failed:
                pytest.fail("E2E cleanup failed:\n" + "\n".join(cleanup_errors))
    finally:
        await prisma.disconnect()
