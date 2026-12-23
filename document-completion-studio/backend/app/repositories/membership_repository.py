"""
Membership Repository
=====================
Handles database queries and transactional mutations for Organization Membership records.
"""

from __future__ import annotations

from typing import Optional

from prisma.models import Membership

from app.db.client import prisma
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError


class MembershipRepository:
    """Repository handling database operations for user organization memberships."""

    async def get_by_user_and_org(
        self,
        user_id: str,
        organization_id: str,
    ) -> Optional[Membership]:
        """Fetch a specific membership record by user ID and organization ID."""
        return await prisma.membership.find_unique(
            where={
                "userId_organizationId": {
                    "userId": user_id,
                    "organizationId": organization_id,
                }
            },
            include={"user": True},
        )

    async def list_by_user(self, user_id: str) -> list[Membership]:
        """Fetch all organization memberships for a user, eagerly including organization data."""
        return await prisma.membership.find_many(
            where={"userId": user_id},
            include={"organization": True},
        )

    async def list_by_organization(self, organization_id: str) -> list[Membership]:
        """Fetch all memberships for an organization with user details."""
        return await prisma.membership.find_many(
            where={"organizationId": organization_id},
            include={"user": True},
            order={"createdAt": "asc"},
        )

    async def create_membership(
        self,
        *,
        user_id: str,
        organization_id: str,
        role: str,
    ) -> Membership:
        """Create a new membership record."""
        return await prisma.membership.create(
            data={
                "userId": user_id,
                "organizationId": organization_id,
                "role": role,
            },
            include={"user": True},
        )

    async def count_owners(self, organization_id: str) -> int:
        """Count OWNER memberships in an organization."""
        return await prisma.membership.count(
            where={"organizationId": organization_id, "role": "OWNER"}
        )

    async def update_role_locked(
        self,
        *,
        organization_id: str,
        target_user_id: str,
        new_role: str,
    ) -> Membership:
        """
        Atomically lock the organization row, verify target membership and
        last-OWNER protection, and update the member's role.
        """
        async with prisma.tx() as tx:
            locked = await tx.query_raw(
                'SELECT "id" FROM "Organization" WHERE "id" = $1 FOR UPDATE',
                organization_id,
            )
            if not locked:
                raise NotFoundError("Organization not found")

            target = await tx.membership.find_unique(
                where={
                    "userId_organizationId": {
                        "userId": target_user_id,
                        "organizationId": organization_id,
                    }
                },
                include={"user": True},
            )
            if not target:
                raise NotFoundError("Organization member not found")

            current_role = getattr(target.role, "value", target.role)
            if current_role == "OWNER" and new_role != "OWNER":
                owner_count = await tx.membership.count(
                    where={"organizationId": organization_id, "role": "OWNER"}
                )
                if owner_count <= 1:
                    raise ConflictError(
                        "Cannot demote the last owner of the organization"
                    )

            return await tx.membership.update(
                where={"id": target.id},
                data={"role": new_role},
                include={"user": True},
            )

    async def delete_membership_locked(
        self,
        *,
        organization_id: str,
        target_user_id: str,
    ) -> None:
        """
        Atomically lock the organization row, verify target membership and
        last-OWNER protection, and delete the membership.
        """
        async with prisma.tx() as tx:
            locked = await tx.query_raw(
                'SELECT "id" FROM "Organization" WHERE "id" = $1 FOR UPDATE',
                organization_id,
            )
            if not locked:
                raise NotFoundError("Organization not found")

            target = await tx.membership.find_unique(
                where={
                    "userId_organizationId": {
                        "userId": target_user_id,
                        "organizationId": organization_id,
                    }
                }
            )
            if not target:
                raise NotFoundError("Organization member not found")

            current_role = getattr(target.role, "value", target.role)
            if current_role == "OWNER":
                owner_count = await tx.membership.count(
                    where={"organizationId": organization_id, "role": "OWNER"}
                )
                if owner_count <= 1:
                    raise ConflictError(
                        "Cannot remove the last owner of the organization"
                    )

            await tx.membership.delete(where={"id": target.id})

    async def transfer_ownership_locked(
        self,
        *,
        organization_id: str,
        current_owner_id: str,
        target_user_id: str,
    ) -> Membership:
        """
        Atomically lock the organization row, verify caller is OWNER and target
        is an existing member, promote target to OWNER, and demote caller to ADMIN.
        """
        async with prisma.tx() as tx:
            locked = await tx.query_raw(
                'SELECT "id" FROM "Organization" WHERE "id" = $1 FOR UPDATE',
                organization_id,
            )
            if not locked:
                raise NotFoundError("Organization not found")

            actor = await tx.membership.find_unique(
                where={
                    "userId_organizationId": {
                        "userId": current_owner_id,
                        "organizationId": organization_id,
                    }
                }
            )
            actor_role = getattr(actor.role, "value", actor.role) if actor else None
            if actor_role != "OWNER":
                raise ForbiddenError(
                    "Only an organization owner can transfer ownership"
                )

            target = await tx.membership.find_unique(
                where={
                    "userId_organizationId": {
                        "userId": target_user_id,
                        "organizationId": organization_id,
                    }
                },
                include={"user": True},
            )
            if not target:
                raise NotFoundError("Target user is not a member of this organization")

            await tx.membership.update(
                where={"id": actor.id},
                data={"role": "ADMIN"},
            )
            return await tx.membership.update(
                where={"id": target.id},
                data={"role": "OWNER"},
                include={"user": True},
            )


membership_repository = MembershipRepository()
