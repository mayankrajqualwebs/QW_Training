"""
Phase 2 Tests — Completion Sessions & Deterministic Validation
==============================================================
Covers deterministic validation for all 7 field types, session creation from
published templates, draft/archived rejection, template-version pinning, multi-answer
submission, completeness recalculation, persistence across requests, RBAC, and
cross-project/cross-org isolation.
"""

from __future__ import annotations

import asyncio
from io import BytesIO
from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock, patch

import docx
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from prisma import Prisma

from app.core.dependencies import get_current_user
from app.main import app
from app.services.completion_validation_service import validate_field_value

DOCX_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _make_docx_bytes(text: str) -> bytes:
    doc = docx.Document()
    doc.add_paragraph(text)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Unit tests: Deterministic Field Validation
# ---------------------------------------------------------------------------


def _field(
    *,
    key: str = "f",
    label: str = "Field",
    field_type: str = "TEXT",
    required: bool = True,
    rules: dict | None = None,
):
    return SimpleNamespace(
        key=key,
        label=label,
        fieldType=field_type,
        required=required,
        validationRules=rules,
    )


def test_deterministic_validation_all_field_types_and_rules():
    # TEXT
    f_text = _field(field_type="TEXT", rules={"minLength": 2, "maxLength": 10, "pattern": r"[A-Za-z ]+"})
    assert validate_field_value(f_text, "  Alice  ").status == "VALID"
    assert validate_field_value(f_text, "A").status == "INVALID"
    assert validate_field_value(f_text, "12345").status == "INVALID"
    assert validate_field_value(f_text, True).status == "INVALID"
    assert validate_field_value(f_text, "   ").status == "MISSING"

    # NUMBER (0 is valid, bool is rejected)
    f_num = _field(field_type="NUMBER", rules={"minValue": 0, "maxValue": 100})
    assert validate_field_value(f_num, 0).status == "VALID"
    assert validate_field_value(f_num, "42.5").normalized_value == 42.5
    assert validate_field_value(f_num, -1).status == "INVALID"
    assert validate_field_value(f_num, True).status == "INVALID"
    assert validate_field_value(f_num, "abc").status == "INVALID"

    # DATE (strict YYYY-MM-DD)
    f_date = _field(field_type="DATE")
    assert validate_field_value(f_date, "2026-12-16").normalized_value == "2026-12-16"
    assert validate_field_value(f_date, "2026-02-30").status == "INVALID"
    assert validate_field_value(f_date, "12/16/2026").status == "INVALID"

    # BOOLEAN (False is valid and not empty; "maybe" / 1 rejected)
    f_bool = _field(field_type="BOOLEAN")
    res_false = validate_field_value(f_bool, False)
    assert res_false.status == "VALID" and res_false.normalized_value is False
    assert validate_field_value(f_bool, "true").normalized_value is True
    assert validate_field_value(f_bool, "maybe").status == "INVALID"
    assert validate_field_value(f_bool, 1).status == "INVALID"

    # SELECT
    f_sel = _field(field_type="SELECT", rules={"options": ["LLC", "Corp"]})
    assert validate_field_value(f_sel, "LLC").status == "VALID"
    assert validate_field_value(f_sel, "Partnership").status == "INVALID"

    # EMAIL
    f_email = _field(field_type="EMAIL")
    assert validate_field_value(f_email, "user@example.com").status == "VALID"
    assert validate_field_value(f_email, "not-an-email").status == "INVALID"

    # PHONE
    f_phone = _field(field_type="PHONE")
    assert validate_field_value(f_phone, "+1 (555) 123-4567").status == "VALID"
    assert validate_field_value(f_phone, "123").status == "INVALID"

    # Optional field accepts None / empty string as VALID
    f_opt = _field(field_type="TEXT", required=False)
    res_opt = validate_field_value(f_opt, "")
    assert res_opt.status == "VALID" and res_opt.normalized_value is None


# ---------------------------------------------------------------------------
# Integration tests: Completion Session API + TEST_DATABASE_URL
# ---------------------------------------------------------------------------


@pytest.fixture
def session_env():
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
                    "email": f"cs_owner_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            viewer = await db.user.create(
                data={
                    "email": f"cs_viewer_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "USER",
                }
            )
            padmin = await db.user.create(
                data={
                    "email": f"cs_padmin_{suffix}@example.com",
                    "passwordHash": "x",
                    "platformRole": "ADMIN",
                }
            )
            org1 = await db.organization.create(
                data={
                    "name": f"CS Org1 {suffix}",
                    "slug": f"cs-org1-{suffix}",
                    "createdById": owner.id,
                }
            )
            org2 = await db.organization.create(
                data={
                    "name": f"CS Org2 {suffix}",
                    "slug": f"cs-org2-{suffix}",
                    "createdById": owner.id,
                }
            )
            await db.membership.create(
                data={"userId": owner.id, "organizationId": org1.id, "role": "OWNER"}
            )
            await db.membership.create(
                data={"userId": viewer.id, "organizationId": org1.id, "role": "VIEWER"}
            )
            proj1 = await db.project.create(
                data={
                    "name": f"CS Proj1 {suffix}",
                    "slug": f"cs-proj1-{suffix}",
                    "organizationId": org1.id,
                }
            )
            proj2 = await db.project.create(
                data={
                    "name": f"CS Proj2 {suffix}",
                    "slug": f"cs-proj2-{suffix}",
                    "organizationId": org2.id,
                }
            )
            state.update(
                {
                    "owner": owner,
                    "viewer": viewer,
                    "padmin": padmin,
                    "org1": org1,
                    "org2": org2,
                    "proj1": proj1,
                    "proj2": proj2,
                }
            )
        finally:
            await db.disconnect()

    async def _teardown():
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            for org_key in ("org1", "org2"):
                org_id = state[org_key].id
                await db.documentcompletionsession.delete_many(
                    where={"organizationId": org_id}
                )
                await db.documenttemplate.delete_many(
                    where={"organizationId": org_id}
                )
            for proj_key in ("proj1", "proj2"):
                await db.projectfile.delete_many(
                    where={"projectId": state[proj_key].id}
                )
            for org_key in ("org1", "org2"):
                await db.organization.delete(where={"id": state[org_key].id})
            for u_key in ("owner", "viewer", "padmin"):
                await db.user.delete(where={"id": state[u_key].id})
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


def test_completion_session_lifecycle_pinning_validation_and_rbac(session_env):
    client: TestClient = session_env["client"]
    proj1_id = session_env["proj1"].id
    proj2_id = session_env["proj2"].id

    docx_v1_bytes = _make_docx_bytes(
        "Client: {{client_name}}, Type: {{entity_type}}, Date: {{start_date}}, "
        "Email: {{contact_email}}, Phone: {{contact_phone}}, Seats: {{seat_count}}, "
        "Expedited: {{expedited}}, Notes: {{notes}}"
    )
    docx_v2_bytes = _make_docx_bytes(
        "Client: {{client_name}}, Type: {{entity_type}}, Date: {{start_date}}, "
        "Email: {{contact_email}}, Phone: {{contact_phone}}, Seats: {{seat_count}}, "
        "Expedited: {{expedited}}, Notes: {{notes}}, Extra: {{extra_v2}}"
    )

    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "DOCX"},
            files={"file": ("contract.docx", docx_v1_bytes, DOCX_CT)},
        ).json()

    tpl = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "Service Agreement",
            "format": "DOCX",
            "sourceFileVersionId": up["fileVersionId"],
        },
    ).json()
    tpl_id = tpl["id"]
    v1_id = tpl["versions"][0]["id"]

    # Draft template cannot start a completion session
    draft_err = client.post(
        f"/projects/{proj1_id}/completion-sessions",
        json={"templateId": tpl_id},
    )
    assert draft_err.status_code == 409

    # Configure all 7 field types + 1 optional field
    fields_payload = [
        ("client_name", "Client Name", "TEXT", True, "Client name?", None, "client_name"),
        ("entity_type", "Entity Type", "SELECT", True, "Entity?", {"options": ["LLC", "Corp"]}, "entity_type"),
        ("start_date", "Start Date", "DATE", True, "Start date?", None, "start_date"),
        ("contact_email", "Contact Email", "EMAIL", True, "Email?", None, "contact_email"),
        ("contact_phone", "Contact Phone", "PHONE", True, "Phone?", None, "contact_phone"),
        ("seat_count", "Seat Count", "NUMBER", True, "Seats?", {"minValue": 1}, "seat_count"),
        ("expedited", "Expedited", "BOOLEAN", True, "Expedited?", None, "expedited"),
        ("notes", "Notes", "TEXT", False, "Optional notes?", None, "notes"),
    ]
    for idx, (key, label, ftype, req, prompt, rules, ph) in enumerate(fields_payload):
        body = {
            "key": key,
            "label": label,
            "fieldType": ftype,
            "required": req,
            "orderIndex": idx,
            "questionPrompt": prompt,
            "documentMapping": {"placeholder": ph},
        }
        if rules:
            body["validationRules"] = rules
        res = client.post(
            f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/fields",
            json=body,
        )
        assert res.status_code == 201

    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_v1_bytes),
    ):
        pub = client.post(
            f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/publish"
        )
        assert pub.status_code == 200

    # VIEWER (authorized project member) starts a completion session
    session_env["current_user"] = session_env["viewer"]
    start_res = client.post(
        f"/projects/{proj1_id}/completion-sessions",
        json={"templateId": tpl_id},
    )
    assert start_res.status_code == 201
    sess = start_res.json()
    sess_id = sess["id"]
    assert sess["templateVersionId"] == v1_id
    assert sess["templateVersionNumber"] == 1
    assert sess["status"] == "IN_PROGRESS"
    assert sess["isComplete"] is False
    assert "notes" not in sess["missingRequiredFields"]
    assert len(sess["missingRequiredFields"]) == 7

    # Platform ADMIN without org membership cannot access session
    session_env["current_user"] = session_env["padmin"]
    assert (
        client.get(f"/projects/{proj1_id}/completion-sessions/{sess_id}").status_code
        == 403
    )

    # Cross-project / cross-org access is denied
    session_env["current_user"] = session_env["owner"]
    assert (
        client.get(f"/projects/{proj2_id}/completion-sessions/{sess_id}").status_code
        == 403
    )
    # Different user in same project cannot access VIEWER's session
    assert (
        client.get(f"/projects/{proj1_id}/completion-sessions/{sess_id}").status_code
        == 403
    )

    # VIEWER submits a batch with both valid and invalid answers
    session_env["current_user"] = session_env["viewer"]
    batch1 = client.patch(
        f"/projects/{proj1_id}/completion-sessions/{sess_id}/answers",
        json={
            "answers": [
                {"fieldKey": "client_name", "value": "Acme Corp"},
                {"fieldKey": "entity_type", "value": "InvalidType"},
                {"fieldKey": "start_date", "value": "12/16/2026"},
                {"fieldKey": "contact_email", "value": "bad-email"},
                {"fieldKey": "seat_count", "value": 0},
                {"fieldKey": "expedited", "value": False},
            ]
        },
    )
    assert batch1.status_code == 200
    b1_data = batch1.json()
    assert b1_data["status"] == "IN_PROGRESS"
    assert b1_data["isComplete"] is False
    err_keys = {e["fieldKey"] for e in b1_data["validationErrors"]}
    assert err_keys == {"entity_type", "start_date", "contact_email", "seat_count"}
    assert b1_data["missingRequiredFields"] == ["contact_phone"]

    # Persistence across requests: validation endpoint reflects stored state
    val_res = client.get(
        f"/projects/{proj1_id}/completion-sessions/{sess_id}/validation"
    )
    assert val_res.status_code == 200
    assert val_res.json()["isComplete"] is False
    assert val_res.json()["missingRequiredFields"] == ["contact_phone"]

    # Fix invalid fields and supply remaining required field
    batch2 = client.patch(
        f"/projects/{proj1_id}/completion-sessions/{sess_id}/answers",
        json={
            "answers": [
                {"fieldKey": "entity_type", "value": "LLC"},
                {"fieldKey": "start_date", "value": "2026-12-16"},
                {"fieldKey": "contact_email", "value": "legal@acme.com"},
                {"fieldKey": "contact_phone", "value": "+1-555-867-5309"},
                {"fieldKey": "seat_count", "value": 10},
            ]
        },
    )
    assert batch2.status_code == 200
    b2_data = batch2.json()
    assert b2_data["isComplete"] is True
    assert b2_data["status"] == "READY"
    assert b2_data["missingRequiredFields"] == []
    assert b2_data["validationErrors"] == []

    # Template-version pinning: OWNER publishes v2 with an extra field,
    # existing session must remain pinned to v1!
    session_env["current_user"] = session_env["owner"]
    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up2 = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "DOCX"},
            files={"file": ("contract_v2.docx", docx_v2_bytes, DOCX_CT)},
        ).json()

    v2 = client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions",
        json={"sourceFileVersionId": up2["fileVersionId"]},
    ).json()
    client.post(
        f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v2['id']}/fields",
        json={
            "key": "extra_v2",
            "label": "Extra V2",
            "fieldType": "TEXT",
            "required": True,
            "orderIndex": 99,
            "questionPrompt": "Extra?",
            "documentMapping": {"placeholder": "extra_v2"},
        },
    )
    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_v2_bytes),
    ):
        assert (
            client.post(
                f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v2['id']}/publish"
            ).status_code
            == 200
        )

    session_env["current_user"] = session_env["viewer"]
    pinned_get = client.get(f"/projects/{proj1_id}/completion-sessions/{sess_id}")
    assert pinned_get.status_code == 200
    assert pinned_get.json()["templateVersionId"] == v1_id
    assert pinned_get.json()["templateVersionNumber"] == 1
    assert len(pinned_get.json()["fields"]) == 8

    # Archived template rejects new sessions
    session_env["current_user"] = session_env["owner"]
    assert (
        client.post(f"/projects/{proj1_id}/templates/{tpl_id}/archive").status_code
        == 200
    )
    session_env["current_user"] = session_env["viewer"]
    assert (
        client.post(
            f"/projects/{proj1_id}/completion-sessions",
            json={"templateId": tpl_id},
        ).status_code
        == 409
    )


def test_regex_safety_malformed_and_pathological_patterns():
    import time

    # Malformed regex returns INVALID cleanly (never raises re.error)
    f_bad = _field(field_type="TEXT", rules={"pattern": r"[unclosed("})
    res_bad = validate_field_value(f_bad, "hello")
    assert res_bad.status == "INVALID"
    assert "not a valid regular expression" in (res_bad.error or "").lower()

    # Pathological nested quantifier ReDoS pattern is rejected immediately
    f_redos = _field(field_type="TEXT", rules={"pattern": r"^(a+)+$"})
    start = time.monotonic()
    res_redos = validate_field_value(f_redos, "a" * 40 + "!")
    elapsed = time.monotonic() - start
    assert res_redos.status == "INVALID"
    assert "unsafe" in (res_redos.error or "").lower()
    assert elapsed < 0.2

    # Oversized pattern (> 512 chars) and oversized input (> 2000 chars) rejected safely
    f_long_pat = _field(field_type="TEXT", rules={"pattern": "a" * 600})
    assert validate_field_value(f_long_pat, "a").status == "INVALID"

    f_long_in = _field(field_type="TEXT", rules={"pattern": r"[a-z]+"})
    assert validate_field_value(f_long_in, "a" * 2005).status == "INVALID"


def test_defaults_duplicate_unknown_keys_lifecycle_409_and_concurrency(session_env):
    from app.db.client import prisma as app_prisma
    from app.schemas.completion_session import CompletionAnswerItem
    from app.services.completion_session_service import completion_session_service

    client: TestClient = session_env["client"]
    proj1_id = session_env["proj1"].id
    test_database_url = dotenv_values(".env").get("TEST_DATABASE_URL")

    docx_bytes = _make_docx_bytes("{{field_a}} {{field_b}} {{field_default}}")

    with patch(
        "app.services.template_service.storage_service.upload_file_content",
        new=AsyncMock(return_value=None),
    ):
        up = client.post(
            f"/projects/{proj1_id}/templates/upload-source",
            data={"format": "DOCX"},
            files={"file": ("concurrent.docx", docx_bytes, DOCX_CT)},
        ).json()

    tpl = client.post(
        f"/projects/{proj1_id}/templates",
        json={
            "name": "Concurrent Test Template",
            "format": "DOCX",
            "sourceFileVersionId": up["fileVersionId"],
        },
    ).json()
    tpl_id = tpl["id"]
    v1_id = tpl["versions"][0]["id"]

    for idx, (key, default_val) in enumerate(
        [("field_a", None), ("field_b", None), ("field_default", "DefaultCo")]
    ):
        payload = {
            "key": key,
            "label": key,
            "fieldType": "TEXT",
            "required": True,
            "orderIndex": idx,
            "questionPrompt": f"Enter {key}",
            "documentMapping": {"placeholder": key},
        }
        if default_val is not None:
            payload["defaultValue"] = default_val
        assert (
            client.post(
                f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/fields",
                json=payload,
            ).status_code
            == 201
        )

    with patch(
        "app.services.template_service.storage_service.get_file_content",
        new=AsyncMock(return_value=docx_bytes),
    ):
        assert (
            client.post(
                f"/projects/{proj1_id}/templates/{tpl_id}/versions/{v1_id}/publish"
            ).status_code
            == 200
        )

    # Start session as VIEWER -> field_default is persisted with source DEFAULT
    session_env["current_user"] = session_env["viewer"]
    sess = client.post(
        f"/projects/{proj1_id}/completion-sessions",
        json={"templateId": tpl_id},
    ).json()
    sess_id = sess["id"]
    default_field = next(f for f in sess["fields"] if f["fieldKey"] == "field_default")
    assert default_field["status"] == "VALID"
    assert default_field["value"] == "DefaultCo"
    assert default_field["source"] == "DEFAULT"

    # Duplicate fieldKey -> 422
    dup_res = client.patch(
        f"/projects/{proj1_id}/completion-sessions/{sess_id}/answers",
        json={
            "answers": [
                {"fieldKey": "field_a", "value": "One"},
                {"fieldKey": "field_a", "value": "Two"},
            ]
        },
    )
    assert dup_res.status_code == 422

    # Unknown fieldKey -> 422
    unk_res = client.patch(
        f"/projects/{proj1_id}/completion-sessions/{sess_id}/answers",
        json={"answers": [{"fieldKey": "does_not_exist", "value": "X"}]},
    )
    assert unk_res.status_code == 422

    # Concurrent submissions for disjoint required fields (field_a and field_b)
    from concurrent.futures import ThreadPoolExecutor

    def _submit(key: str, val: str):
        return client.patch(
            f"/projects/{proj1_id}/completion-sessions/{sess_id}/answers",
            json={"answers": [{"fieldKey": key, "value": val}]},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(_submit, "field_a", "Alpha")
        fut_b = pool.submit(_submit, "field_b", "Beta")
        res_a = fut_a.result()
        res_b = fut_b.result()

    assert res_a.status_code == 200
    assert res_b.status_code == 200

    # Final persisted state must have both Alpha & Beta and status == READY
    final_get = client.get(f"/projects/{proj1_id}/completion-sessions/{sess_id}").json()
    assert final_get["status"] == "READY"
    assert final_get["isComplete"] is True
    by_key = {f["fieldKey"]: f for f in final_get["fields"]}
    assert by_key["field_a"]["value"] == "Alpha"
    assert by_key["field_b"]["value"] == "Beta"

    # COMPLETED and CANCELLED sessions reject answer submissions with 409
    async def _set_status(target_status: str):
        db = Prisma(datasource={"url": test_database_url})
        await db.connect()
        try:
            await db.documentcompletionsession.update(
                where={"id": sess_id},
                data={"status": target_status},
            )
        finally:
            await db.disconnect()

    for terminal_status in ("COMPLETED", "CANCELLED"):
        asyncio.run(_set_status(terminal_status))
        res_409 = client.patch(
            f"/projects/{proj1_id}/completion-sessions/{sess_id}/answers",
            json={"answers": [{"fieldKey": "field_a", "value": "Mutated"}]},
        )
        assert res_409.status_code == 409
