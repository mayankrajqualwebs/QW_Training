"""
Standalone Resource-Oriented Studio Endpoints (/templates, /completion-sessions, /files).
Enforces RBAC + resource ownership + explicit VIEWER sharing.
"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from prisma import Json
from pydantic import BaseModel

from app.core.authorization import (
    authorize_session_read,
    authorize_session_write,
    authorize_template_read,
    authorize_template_write,
    get_user_role,
    require_can_create,
)
from app.core.dependencies import get_current_user
from app.db.client import prisma
from app.services.change_review_service import change_review_service
from app.services.storage_service import storage_service

router = APIRouter(tags=["Studio Resources"])


@router.get("/templates")
async def list_studio_templates(user=Depends(get_current_user)):
    role = get_user_role(user)
    if role == "ADMIN":
        items = await prisma.documenttemplate.find_many(order={"updatedAt": "desc"})
    else:
        shared_rows = await prisma.query_raw(
            'SELECT "resourceId" FROM "ResourceShare" WHERE "resourceType"::text = \'TEMPLATE\' AND "sharedWithUserId" = $1',
            user.id,
        )
        shared_ids = [r["resourceId"] for r in shared_rows]
        where = (
            {"OR": [{"createdById": user.id}, {"id": {"in": shared_ids}}]}
            if shared_ids
            else {"createdById": user.id}
        )
        items = await prisma.documenttemplate.find_many(where=where, order={"updatedAt": "desc"})

    return [
        {
            "id": t.id,
            "name": t.name,
            "description": t.description,
            "format": getattr(t.format, "value", t.format),
            "status": getattr(t.status, "value", t.status),
            "created_by_id": t.createdById,
            "updated_at": t.updatedAt.isoformat() if t.updatedAt else None,
        }
        for t in items
    ]


@router.get("/templates/{template_id}")
async def get_studio_template(template_id: str, user=Depends(get_current_user)):
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    await authorize_template_read(user, tpl)
    return {
        "id": tpl.id,
        "name": tpl.name,
        "description": tpl.description,
        "format": getattr(tpl.format, "value", tpl.format),
        "status": getattr(tpl.status, "value", tpl.status),
        "created_by_id": tpl.createdById,
        "updated_at": tpl.updatedAt.isoformat() if tpl.updatedAt else None,
    }


@router.post("/templates/{template_id}/duplicate", status_code=status.HTTP_201_CREATED)
async def duplicate_studio_template(template_id: str, user=Depends(get_current_user)):
    require_can_create(user)
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    await authorize_template_read(user, tpl)

    copy_name = f"{tpl.name} (Copy)"
    dup = await prisma.documenttemplate.create(
        data={
            "name": copy_name,
            "description": tpl.description,
            "format": tpl.format,
            "status": "DRAFT",
            "createdById": user.id,
        }
    )
    # Copy latest version and its fields independently if present
    src_ver = await prisma.documenttemplateversion.find_first(
        where={"templateId": tpl.id},
        order={"versionNumber": "desc"},
        include={"fields": True},
    )
    if src_ver:
        new_ver = await prisma.documenttemplateversion.create(
            data={
                "templateId": dup.id,
                "versionNumber": 1,
                "status": "DRAFT",
                "sourceFileVersionId": src_ver.sourceFileVersionId,
                "createdById": user.id,
            }
        )
        for f in (src_ver.fields or []):
            await prisma.templatefield.create(
                data={
                    "templateVersionId": new_ver.id,
                    "key": f.key,
                    "label": f.label,
                    "fieldType": f.fieldType,
                    "required": f.required,
                    "orderIndex": f.orderIndex,
                    "questionPrompt": f.questionPrompt,
                    "documentMapping": Json(f.documentMapping) if f.documentMapping is not None else Json({}),
                }
            )
    return {
        "id": dup.id,
        "name": dup.name,
        "description": dup.description,
        "format": getattr(dup.format, "value", dup.format),
        "status": getattr(dup.status, "value", dup.status),
        "created_by_id": dup.createdById,
        "updated_at": dup.updatedAt.isoformat() if dup.updatedAt else None,
    }


@router.post("/templates/{template_id}/archive", status_code=status.HTTP_200_OK)
async def archive_studio_template(template_id: str, user=Depends(get_current_user)):
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    await authorize_template_write(user, tpl)
    updated = await prisma.documenttemplate.update(
        where={"id": tpl.id},
        data={"status": "ARCHIVED", "archivedById": user.id},
    )
    return {
        "id": updated.id,
        "name": updated.name,
        "status": getattr(updated.status, "value", updated.status),
    }


class StudioFieldCreate(BaseModel):
    key: str
    label: str
    field_type: str = "TEXT"
    required: bool = True
    placeholder: str | None = None
    help_text: str | None = None
    validation_rules: dict | None = None


class StudioFieldUpdate(BaseModel):
    key: str | None = None
    label: str | None = None
    field_type: str | None = None
    required: bool | None = None
    placeholder: str | None = None
    help_text: str | None = None
    validation_rules: dict | None = None


def _serialize_field(f) -> dict:
    return {
        "id": f.id,
        "key": f.key,
        "label": f.label,
        "field_type": getattr(f.fieldType, "value", f.fieldType),
        "required": f.required,
        "order_index": f.orderIndex,
        "question_prompt": getattr(f, "questionPrompt", None),
        "help_text": getattr(f, "helpText", None),
        "validation_rules": f.validationRules,
        "document_mapping": f.documentMapping,
    }


@router.get("/templates/{template_id}/versions")
async def list_studio_template_versions(template_id: str, user=Depends(get_current_user)):
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    await authorize_template_read(user, tpl)
    versions = await prisma.documenttemplateversion.find_many(
        where={"templateId": tpl.id},
        include={"fields": True},
        order={"versionNumber": "desc"},
    )
    return [
        {
            "id": v.id,
            "version_number": v.versionNumber,
            "status": getattr(v.status, "value", v.status),
            "source_file_version_id": v.sourceFileVersionId,
            "fields": [_serialize_field(f) for f in sorted(v.fields or [], key=lambda x: x.orderIndex)],
        }
        for v in versions
    ]


@router.post("/templates/{template_id}/versions/{version_id}/fields", status_code=status.HTTP_201_CREATED)
async def create_studio_field(
    template_id: str,
    version_id: str,
    payload: StudioFieldCreate,
    user=Depends(get_current_user),
):
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")
    await authorize_template_write(user, tpl)

    ver = await prisma.documenttemplateversion.find_unique(where={"id": version_id})
    if not ver or ver.templateId != tpl.id:
        raise HTTPException(status_code=404, detail="Template version not found")
    if getattr(ver.status, "value", ver.status) == "PUBLISHED":
        raise HTTPException(status_code=409, detail="Published versions are immutable")

    existing_count = await prisma.templatefield.count(where={"templateVersionId": ver.id})
    create_data = {
        "templateVersionId": ver.id,
        "key": payload.key.strip(),
        "label": payload.label.strip(),
        "fieldType": payload.field_type.upper(),
        "required": payload.required,
        "orderIndex": existing_count,
        "questionPrompt": f"Please provide {payload.label.strip()}",
        "documentMapping": Json({"origin": "MANUAL"}),
    }
    if payload.validation_rules is not None:
        create_data["validationRules"] = Json(payload.validation_rules)

    field = await prisma.templatefield.create(data=create_data)
    return _serialize_field(field)


@router.patch("/templates/{template_id}/versions/{version_id}/fields/{field_id}")
async def update_studio_field(
    template_id: str,
    version_id: str,
    field_id: str,
    payload: StudioFieldUpdate,
    user=Depends(get_current_user),
):
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")
    await authorize_template_write(user, tpl)

    ver = await prisma.documenttemplateversion.find_unique(where={"id": version_id})
    if not ver or ver.templateId != tpl.id:
        raise HTTPException(status_code=404, detail="Template version not found")
    if getattr(ver.status, "value", ver.status) == "PUBLISHED":
        raise HTTPException(status_code=409, detail="Published versions are immutable")

    data = {}
    if payload.key is not None:
        data["key"] = payload.key.strip()
    if payload.label is not None:
        data["label"] = payload.label.strip()
    if payload.field_type is not None:
        data["fieldType"] = payload.field_type.upper()
    if payload.required is not None:
        data["required"] = payload.required
    if payload.validation_rules is not None:
        data["validationRules"] = Json(payload.validation_rules)

    updated = await prisma.templatefield.update(where={"id": field_id}, data=data)
    return _serialize_field(updated)


@router.delete("/templates/{template_id}/versions/{version_id}/fields/{field_id}")
async def delete_studio_field(
    template_id: str,
    version_id: str,
    field_id: str,
    user=Depends(get_current_user),
):
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")
    await authorize_template_write(user, tpl)

    ver = await prisma.documenttemplateversion.find_unique(where={"id": version_id})
    if not ver or ver.templateId != tpl.id:
        raise HTTPException(status_code=404, detail="Template version not found")
    if getattr(ver.status, "value", ver.status) == "PUBLISHED":
        raise HTTPException(status_code=409, detail="Published versions are immutable")

    await prisma.templatefield.delete(where={"id": field_id})
    return {"deleted": True}


@router.post("/templates/{template_id}/versions/{version_id}/publish")
async def publish_studio_version(
    template_id: str,
    version_id: str,
    user=Depends(get_current_user),
):
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")
    await authorize_template_write(user, tpl)

    ver = await prisma.documenttemplateversion.find_unique(where={"id": version_id})
    if not ver or ver.templateId != tpl.id:
        raise HTTPException(status_code=404, detail="Template version not found")

    await prisma.documenttemplateversion.update(
        where={"id": ver.id},
        data={"status": "PUBLISHED", "publishedById": user.id},
    )
    await prisma.documenttemplate.update(
        where={"id": tpl.id},
        data={"status": "PUBLISHED", "publishedVersionId": ver.id},
    )
    return {"id": ver.id, "status": "PUBLISHED"}


@router.get("/templates/{template_id}/versions/{version_id}/source-url")
async def get_studio_version_source_url(
    template_id: str,
    version_id: str,
    user=Depends(get_current_user),
):
    tpl = await prisma.documenttemplate.find_unique(where={"id": template_id})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")
    await authorize_template_read(user, tpl)

    ver = await prisma.documenttemplateversion.find_unique(
        where={"id": version_id},
        include={"sourceFileVersion": True},
    )
    if not ver or ver.templateId != tpl.id or not ver.sourceFileVersion:
        raise HTTPException(status_code=404, detail="Source file not found")

    fv = ver.sourceFileVersion
    url = await storage_service.generate_download_url(fv.objectKey)
    return {
        "url": url,
        "content_type": fv.contentType,
        "file_name": fv.objectKey.split("/")[-1],
    }


@router.post("/templates/upload-source", status_code=status.HTTP_201_CREATED)
async def upload_studio_template_source(
    format: str = Form(...),
    name: str = Form(...),
    description: str = Form(""),
    file: UploadFile = File(...),
    user=Depends(get_current_user),
):
    import uuid
    from app.services.completion.docx_field_discovery import discover_docx_fields
    from app.services.completion.pdf_field_discovery import discover_pdf_acroform_fields

    require_can_create(user)
    fmt = format.upper()
    if fmt not in {"DOCX", "FILLABLE_PDF"}:
        raise HTTPException(status_code=422, detail="Format must be DOCX or FILLABLE_PDF")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded file is empty")

    object_key = f"users/{user.id}/templates/{uuid.uuid4()}_{file.filename}"
    await storage_service.upload_file_content(object_key, content, file.content_type or "application/octet-stream")

    pf = await prisma.projectfile.create(
        data={
            "name": file.filename or "template",
            "originalName": file.filename or "template",
            "objectKey": object_key,
            "contentType": file.content_type or "application/octet-stream",
            "size": len(content),
            "status": "UPLOADED",
            "uploadedById": user.id,
        }
    )
    fv = await prisma.fileversion.create(
        data={
            "fileId": pf.id,
            "versionNumber": 1,
            "objectKey": object_key,
            "contentType": file.content_type or "application/octet-stream",
            "size": len(content),
            "uploadedById": user.id,
        }
    )
    tpl = await prisma.documenttemplate.create(
        data={
            "name": name.strip(),
            "description": description.strip() or None,
            "format": fmt,
            "status": "DRAFT",
            "createdById": user.id,
        }
    )
    ver = await prisma.documenttemplateversion.create(
        data={
            "templateId": tpl.id,
            "versionNumber": 1,
            "status": "DRAFT",
            "sourceFileVersionId": fv.id,
            "createdById": user.id,
        }
    )

    discovery_res = discover_docx_fields(content) if fmt == "DOCX" else discover_pdf_acroform_fields(content)
    discovered = discovery_res.get("suggestions") or discovery_res.get("detectedFields") or []
    for idx, d in enumerate(discovered):
        if isinstance(d, str):
            key = d
            label = d.replace("_", " ").title()
            ftype = "TEXT"
            req = True
            qprompt = f"Please provide {label}"
            dmapping = {}
        else:
            key = d.get("suggestedKey") or d.get("key") or f"field_{idx + 1}"
            label = d.get("label") or key
            ftype = (d.get("suggestedFieldType") or d.get("field_type") or d.get("fieldType") or "TEXT").upper()
            req = bool(d.get("required", True))
            qprompt = d.get("question_prompt") or d.get("questionPrompt") or f"Please provide {label}"
            dmapping = d.get("location") or d.get("document_mapping") or d.get("documentMapping") or {}
        await prisma.templatefield.create(
            data={
                "templateVersionId": ver.id,
                "key": key,
                "label": label,
                "fieldType": ftype,
                "required": req,
                "orderIndex": idx,
                "questionPrompt": qprompt,
                "documentMapping": Json(dmapping),
            }
        )

    return {
        "id": tpl.id,
        "name": tpl.name,
        "format": fmt,
        "status": "DRAFT",
        "version_id": ver.id,
        "detected_fields_count": len(discovered),
    }


@router.get("/completion-sessions")
async def list_studio_sessions(user=Depends(get_current_user)):
    role = get_user_role(user)
    if role == "ADMIN":
        items = await prisma.documentcompletionsession.find_many(
            include={"template": True},
            order={"updatedAt": "desc"},
        )
    else:
        shared_rows = await prisma.query_raw(
            'SELECT "resourceId" FROM "ResourceShare" WHERE "resourceType"::text = \'COMPLETION_SESSION\' AND "sharedWithUserId" = $1',
            user.id,
        )
        shared_ids = [r["resourceId"] for r in shared_rows]
        where = (
            {"OR": [{"userId": user.id}, {"id": {"in": shared_ids}}]}
            if shared_ids
            else {"userId": user.id}
        )
        items = await prisma.documentcompletionsession.find_many(
            where=where,
            include={"template": True},
            order={"updatedAt": "desc"},
        )

    return [
        {
            "id": s.id,
            "template_id": s.templateId,
            "template_name": s.template.name if s.template else None,
            "template_format": getattr(s.template.format, "value", s.template.format) if s.template else None,
            "template_version_id": s.templateVersionId,
            "user_id": s.userId,
            "status": getattr(s.status, "value", s.status),
            "updated_at": s.updatedAt.isoformat() if s.updatedAt else None,
        }
        for s in items
    ]


@router.get("/completion-sessions/{session_id}")
async def get_studio_session(session_id: str, user=Depends(get_current_user)):
    sess = await prisma.documentcompletionsession.find_unique(where={"id": session_id})
    if not sess:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    await authorize_session_read(user, sess)
    return {
        "id": sess.id,
        "template_id": sess.templateId,
        "template_version_id": sess.templateVersionId,
        "user_id": sess.userId,
        "status": getattr(sess.status, "value", sess.status),
        "updated_at": sess.updatedAt.isoformat() if sess.updatedAt else None,
    }


class ChangeProposalCreateRequest(BaseModel):
    field_id: str
    before_value: object | None = None
    proposed_value: object | None = None
    expected_value_version: int = 1


@router.get("/completion-sessions/{session_id}/changes")
async def list_session_changes(session_id: str, user=Depends(get_current_user)):
    sess = await prisma.documentcompletionsession.find_unique(where={"id": session_id})
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    await authorize_session_read(user, sess)
    return await change_review_service.list_proposals(session_id)


@router.post("/completion-sessions/{session_id}/changes", status_code=status.HTTP_201_CREATED)
async def create_session_change(
    session_id: str,
    payload: ChangeProposalCreateRequest,
    user=Depends(get_current_user),
):
    sess = await prisma.documentcompletionsession.find_unique(where={"id": session_id})
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    await authorize_session_write(user, sess)
    return await change_review_service.create_proposal(
        session_id=session_id,
        field_id=payload.field_id,
        before_value=payload.before_value,
        proposed_value=payload.proposed_value,
        expected_value_version=payload.expected_value_version,
        user_id=user.id,
    )


@router.post("/completion-sessions/{session_id}/changes/{change_id}/accept")
async def accept_session_change(
    session_id: str,
    change_id: str,
    user=Depends(get_current_user),
):
    sess = await prisma.documentcompletionsession.find_unique(where={"id": session_id})
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    await authorize_session_write(user, sess)
    return await change_review_service.accept_proposal(session_id, change_id, user.id)


@router.post("/completion-sessions/{session_id}/changes/{change_id}/reject")
async def reject_session_change(
    session_id: str,
    change_id: str,
    user=Depends(get_current_user),
):
    sess = await prisma.documentcompletionsession.find_unique(where={"id": session_id})
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    await authorize_session_write(user, sess)
    return await change_review_service.reject_proposal(session_id, change_id, user.id)


@router.post("/completion-sessions/{session_id}/changes/bulk-accept")
async def bulk_accept_session_changes(session_id: str, user=Depends(get_current_user)):
    sess = await prisma.documentcompletionsession.find_unique(where={"id": session_id})
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    await authorize_session_write(user, sess)
    return await change_review_service.bulk_accept_proposals(session_id, user.id)


@router.get("/files")
async def list_studio_files(user=Depends(get_current_user)):
    role = get_user_role(user)
    where = {} if role == "ADMIN" else {"uploadedById": user.id}
    items = await prisma.projectfile.find_many(where=where, order={"createdAt": "desc"})
    return [
        {
            "id": f.id,
            "name": f.name,
            "original_name": f.originalName,
            "content_type": f.contentType,
            "uploaded_by_id": f.uploadedById,
            "created_at": f.createdAt.isoformat() if f.createdAt else None,
        }
        for f in items
    ]
