"""
Organization Service
====================
Business logic for organization creation, membership lookup, role management,
and tenant isolation.
"""

from __future__ import annotations

from typing import Any

from app.repositories.membership_repository import (
    MembershipRepository,
    membership_repository,
)
from app.repositories.organization_repository import (
    OrganizationRepository,
    organization_repository,
)
from app.repositories.user_repository import UserRepository, user_repository
from app.schemas.organization import (
    MembershipRoleEnum,
    OrganizationCreate,
    OrganizationMemberAddRequest,
    OrganizationMemberResponse,
    OrganizationMemberRoleUpdateRequest,
    OrganizationResponse,
)
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)


class OrganizationService:
    """Service handling multi-tenant organization provisioning and memberships."""

    def __init__(
        self,
        org_repo: OrganizationRepository = organization_repository,
        membership_repo: MembershipRepository = membership_repository,
        user_repo: UserRepository = user_repository,
    ):
        self.org_repo = org_repo
        self.membership_repo = membership_repo
        self.user_repo = user_repo

    @staticmethod
    def _role_str(role: Any) -> str:
        return getattr(role, "value", str(role))

    @staticmethod
    def _to_member_response(membership: Any) -> OrganizationMemberResponse:
        return OrganizationMemberResponse(
            userId=membership.userId,
            email=membership.user.email,
            role=MembershipRoleEnum(
                getattr(membership.role, "value", str(membership.role))
            ),
            createdAt=membership.createdAt,
        )

    async def _require_manager(self, org_id: str, actor_user_id: str) -> str:
        """
        Verify organization exists and caller holds OWNER or ADMIN membership.
        Never uses User.platformRole as a substitute for Membership.role.
        """
        org = await self.org_repo.get_by_id(org_id)
        if org is None:
            raise NotFoundError("Organization not found")

        membership = await self.membership_repo.get_by_user_and_org(
            actor_user_id, org_id
        )
        if membership is None:
            raise ForbiddenError("You do not have access to this organization")

        actor_role = self._role_str(membership.role)
        if actor_role not in ("OWNER", "ADMIN"):
            raise ForbiddenError(
                "Only organization owners and admins can manage members"
            )
        return actor_role

    async def create_organization(
        self,
        data: OrganizationCreate,
        user_id: str,
    ) -> OrganizationResponse:
        """
        Creates an organization and establishes the creator as OWNER.
        Enforces global slug uniqueness.
        """
        existing = await self.org_repo.get_by_slug(data.slug)
        if existing is not None:
            raise ConflictError("Organization slug already exists")

        organization = await self.org_repo.create_with_owner(
            name=data.name,
            slug=data.slug,
            user_id=user_id,
        )

        return OrganizationResponse(
            id=organization.id,
            name=organization.name,
            slug=organization.slug,
            role="OWNER",
        )

    async def list_user_organizations(
        self,
        user_id: str,
    ) -> list[OrganizationResponse]:
        """Lists all organizations the user is an active member of."""
        memberships = await self.membership_repo.list_by_user(user_id)

        return [
            OrganizationResponse(
                id=membership.organization.id,
                name=membership.organization.name,
                slug=membership.organization.slug,
                role=membership.role,
            )
            for membership in memberships
        ]

    # ------------------------------------------------------------------
    # Organization Membership Management
    # ------------------------------------------------------------------

    async def list_members(
        self,
        *,
        org_id: str,
        actor_user_id: str,
    ) -> list[OrganizationMemberResponse]:
        await self._require_manager(org_id, actor_user_id)
        members = await self.membership_repo.list_by_organization(org_id)
        return [self._to_member_response(m) for m in members]

    async def add_member(
        self,
        *,
        org_id: str,
        actor_user_id: str,
        data: OrganizationMemberAddRequest,
    ) -> OrganizationMemberResponse:
        actor_role = await self._require_manager(org_id, actor_user_id)
        target_role = data.role.value

        if target_role == "OWNER":
            raise ValidationError(
                "Cannot assign OWNER directly; use ownership transfer"
            )
        if actor_role == "ADMIN" and target_role == "ADMIN":
            raise ForbiddenError("Only organization owners can add admins")

        target_user = await self.user_repo.get_by_email(
            data.email.strip().lower()
        )
        if target_user is None:
            raise NotFoundError("No registered user found with that email")

        existing = await self.membership_repo.get_by_user_and_org(
            target_user.id, org_id
        )
        if existing is not None:
            raise ConflictError("User is already a member of this organization")

        created = await self.membership_repo.create_membership(
            user_id=target_user.id,
            organization_id=org_id,
            role=target_role,
        )
        return self._to_member_response(created)

    async def update_member_role(
        self,
        *,
        org_id: str,
        actor_user_id: str,
        target_user_id: str,
        data: OrganizationMemberRoleUpdateRequest,
    ) -> OrganizationMemberResponse:
        actor_role = await self._require_manager(org_id, actor_user_id)
        new_role = data.role.value

        if new_role == "OWNER":
            raise ValidationError(
                "Cannot promote to OWNER directly; use ownership transfer"
            )
        if actor_user_id == target_user_id:
            raise ForbiddenError("Users cannot modify their own membership role")

        target_membership = await self.membership_repo.get_by_user_and_org(
            target_user_id, org_id
        )
        if target_membership is None:
            raise NotFoundError("Organization member not found")

        target_current_role = self._role_str(target_membership.role)
        if actor_role == "ADMIN" and target_current_role in ("OWNER", "ADMIN"):
            raise ForbiddenError(
                "Admins can only modify developers and viewers"
            )

        updated = await self.membership_repo.update_role_locked(
            organization_id=org_id,
            target_user_id=target_user_id,
            new_role=new_role,
        )
        return self._to_member_response(updated)

    async def remove_member(
        self,
        *,
        org_id: str,
        actor_user_id: str,
        target_user_id: str,
    ) -> dict[str, str]:
        actor_role = await self._require_manager(org_id, actor_user_id)

        if actor_user_id == target_user_id:
            raise ForbiddenError(
                "Users cannot remove themselves from the organization"
            )

        target_membership = await self.membership_repo.get_by_user_and_org(
            target_user_id, org_id
        )
        if target_membership is None:
            raise NotFoundError("Organization member not found")

        target_current_role = self._role_str(target_membership.role)
        if actor_role == "ADMIN" and target_current_role in ("OWNER", "ADMIN"):
            raise ForbiddenError(
                "Admins can only remove developers and viewers"
            )

        await self.membership_repo.delete_membership_locked(
            organization_id=org_id,
            target_user_id=target_user_id,
        )
        return {"status": "removed", "userId": target_user_id}

    async def transfer_ownership(
        self,
        *,
        org_id: str,
        actor_user_id: str,
        target_user_id: str,
    ) -> OrganizationMemberResponse:
        actor_role = await self._require_manager(org_id, actor_user_id)
        if actor_role != "OWNER":
            raise ForbiddenError(
                "Only an organization owner can transfer ownership"
            )
        if actor_user_id == target_user_id:
            raise ValidationError("Cannot transfer ownership to yourself")

        new_owner = await self.membership_repo.transfer_ownership_locked(
            organization_id=org_id,
            current_owner_id=actor_user_id,
            target_user_id=target_user_id,
        )
        return self._to_member_response(new_owner)


organization_service = OrganizationService()
