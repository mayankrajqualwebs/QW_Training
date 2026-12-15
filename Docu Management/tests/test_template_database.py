"""
Phase 1 Database Tests — Document Completion Engine Templates
==============================================================
Tests the Prisma schema, constraints, triggers, transactions, and relationships
for DocumentTemplate, DocumentTemplateVersion, and TemplateField against
TEST_DATABASE_URL.
"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest
import pytest_asyncio
from dotenv import dotenv_values
from prisma import Json, Prisma
from prisma.errors import DataError, ForeignKeyViolationError, UniqueViolationError


@pytest_asyncio.fixture
async def db():
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")
    assert test_database_url, "TEST_DATABASE_URL must be configured"
    client = Prisma(datasource={"url": test_database_url})
    await client.connect()
    try:
        yield client
    finally:
        await client.disconnect()


@pytest_asyncio.fixture
async def seed_workspace(db: Prisma):
    """Create isolated User, Organization, two Projects, ProjectFile, and FileVersion."""
    suffix = uuid.uuid4().hex[:10]
    user = await db.user.create(
        data={
            "email": f"tpl_test_{suffix}@example.com",
            "passwordHash": "hashed_pw",
            "platformRole": "USER",
        }
    )
    org = await db.organization.create(
        data={
            "name": f"Test Org {suffix}",
            "slug": f"test-org-{suffix}",
            "createdById": user.id,
        }
    )
    await db.membership.create(
        data={
            "userId": user.id,
            "organizationId": org.id,
            "role": "ADMIN",
        }
    )
    project_a = await db.project.create(
        data={
            "name": f"Project A {suffix}",
            "slug": f"proj-a-{suffix}",
            "organizationId": org.id,
        }
    )
    project_b = await db.project.create(
        data={
            "name": f"Project B {suffix}",
            "slug": f"proj-b-{suffix}",
            "organizationId": org.id,
        }
    )
    file_a = await db.projectfile.create(
        data={
            "name": "nda-template.docx",
            "originalName": "nda-template.docx",
            "objectKey": f"tests/{suffix}/nda-v1.docx",
            "contentType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "size": 1024,
            "status": "UPLOADED",
            "projectId": project_a.id,
            "uploadedById": user.id,
        }
    )
    fv_a1 = await db.fileversion.create(
        data={
            "fileId": file_a.id,
            "versionNumber": 1,
            "objectKey": f"tests/{suffix}/nda-v1.docx",
            "contentType": file_a.contentType,
            "size": 1024,
            "uploadedById": user.id,
        }
    )
    fv_a2 = await db.fileversion.create(
        data={
            "fileId": file_a.id,
            "versionNumber": 2,
            "objectKey": f"tests/{suffix}/nda-v2.docx",
            "contentType": file_a.contentType,
            "size": 2048,
            "uploadedById": user.id,
        }
    )
    file_b = await db.projectfile.create(
        data={
            "name": "intake.pdf",
            "originalName": "intake.pdf",
            "objectKey": f"tests/{suffix}/intake-v1.pdf",
            "contentType": "application/pdf",
            "size": 4096,
            "status": "UPLOADED",
            "projectId": project_b.id,
            "uploadedById": user.id,
        }
    )
    fv_b1 = await db.fileversion.create(
        data={
            "fileId": file_b.id,
            "versionNumber": 1,
            "objectKey": f"tests/{suffix}/intake-v1.pdf",
            "contentType": "application/pdf",
            "size": 4096,
            "uploadedById": user.id,
        }
    )

    try:
        yield {
            "user": user,
            "org": org,
            "project_a": project_a,
            "project_b": project_b,
            "file_a": file_a,
            "fv_a1": fv_a1,
            "fv_a2": fv_a2,
            "file_b": file_b,
            "fv_b1": fv_b1,
        }
    finally:
        # Clean up in dependency order (templates -> file versions -> files -> org -> user)
        await db.documenttemplate.delete_many(where={"organizationId": org.id})
        await db.projectfile.delete_many(where={"projectId": {"in": [project_a.id, project_b.id]}})
        await db.organization.delete(where={"id": org.id})
        await db.user.delete(where={"id": user.id})


@pytest.mark.asyncio
async def test_template_creation_ownership_and_project_isolation(db: Prisma, seed_workspace):
    user = seed_workspace["user"]
    org = seed_workspace["org"]
    project_a = seed_workspace["project_a"]
    project_b = seed_workspace["project_b"]

    tpl_a = await db.documenttemplate.create(
        data={
            "name": "Standard NDA",
            "description": "Mutual NDA template",
            "format": "DOCX",
            "organizationId": org.id,
            "projectId": project_a.id,
            "createdById": user.id,
        }
    )
    assert tpl_a.status == "DRAFT"
    assert tpl_a.organizationId == org.id
    assert tpl_a.projectId == project_a.id
    assert tpl_a.createdById == user.id

    # Same name in a different project is allowed
    tpl_b = await db.documenttemplate.create(
        data={
            "name": "Standard NDA",
            "format": "FILLABLE_PDF",
            "organizationId": org.id,
            "projectId": project_b.id,
            "createdById": user.id,
        }
    )
    assert tpl_b.projectId == project_b.id

    # Duplicate name within the same project is rejected
    with pytest.raises(UniqueViolationError):
        await db.documenttemplate.create(
            data={
                "name": "Standard NDA",
                "format": "DOCX",
                "organizationId": org.id,
                "projectId": project_a.id,
                "createdById": user.id,
            }
        )

    # Project-scoped query returns only project_a templates
    proj_a_templates = await db.documenttemplate.find_many(where={"projectId": project_a.id})
    assert [t.id for t in proj_a_templates] == [tpl_a.id]


@pytest.mark.asyncio
async def test_unique_version_numbers_and_exact_file_version_reference(db: Prisma, seed_workspace):
    user = seed_workspace["user"]
    org = seed_workspace["org"]
    project_a = seed_workspace["project_a"]
    fv_a1 = seed_workspace["fv_a1"]
    fv_a2 = seed_workspace["fv_a2"]

    tpl = await db.documenttemplate.create(
        data={
            "name": "Employment Agreement",
            "format": "DOCX",
            "organizationId": org.id,
            "projectId": project_a.id,
            "createdById": user.id,
        }
    )

    v1 = await db.documenttemplateversion.create(
        data={
            "templateId": tpl.id,
            "versionNumber": 1,
            "sourceFileVersionId": fv_a1.id,
            "createdById": user.id,
        },
        include={"sourceFileVersion": True},
    )
    assert v1.sourceFileVersionId == fv_a1.id
    assert v1.sourceFileVersion.versionNumber == 1

    # Duplicate versionNumber for same template fails
    with pytest.raises(UniqueViolationError):
        await db.documenttemplateversion.create(
            data={
                "templateId": tpl.id,
                "versionNumber": 1,
                "sourceFileVersionId": fv_a2.id,
                "createdById": user.id,
            }
        )

    # Deleting referenced FileVersion is blocked by onDelete: Restrict
    with pytest.raises(ForeignKeyViolationError):
        await db.fileversion.delete(where={"id": fv_a1.id})


@pytest.mark.asyncio
async def test_transactional_publication_single_published_version_and_immutability(db: Prisma, seed_workspace):
    user = seed_workspace["user"]
    org = seed_workspace["org"]
    project_a = seed_workspace["project_a"]
    fv_a1 = seed_workspace["fv_a1"]
    fv_a2 = seed_workspace["fv_a2"]

    tpl = await db.documenttemplate.create(
        data={
            "name": "Client Onboarding",
            "format": "DOCX",
            "organizationId": org.id,
            "projectId": project_a.id,
            "createdById": user.id,
        }
    )

    v1 = await db.documenttemplateversion.create(
        data={
            "templateId": tpl.id,
            "versionNumber": 1,
            "sourceFileVersionId": fv_a1.id,
            "createdById": user.id,
        }
    )
    field1 = await db.templatefield.create(
        data={
            "templateVersionId": v1.id,
            "key": "client_name",
            "label": "Client Name",
            "fieldType": "TEXT",
            "required": True,
            "orderIndex": 0,
            "questionPrompt": "What is the full legal name of the client?",
            "validationRules": Json({"minLength": 2}),
            "documentMapping": Json({"docxPlaceholder": "{{client_name}}"}),
        }
    )
    assert field1.key == "client_name"

    # Transactional publish of v1
    now = datetime.now(timezone.utc)
    async with db.tx() as tx:
        await tx.documenttemplateversion.update(
            where={"id": v1.id},
            data={"status": "PUBLISHED", "publishedById": user.id, "publishedAt": now},
        )
        await tx.documenttemplate.update(
            where={"id": tpl.id},
            data={"status": "PUBLISHED", "publishedVersionId": v1.id},
        )

    # Attempting to publish a second version without archiving v1 fails via partial unique index
    v2 = await db.documenttemplateversion.create(
        data={
            "templateId": tpl.id,
            "versionNumber": 2,
            "sourceFileVersionId": fv_a2.id,
            "createdById": user.id,
        }
    )
    with pytest.raises(UniqueViolationError):
        await db.documenttemplateversion.update(
            where={"id": v2.id},
            data={"status": "PUBLISHED", "publishedById": user.id, "publishedAt": now},
        )

    # Immutability: cannot modify sourceFileVersionId or add fields to published v1
    with pytest.raises(DataError):
        await db.documenttemplateversion.update(
            where={"id": v1.id},
            data={"sourceFileVersionId": fv_a2.id},
        )

    with pytest.raises(DataError):
        await db.templatefield.create(
            data={
                "templateVersionId": v1.id,
                "key": "extra_field",
                "label": "Extra",
                "fieldType": "TEXT",
                "questionPrompt": "Extra?",
                "documentMapping": Json({"docxPlaceholder": "{{extra}}"}),
            }
        )

    with pytest.raises(DataError):
        await db.templatefield.update(
            where={"id": field1.id},
            data={"label": "Mutated Label"},
        )

    # Transactional rollover: archive v1 and publish v2 atomically
    async with db.tx() as tx:
        await tx.documenttemplateversion.update(
            where={"id": v1.id},
            data={"status": "ARCHIVED"},
        )
        await tx.documenttemplateversion.update(
            where={"id": v2.id},
            data={"status": "PUBLISHED", "publishedById": user.id, "publishedAt": now},
        )
        await tx.documenttemplate.update(
            where={"id": tpl.id},
            data={"publishedVersionId": v2.id},
        )

    refreshed = await db.documenttemplate.find_unique(
        where={"id": tpl.id},
        include={"publishedVersion": True},
    )
    assert refreshed is not None
    assert refreshed.publishedVersionId == v2.id
    assert refreshed.publishedVersion is not None
    assert refreshed.publishedVersion.versionNumber == 2


@pytest.mark.asyncio
async def test_template_archival_preserves_template_and_versions(db: Prisma, seed_workspace):
    user = seed_workspace["user"]
    org = seed_workspace["org"]
    project_b = seed_workspace["project_b"]
    fv_b1 = seed_workspace["fv_b1"]

    tpl = await db.documenttemplate.create(
        data={
            "name": "Tax Intake Form",
            "format": "FILLABLE_PDF",
            "organizationId": org.id,
            "projectId": project_b.id,
            "createdById": user.id,
        }
    )
    v1 = await db.documenttemplateversion.create(
        data={
            "templateId": tpl.id,
            "versionNumber": 1,
            "sourceFileVersionId": fv_b1.id,
            "createdById": user.id,
        }
    )

    archived_at = datetime.now(timezone.utc)
    archived = await db.documenttemplate.update(
        where={"id": tpl.id},
        data={
            "status": "ARCHIVED",
            "archivedAt": archived_at,
            "archivedById": user.id,
        },
        include={"versions": True},
    )
    assert archived.status == "ARCHIVED"
    assert archived.archivedAt is not None
    assert archived.archivedById == user.id
    assert len(archived.versions) == 1
    assert archived.versions[0].id == v1.id
