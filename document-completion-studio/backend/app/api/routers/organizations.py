"""
Organization API Router
=======================
Defines HTTP routes for organization creation and membership management.
Delegates request execution to OrganizationController.
"""

from fastapi import APIRouter, Depends, status
from prisma.errors import UniqueViolationError

from app.controllers.organization_controller import organization_controller
from app.core.dependencies import get_current_user
from app.db.client import prisma
from app.schemas.organization import (
    OrganizationCreate,
    OrganizationMemberAddRequest,
    OrganizationMemberResponse,
    OrganizationMemberRoleUpdateRequest,
    OrganizationOwnershipTransferRequest,
    OrganizationResponse,
)

router = APIRouter(
    prefix="/organizations",
    tags=["Organizations"],
)


@router.post(
    "",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_organization(
    data: OrganizationCreate,
    user=Depends(get_current_user),
):
    """Creates a new organization workspace and assigns the caller as OWNER."""
    return await organization_controller.create_organization(data=data, user=user)


@router.get(
    "",
    response_model=list[OrganizationResponse],
)
async def list_organizations(
    user=Depends(get_current_user),
):
    """Lists all organizations the authenticated user belongs to."""
    return await organization_controller.list_organizations(user=user)


@router.post("/bootstrap", status_code=status.HTTP_200_OK)
async def bootstrap_personal_workspace(
    user=Depends(get_current_user),
):
    """Ensure the authenticated user has at least one personal Studio workspace and project."""
    existing = await prisma.membership.find_first(
        where={"userId": user.id},
        include={"organization": True},
    )
    if existing and existing.organization:
        return {
            "id": existing.organization.id,
            "name": existing.organization.name,
            "slug": existing.organization.slug,
            "role": getattr(existing.role, "value", existing.role),
        }

    slug = f"studio-{user.id}"
    try:
        async with prisma.tx() as tx:
            org = await tx.organization.create(
                data={
                    "name": "Personal Workspace",
                    "slug": slug,
                    "createdById": user.id,
                }
            )
            await tx.membership.create(
                data={
                    "userId": user.id,
                    "organizationId": org.id,
                    "role": "OWNER",
                }
            )
            await tx.project.create(
                data={
                    "name": "Default Workspace",
                    "slug": "default",
                    "organizationId": org.id,
                }
            )
        return {
            "id": org.id,
            "name": org.name,
            "slug": org.slug,
            "role": "OWNER",
        }
    except UniqueViolationError:
        existing_after_conflict = await prisma.membership.find_first(
            where={"userId": user.id},
            include={"organization": True},
        )
        if existing_after_conflict and existing_after_conflict.organization:
            return {
                "id": existing_after_conflict.organization.id,
                "name": existing_after_conflict.organization.name,
                "slug": existing_after_conflict.organization.slug,
                "role": getattr(
                    existing_after_conflict.role,
                    "value",
                    existing_after_conflict.role,
                ),
            }
        raise


@router.get(
    "/{org_id}/members",
    response_model=list[OrganizationMemberResponse],
)
async def list_organization_members(
    org_id: str,
    user=Depends(get_current_user),
):
    """List organization members (requires OWNER or ADMIN membership)."""
    return await organization_controller.list_members(org_id=org_id, user=user)


@router.post(
    "/{org_id}/members",
    response_model=OrganizationMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_organization_member(
    org_id: str,
    data: OrganizationMemberAddRequest,
    user=Depends(get_current_user),
):
    """Add an existing registered user to the organization."""
    return await organization_controller.add_member(
        org_id=org_id,
        data=data,
        user=user,
    )


@router.patch(
    "/{org_id}/members/{user_id}",
    response_model=OrganizationMemberResponse,
)
async def update_organization_member_role(
    org_id: str,
    user_id: str,
    data: OrganizationMemberRoleUpdateRequest,
    user=Depends(get_current_user),
):
    """Update an organization member's role."""
    return await organization_controller.update_member_role(
        org_id=org_id,
        target_user_id=user_id,
        data=data,
        user=user,
    )


@router.delete(
    "/{org_id}/members/{user_id}",
)
async def remove_organization_member(
    org_id: str,
    user_id: str,
    user=Depends(get_current_user),
):
    """Remove a member from the organization."""
    return await organization_controller.remove_member(
        org_id=org_id,
        target_user_id=user_id,
        user=user,
    )


@router.post(
    "/{org_id}/transfer-ownership",
    response_model=OrganizationMemberResponse,
)
async def transfer_organization_ownership(
    org_id: str,
    data: OrganizationOwnershipTransferRequest,
    user=Depends(get_current_user),
):
    """Explicitly transfer organization ownership to an existing member."""
    return await organization_controller.transfer_ownership(
        org_id=org_id,
        data=data,
        user=user,
    )
