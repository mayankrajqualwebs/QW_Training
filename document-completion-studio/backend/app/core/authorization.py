"""
Centralized RBAC, Resource Ownership, and Sharing Authorization Helpers.
"""

import logging
from fastapi import HTTPException, status
from app.db.client import prisma

audit_logger = logging.getLogger("studio.audit")


def get_user_role(user) -> str:
    role = getattr(user, "platformRole", "USER")
    return role.value if hasattr(role, "value") else str(role)


def require_can_create(user) -> None:
    if get_user_role(user) == "VIEWER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewer role is read-only",
        )


def log_admin_action(admin_user, action: str, target_type: str, target_id: str) -> None:
    audit_logger.info(
        "ADMIN_AUDIT actor=%s action=%s target_type=%s target_id=%s",
        admin_user.id,
        action,
        target_type,
        target_id,
    )


async def _has_resource_share(resource_type: str, resource_id: str, user_id: str) -> bool:
    rows = await prisma.query_raw(
        'SELECT 1 FROM "ResourceShare" WHERE "resourceType"::text = $1 AND "resourceId" = $2 AND "sharedWithUserId" = $3 LIMIT 1',
        resource_type,
        resource_id,
        user_id,
    )
    return len(rows) > 0


async def authorize_template_read(user, template) -> None:
    role = get_user_role(user)
    if role == "ADMIN":
        if template.createdById != user.id:
            log_admin_action(user, "READ_TEMPLATE", "TEMPLATE", template.id)
        return
    if template.createdById == user.id:
        return
    if await _has_resource_share("TEMPLATE", template.id, user.id):
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


async def authorize_template_write(user, template) -> None:
    role = get_user_role(user)
    if role == "VIEWER":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Viewer role is read-only")
    if role == "ADMIN":
        if template.createdById != user.id:
            log_admin_action(user, "WRITE_TEMPLATE", "TEMPLATE", template.id)
        return
    if template.createdById == user.id:
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


async def authorize_session_read(user, session) -> None:
    role = get_user_role(user)
    if role == "ADMIN":
        if session.userId != user.id:
            log_admin_action(user, "READ_SESSION", "COMPLETION_SESSION", session.id)
        return
    if session.userId == user.id:
        return
    if await _has_resource_share("COMPLETION_SESSION", session.id, user.id):
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


async def authorize_session_write(user, session) -> None:
    role = get_user_role(user)
    if role == "VIEWER":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Viewer role is read-only")
    if role == "ADMIN":
        if session.userId != user.id:
            log_admin_action(user, "WRITE_SESSION", "COMPLETION_SESSION", session.id)
        return
    if session.userId == user.id:
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
