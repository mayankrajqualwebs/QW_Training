"""
Resource Sharing Router (for explicit VIEWER access).
"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.core.authorization import authorize_session_write, authorize_template_write
from app.core.dependencies import get_current_user
from app.db.client import prisma

router = APIRouter(prefix="/shares", tags=["Shares"])


class ShareCreateRequest(BaseModel):
    resource_type: str
    resource_id: str
    shared_with_user_id: str


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_share(
    payload: ShareCreateRequest,
    user=Depends(get_current_user),
):
    rtype = payload.resource_type.upper()
    if rtype not in {"TEMPLATE", "COMPLETION_SESSION"}:
        raise HTTPException(status_code=422, detail="Invalid resource_type")

    if rtype == "TEMPLATE":
        tpl = await prisma.documenttemplate.find_unique(where={"id": payload.resource_id})
        if not tpl:
            raise HTTPException(status_code=404, detail="Template not found")
        await authorize_template_write(user, tpl)
    else:
        sess = await prisma.documentcompletionsession.find_unique(where={"id": payload.resource_id})
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        await authorize_session_write(user, sess)

    await prisma.execute_raw(
        'INSERT INTO "ResourceShare" ("id", "resourceType", "resourceId", "sharedWithUserId", "grantedById") '
        'VALUES (gen_random_uuid()::text, $1::"ShareResourceType", $2, $3, $4) '
        'ON CONFLICT ("resourceType", "resourceId", "sharedWithUserId") DO NOTHING',
        rtype,
        payload.resource_id,
        payload.shared_with_user_id,
        user.id,
    )
    return {
        "resource_type": rtype,
        "resource_id": payload.resource_id,
        "shared_with_user_id": payload.shared_with_user_id,
    }


@router.delete("", status_code=status.HTTP_200_OK)
async def revoke_share(
    resource_type: str,
    resource_id: str,
    shared_with_user_id: str,
    user=Depends(get_current_user),
):
    rtype = resource_type.upper()
    if rtype not in {"TEMPLATE", "COMPLETION_SESSION"}:
        raise HTTPException(status_code=422, detail="Invalid resource_type")

    if rtype == "TEMPLATE":
        tpl = await prisma.documenttemplate.find_unique(where={"id": resource_id})
        if not tpl:
            raise HTTPException(status_code=404, detail="Template not found")
        await authorize_template_write(user, tpl)
    else:
        sess = await prisma.documentcompletionsession.find_unique(where={"id": resource_id})
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        await authorize_session_write(user, sess)

    await prisma.execute_raw(
        'DELETE FROM "ResourceShare" WHERE "resourceType"::text = $1 AND "resourceId" = $2 AND "sharedWithUserId" = $3',
        rtype,
        resource_id,
        shared_with_user_id,
    )
    return {"revoked": True}
