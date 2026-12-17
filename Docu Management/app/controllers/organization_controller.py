"""
Organization Controller
=======================
Handles HTTP requests and responses for organization provisioning and
membership management.
"""

from typing import Any

from fastapi import HTTPException, status

from app.schemas.organization import (
    OrganizationCreate,
    OrganizationMemberAddRequest,
    OrganizationMemberResponse,
    OrganizationMemberRoleUpdateRequest,
    OrganizationOwnershipTransferRequest,
    OrganizationResponse,
)
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceError,
    ValidationError as ServiceValidationError,
)
from app.services.organization_service import (
    OrganizationService,
    organization_service,
)


class OrganizationController:
    """Controller for organization tenant and membership management."""

    def __init__(self, service: OrganizationService = organization_service):
        self.service = service

    def _handle_service_error(self, exc: ServiceError) -> None:
        if isinstance(exc, NotFoundError):
            code = status.HTTP_404_NOT_FOUND
        elif isinstance(exc, ForbiddenError):
            code = status.HTTP_403_FORBIDDEN
        elif isinstance(exc, ConflictError):
            code = status.HTTP_409_CONFLICT
        elif isinstance(exc, ServiceValidationError):
            code = status.HTTP_422_UNPROCESSABLE_CONTENT
        else:
            code = status.HTTP_500_INTERNAL_SERVER_ERROR
        raise HTTPException(status_code=code, detail=exc.message) from exc

    async def create_organization(
        self,
        data: OrganizationCreate,
        user: Any,
    ) -> OrganizationResponse:
        """Handles organization creation requests."""
        role_val = (
            getattr(user.platformRole, "value", str(user.platformRole))
            if hasattr(user, "platformRole")
            else "USER"
        )
        if role_val != "ADMIN":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Regular users cannot create organizations. Contact an administrator.",
            )
        try:
            return await self.service.create_organization(
                data=data,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def list_organizations(
        self,
        user: Any,
    ) -> list[OrganizationResponse]:
        """Handles listing organizations for the authenticated user."""
        return await self.service.list_user_organizations(user_id=user.id)

    async def list_members(
        self,
        org_id: str,
        user: Any,
    ) -> list[OrganizationMemberResponse]:
        try:
            return await self.service.list_members(
                org_id=org_id,
                actor_user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def add_member(
        self,
        org_id: str,
        data: OrganizationMemberAddRequest,
        user: Any,
    ) -> OrganizationMemberResponse:
        try:
            return await self.service.add_member(
                org_id=org_id,
                actor_user_id=user.id,
                data=data,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def update_member_role(
        self,
        org_id: str,
        target_user_id: str,
        data: OrganizationMemberRoleUpdateRequest,
        user: Any,
    ) -> OrganizationMemberResponse:
        try:
            return await self.service.update_member_role(
                org_id=org_id,
                actor_user_id=user.id,
                target_user_id=target_user_id,
                data=data,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def remove_member(
        self,
        org_id: str,
        target_user_id: str,
        user: Any,
    ) -> dict[str, str]:
        try:
            return await self.service.remove_member(
                org_id=org_id,
                actor_user_id=user.id,
                target_user_id=target_user_id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def transfer_ownership(
        self,
        org_id: str,
        data: OrganizationOwnershipTransferRequest,
        user: Any,
    ) -> OrganizationMemberResponse:
        try:
            return await self.service.transfer_ownership(
                org_id=org_id,
                actor_user_id=user.id,
                target_user_id=data.targetUserId,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


organization_controller = OrganizationController()
