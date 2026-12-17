"""
Phase 4B Tests — Organization Membership Management
===================================================
Covers OWNER/ADMIN/DEVELOPER/VIEWER/Platform-ADMIN permission matrix,
duplicate/unknown user handling, cross-org isolation, self-modification guards,
last-OWNER protection, explicit ownership transfer, User.platformRole isolation,
and concurrent ownership-sensitive operations against TEST_DATABASE_URL.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import uuid

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from prisma import Prisma

from app.core.dependencies import get_current_user
from app.main import app


@pytest.fixture
def org_member_env():
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")
    assert test_database_url

    suffix = uuid.uuid4().hex[:10]
    state = {}

    async def _setup():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            owner = await db.user.create(
                data={
                    "email": f"om_owner_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            admin_user = await db.user.create(
                data={
                    "email": f"om_admin_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            other_admin = await db.user.create(
                data={
                    "email": f"om_admin2_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            dev_user = await db.user.create(
                data={
                    "email": f"om_dev_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            viewer_user = await db.user.create(
                data={
                    "email": f"om_viewer_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            candidate_user = await db.user.create(
                data={
                    "email": f"om_cand_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            platform_admin = await db.user.create(
                data={
                    "email": f"om_padmin_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "ADMIN",
                }
            )

            org1 = await db.organization.create(
                data={
                    "name": f"OM Org1 {suffix}",
                    "slug": f"om-org1-{suffix}",
                    "createdById": owner.id,
                }
            )
            org2 = await db.organization.create(
                data={
                    "name": f"OM Org2 {suffix}",
                    "slug": f"om-org2-{suffix}",
                    "createdById": owner.id,
                }
            )
            await db.membership.create(
                data={"userId": owner.id, "organizationId": org1.id, "role": "OWNER"}
            )
            await db.membership.create(
                data={"userId": owner.id, "organizationId": org2.id, "role": "OWNER"}
            )
            await db.membership.create(
                data={"userId": other_admin.id, "organizationId": org1.id, "role": "ADMIN"}
            )

            state.update(
                {
                    "owner": owner,
                    "admin_user": admin_user,
                    "other_admin": other_admin,
                    "dev_user": dev_user,
                    "viewer_user": viewer_user,
                    "candidate_user": candidate_user,
                    "platform_admin": platform_admin,
                    "org1": org1,
                    "org2": org2,
                }
            )
        finally:
            await db.disconnect()

    async def _teardown():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            await db.organization.delete(where={"id": state["org1"].id})
            await db.organization.delete(where={"id": state["org2"].id})
            for k in (
                "owner",
                "admin_user",
                "other_admin",
                "dev_user",
                "viewer_user",
                "candidate_user",
                "platform_admin",
            ):
                await db.user.delete(where={"id": state[k].id})
        finally:
            await db.disconnect()

    asyncio.run(_setup())
    orig = app.dependency_overrides.get(get_current_user)
    state["current_user"] = state["owner"]
    app.dependency_overrides[get_current_user] = lambda: state["current_user"]

    try:
        with TestClient(app) as client:
            state["client"] = client
            yield state
    finally:
        if orig is None:
            app.dependency_overrides.pop(get_current_user, None)
        else:
            app.dependency_overrides[get_current_user] = orig
        asyncio.run(_teardown())


def test_membership_permission_matrix_and_validation(org_member_env):
    client: TestClient = org_member_env["client"]
    org1_id = org_member_env["org1"].id
    org2_id = org_member_env["org2"].id
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")

    # 1. OWNER adds ADMIN, DEVELOPER, VIEWER (direct OWNER rejected with 422)
    assert (
        client.post(
            f"/organizations/{org1_id}/members",
            json={"email": org_member_env["admin_user"].email, "role": "OWNER"},
        ).status_code
        == 422
    )
    add_admin = client.post(
        f"/organizations/{org1_id}/members",
        json={"email": org_member_env["admin_user"].email, "role": "ADMIN"},
    )
    assert add_admin.status_code == 201
    assert add_admin.json()["role"] == "ADMIN"

    # Duplicate membership rejected (409)
    assert (
        client.post(
            f"/organizations/{org1_id}/members",
            json={"email": org_member_env["admin_user"].email, "role": "VIEWER"},
        ).status_code
        == 409
    )

    # Unknown email rejected (404)
    assert (
        client.post(
            f"/organizations/{org1_id}/members",
            json={"email": "nobody@example.com", "role": "VIEWER"},
        ).status_code
        == 404
    )

    # 2. ADMIN adds DEVELOPER and VIEWER; denied (403) adding ADMIN
    org_member_env["current_user"] = org_member_env["admin_user"]
    assert (
        client.post(
            f"/organizations/{org1_id}/members",
            json={"email": org_member_env["dev_user"].email, "role": "DEVELOPER"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/organizations/{org1_id}/members",
            json={"email": org_member_env["viewer_user"].email, "role": "VIEWER"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/organizations/{org1_id}/members",
            json={"email": org_member_env["candidate_user"].email, "role": "ADMIN"},
        ).status_code
        == 403
    )

    # 3. ADMIN can update DEVELOPER <-> VIEWER, but cannot modify ADMIN or OWNER
    assert (
        client.patch(
            f"/organizations/{org1_id}/members/{org_member_env['dev_user'].id}",
            json={"role": "VIEWER"},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/organizations/{org1_id}/members/{org_member_env['other_admin'].id}",
            json={"role": "VIEWER"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/organizations/{org1_id}/members/{org_member_env['other_admin'].id}"
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/organizations/{org1_id}/members/{org_member_env['owner'].id}",
            json={"role": "VIEWER"},
        ).status_code
        == 403
    )

    # Cross-org access denied (403)
    assert client.get(f"/organizations/{org2_id}/members").status_code == 403

    # 4. DEVELOPER, VIEWER, and Platform ADMIN without membership get 403
    for non_mgr in (
        org_member_env["dev_user"],
        org_member_env["viewer_user"],
        org_member_env["platform_admin"],
    ):
        org_member_env["current_user"] = non_mgr
        assert client.get(f"/organizations/{org1_id}/members").status_code == 403
        assert (
            client.post(
                f"/organizations/{org1_id}/members",
                json={"email": org_member_env["candidate_user"].email, "role": "VIEWER"},
            ).status_code
            == 403
        )

    # 5. Self-modification & self-removal blocked (403)
    org_member_env["current_user"] = org_member_env["owner"]
    assert (
        client.patch(
            f"/organizations/{org1_id}/members/{org_member_env['owner'].id}",
            json={"role": "ADMIN"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/organizations/{org1_id}/members/{org_member_env['owner'].id}"
        ).status_code
        == 403
    )

    # 6. OWNER updates roles and removes member
    assert (
        client.patch(
            f"/organizations/{org1_id}/members/{org_member_env['dev_user'].id}",
            json={"role": "ADMIN"},
        ).json()["role"]
        == "ADMIN"
    )
    assert (
        client.delete(
            f"/organizations/{org1_id}/members/{org_member_env['viewer_user'].id}"
        ).status_code
        == 200
    )

    # 7. User.platformRole remains unchanged ("USER") for promoted org ADMIN
    async def _check_platform_roles():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            u = await db.user.find_unique(where={"id": org_member_env["admin_user"].id})
            assert u.platformRole == "USER"
        finally:
            await db.disconnect()

    asyncio.run(_check_platform_roles())


def test_last_owner_protection_and_concurrent_ownership_transfer(org_member_env):
    from app.repositories.membership_repository import membership_repository

    client: TestClient = org_member_env["client"]
    org1_id = org_member_env["org1"].id
    owner_id = org_member_env["owner"].id
    other_admin_id = org_member_env["other_admin"].id
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")

    # Direct repository check: last OWNER cannot be demoted or deleted
    async def _check_last_owner():
        with pytest.raises(Exception) as exc1:
            await membership_repository.update_role_locked(
                organization_id=org1_id,
                target_user_id=owner_id,
                new_role="ADMIN",
            )
        assert "last owner" in str(exc1.value).lower()

        with pytest.raises(Exception) as exc2:
            await membership_repository.delete_membership_locked(
                organization_id=org1_id,
                target_user_id=owner_id,
            )
        assert "last owner" in str(exc2.value).lower()

    client.portal.call(_check_last_owner)

    # ADMIN cannot transfer ownership (403)
    org_member_env["current_user"] = org_member_env["other_admin"]
    assert (
        client.post(
            f"/organizations/{org1_id}/transfer-ownership",
            json={"targetUserId": other_admin_id},
        ).status_code
        == 403
    )

    # Concurrent ownership transfers by OWNER: only one succeeds, leaving exactly 1 OWNER
    org_member_env["current_user"] = org_member_env["owner"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(
            client.post,
            f"/organizations/{org1_id}/transfer-ownership",
            json={"targetUserId": other_admin_id},
        )
        f2 = pool.submit(
            client.post,
            f"/organizations/{org1_id}/transfer-ownership",
            json={"targetUserId": other_admin_id},
        )
        r1 = f1.result()
        r2 = f2.result()

    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 403]

    # Verify exactly 1 OWNER (other_admin) and caller demoted to ADMIN
    async def _verify_single_owner():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            owners = await db.membership.find_many(
                where={"organizationId": org1_id, "role": "OWNER"}
            )
            assert len(owners) == 1
            assert owners[0].userId == other_admin_id

            old_owner_m = await db.membership.find_unique(
                where={
                    "userId_organizationId": {
                        "userId": owner_id,
                        "organizationId": org1_id,
                    }
                }
            )
            assert old_owner_m.role == "ADMIN"
        finally:
            await db.disconnect()

    asyncio.run(_verify_single_owner())
