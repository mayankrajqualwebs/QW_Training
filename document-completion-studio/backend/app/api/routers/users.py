"""
User Management Router (ADMIN only).
"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.core.authorization import get_user_role, log_admin_action
from app.core.dependencies import get_current_admin
from app.db.client import prisma

router = APIRouter(prefix="/users", tags=["Users"])


class UserRoleUpdate(BaseModel):
    role: str


@router.get("")
async def list_users(admin=Depends(get_current_admin)):
    users = await prisma.user.find_many(order={"createdAt": "desc"})
    return [
        {
            "id": u.id,
            "email": u.email,
            "role": get_user_role(u),
            "created_at": u.createdAt.isoformat() if u.createdAt else None,
        }
        for u in users
    ]


@router.patch("/{user_id}/role")
async def update_user_role(
    user_id: str,
    payload: UserRoleUpdate,
    admin=Depends(get_current_admin),
):
    role = payload.role.upper()
    if role not in {"ADMIN", "USER", "VIEWER"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Role must be ADMIN, USER, or VIEWER",
        )
    target = await prisma.user.find_unique(where={"id": user_id})
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    await prisma.execute_raw(
        'UPDATE "User" SET "platformRole" = $1::"PlatformRole" WHERE "id" = $2',
        role,
        user_id,
    )
    log_admin_action(admin, f"SET_ROLE_{role}", "USER", user_id)
    return {"id": user_id, "role": role}
