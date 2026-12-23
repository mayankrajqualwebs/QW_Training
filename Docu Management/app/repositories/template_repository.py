"""
Template Repository
===================
Data access layer for DocumentTemplate, DocumentTemplateVersion, and
TemplateField using Prisma Client Python.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from prisma import Json

from app.db.client import prisma


class TemplateRepository:
    """Repository for managing document templates, versions, and fields."""

    _TEMPLATE_INCLUDE = {
        "publishedVersion": {
            "include": {
                "fields": {"order_by": {"orderIndex": "asc"}},
            }
        },
        "versions": {
            "order_by": {"versionNumber": "asc"},
            "include": {
                "fields": {"order_by": {"orderIndex": "asc"}},
            },
        },
    }

    async def get_file_version_with_project(self, file_version_id: str):
        return await prisma.fileversion.find_unique(
            where={"id": file_version_id},
            include={
                "file": {
                    "include": {
                        "project": True,
                    }
                }
            },
        )

    async def create_template_with_initial_version(
        self,
        *,
        name: str,
        description: Optional[str],
        template_format: str,
        organization_id: str,
        project_id: str,
        created_by_id: str,
        source_file_version_id: str,
    ):
        """Atomically create a DocumentTemplate and its initial v1 DRAFT version."""
        async with prisma.tx() as tx:
            template = await tx.documenttemplate.create(
                data={
                    "name": name,
                    "description": description,
                    "format": template_format,
                    "status": "DRAFT",
                    "organizationId": organization_id,
                    "projectId": project_id,
                    "createdById": created_by_id,
                }
            )
            await tx.documenttemplateversion.create(
                data={
                    "templateId": template.id,
                    "versionNumber": 1,
                    "sourceFileVersionId": source_file_version_id,
                    "status": "DRAFT",
                    "createdById": created_by_id,
                }
            )
            return await tx.documenttemplate.find_unique(
                where={"id": template.id},
                include=self._TEMPLATE_INCLUDE,
            )

    async def get_template_by_id(self, template_id: str):
        return await prisma.documenttemplate.find_unique(
            where={"id": template_id},
            include=self._TEMPLATE_INCLUDE,
        )

    async def get_template_by_project_and_name(self, project_id: str, name: str):
        return await prisma.documenttemplate.find_first(
            where={"projectId": project_id, "name": name},
        )

    async def list_templates_by_project(
        self,
        project_id: str,
        *,
        status: Optional[str] = None,
        published_only: bool = False,
    ):
        where: dict[str, Any] = {"projectId": project_id}
        if published_only:
            where["status"] = "PUBLISHED"
        elif status is not None:
            where["status"] = status

        return await prisma.documenttemplate.find_many(
            where=where,
            order={"createdAt": "desc"},
            include=self._TEMPLATE_INCLUDE,
        )

    async def update_template(self, template_id: str, data: dict[str, Any]):
        return await prisma.documenttemplate.update(
            where={"id": template_id},
            data=data,
            include=self._TEMPLATE_INCLUDE,
        )

    async def archive_template(
        self,
        template_id: str,
        *,
        archived_by_id: str,
        archived_at: datetime,
    ):
        return await prisma.documenttemplate.update(
            where={"id": template_id},
            data={
                "status": "ARCHIVED",
                "archivedAt": archived_at,
                "archivedById": archived_by_id,
            },
            include=self._TEMPLATE_INCLUDE,
        )

    async def get_version_by_id(self, version_id: str):
        return await prisma.documenttemplateversion.find_unique(
            where={"id": version_id},
            include={
                "template": True,
                "sourceFileVersion": True,
                "fields": {"order_by": {"orderIndex": "asc"}},
            },
        )

    async def get_next_version_number(self, template_id: str) -> int:
        latest = await prisma.documenttemplateversion.find_first(
            where={"templateId": template_id},
            order={"versionNumber": "desc"},
        )
        return (latest.versionNumber + 1) if latest else 1

    async def create_draft_version(
        self,
        *,
        template_id: str,
        version_number: int,
        source_file_version_id: str,
        created_by_id: str,
        fields_to_copy: Optional[list[Any]] = None,
    ):
        """Atomically create a new DRAFT version and optionally clone fields."""
        async with prisma.tx() as tx:
            version = await tx.documenttemplateversion.create(
                data={
                    "templateId": template_id,
                    "versionNumber": version_number,
                    "sourceFileVersionId": source_file_version_id,
                    "status": "DRAFT",
                    "createdById": created_by_id,
                }
            )
            if fields_to_copy:
                for field in fields_to_copy:
                    field_type = getattr(field.fieldType, "value", field.fieldType)
                    field_data = {
                        "templateVersionId": version.id,
                        "key": field.key,
                        "label": field.label,
                        "fieldType": field_type,
                        "required": field.required,
                        "orderIndex": field.orderIndex,
                        "questionPrompt": field.questionPrompt,
                        "defaultValue": field.defaultValue,
                        "documentMapping": Json(field.documentMapping),
                    }
                    if field.validationRules is not None:
                        field_data["validationRules"] = Json(field.validationRules)
                    await tx.templatefield.create(data=field_data)
            return await tx.documenttemplateversion.find_unique(
                where={"id": version.id},
                include={"fields": {"order_by": {"orderIndex": "asc"}}},
            )

    async def publish_version(
        self,
        *,
        template_id: str,
        version_id: str,
        published_by_id: str,
        published_at: datetime,
    ):
        """Transactionally archive any prior published version and publish target version."""
        async with prisma.tx() as tx:
            await tx.documenttemplateversion.update_many(
                where={
                    "templateId": template_id,
                    "status": "PUBLISHED",
                },
                data={"status": "ARCHIVED"},
            )
            await tx.documenttemplateversion.update(
                where={"id": version_id},
                data={
                    "status": "PUBLISHED",
                    "publishedById": published_by_id,
                    "publishedAt": published_at,
                },
            )
            return await tx.documenttemplate.update(
                where={"id": template_id},
                data={
                    "status": "PUBLISHED",
                    "publishedVersionId": version_id,
                },
                include=self._TEMPLATE_INCLUDE,
            )

    async def get_field_by_id(self, field_id: str):
        return await prisma.templatefield.find_unique(
            where={"id": field_id},
        )

    async def get_field_by_version_and_key(self, version_id: str, key: str):
        return await prisma.templatefield.find_first(
            where={"templateVersionId": version_id, "key": key},
        )

    async def create_field(
        self,
        *,
        template_version_id: str,
        key: str,
        label: str,
        field_type: str,
        required: bool,
        order_index: int,
        question_prompt: str,
        default_value: Optional[str],
        validation_rules: Optional[dict[str, Any]],
        document_mapping: dict[str, Any],
    ):
        data: dict[str, Any] = {
            "templateVersionId": template_version_id,
            "key": key,
            "label": label,
            "fieldType": field_type,
            "required": required,
            "orderIndex": order_index,
            "questionPrompt": question_prompt,
            "defaultValue": default_value,
            "documentMapping": Json(document_mapping),
        }
        if validation_rules is not None:
            data["validationRules"] = Json(validation_rules)
        return await prisma.templatefield.create(data=data)

    async def update_field(self, field_id: str, data: dict[str, Any]):
        payload = dict(data)
        if "validationRules" in payload:
            payload["validationRules"] = (
                Json(payload["validationRules"])
                if payload["validationRules"] is not None
                else None
            )
        if "documentMapping" in payload and payload["documentMapping"] is not None:
            payload["documentMapping"] = Json(payload["documentMapping"])

        return await prisma.templatefield.update(
            where={"id": field_id},
            data=payload,
        )

    async def delete_field(self, field_id: str):
        return await prisma.templatefield.delete(where={"id": field_id})

    async def reorder_fields(self, version_id: str, field_ids: list[str]):
        async with prisma.tx() as tx:
            for idx, fid in enumerate(field_ids):
                await tx.templatefield.update(
                    where={"id": fid},
                    data={"orderIndex": idx},
                )
            return await tx.templatefield.find_many(
                where={"templateVersionId": version_id},
                order={"orderIndex": "asc"},
            )


template_repository = TemplateRepository()
