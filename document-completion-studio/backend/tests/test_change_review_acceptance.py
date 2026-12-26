import asyncio
import uuid
import pytest
from fastapi import HTTPException
from app.db.client import prisma as db
from app.services.change_review_service import change_review_service


async def _create_isolated_session(db):
    uid = uuid.uuid4().hex[:8]
    user = await db.user.create(
        data={
            "email": f"cr_test_{uid}@example.com",
            "passwordHash": "hash",
            "platformRole": "USER",
        }
    )
    org = await db.organization.create(
        data={"name": f"CR Org {uid}", "slug": f"cr-org-{uid}", "createdById": user.id}
    )
    proj = await db.project.create(
        data={"name": f"CR Proj {uid}", "slug": f"cr-proj-{uid}", "organizationId": org.id}
    )
    tpl = await db.documenttemplate.create(
        data={
            "name": f"CR Tpl {uid}",
            "format": "DOCX",
            "status": "DRAFT",
            "organizationId": org.id,
            "projectId": proj.id,
            "createdById": user.id,
        }
    )
    pf = await db.projectfile.create(
        data={
            "name": f"cr_{uid}.docx",
            "originalName": f"cr_{uid}.docx",
            "objectKey": f"cr/{uid}/cr.docx",
            "contentType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "size": 100,
            "projectId": proj.id,
            "uploadedById": user.id,
        }
    )
    fv = await db.fileversion.create(
        data={
            "fileId": pf.id,
            "versionNumber": 1,
            "objectKey": f"cr/{uid}/v1/cr.docx",
            "contentType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "size": 100,
            "uploadedById": user.id,
        }
    )
    ver = await db.documenttemplateversion.create(
        data={
            "templateId": tpl.id,
            "versionNumber": 1,
            "status": "DRAFT",
            "sourceFileVersionId": fv.id,
            "createdById": user.id,
        }
    )
    f1 = await db.templatefield.create(
        data={
            "templateVersionId": ver.id,
            "key": f"f1_{uid}",
            "label": "Field 1",
            "fieldType": "TEXT",
            "required": True,
            "orderIndex": 0,
            "questionPrompt": "Field 1?",
            "documentMapping": "{}",
        }
    )
    f2 = await db.templatefield.create(
        data={
            "templateVersionId": ver.id,
            "key": f"f2_{uid}",
            "label": "Field 2",
            "fieldType": "TEXT",
            "required": True,
            "orderIndex": 1,
            "questionPrompt": "Field 2?",
            "documentMapping": "{}",
        }
    )
    f3 = await db.templatefield.create(
        data={
            "templateVersionId": ver.id,
            "key": f"f3_{uid}",
            "label": "Field 3",
            "fieldType": "TEXT",
            "required": True,
            "orderIndex": 2,
            "questionPrompt": "Field 3?",
            "documentMapping": "{}",
        }
    )
    sess = await db.documentcompletionsession.create(
        data={
            "organizationId": org.id,
            "projectId": proj.id,
            "templateId": tpl.id,
            "templateVersionId": ver.id,
            "userId": user.id,
        }
    )
    return user, sess, f1, f2, f3


@pytest.mark.asyncio
async def test_missing_value_concurrency():
    await db.connect()
    try:
        user, sess, f1, _, _ = await _create_isolated_session(db)
        p_a = await change_review_service.create_proposal(sess.id, f1.id, None, "Value A", 1, user.id)
        p_b = await change_review_service.create_proposal(sess.id, f1.id, None, "Value B", 1, user.id)

        res_a = await change_review_service.accept_proposal(sess.id, p_a["id"], user.id)
        assert res_a["status"] == "ACCEPTED"

        with pytest.raises(HTTPException) as exc:
            await change_review_service.accept_proposal(sess.id, p_b["id"], user.id)
        assert exc.value.status_code == 409

        vals = await db.documentcompletionvalue.find_many(
            where={"sessionId": sess.id, "templateFieldId": f1.id}
        )
        assert len(vals) == 1
        assert vals[0].value == "Value A"

        p_b_after = await db.changeproposal.find_unique(where={"id": p_b["id"]})
        assert getattr(p_b_after.status, "value", p_b_after.status) == "PENDING"
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_bulk_accept_positive_and_exclusions():
    await db.connect()
    try:
        user, sess, f1, f2, f3 = await _create_isolated_session(db)
        p_elig = await change_review_service.create_proposal(sess.id, f1.id, None, "Accepted Val", 1, user.id)
        p_rej = await change_review_service.create_proposal(sess.id, f2.id, "Old", "Rejected Val", 1, user.id)
        await change_review_service.reject_proposal(sess.id, p_rej["id"], user.id)
        p_unres = await change_review_service.create_proposal(sess.id, f3.id, None, None, 1, user.id)

        bulk = await change_review_service.bulk_accept_proposals(sess.id, user.id)
        assert bulk["accepted_ids"] == [p_elig["id"]]
        assert bulk["skipped_ids"] == [p_unres["id"]]

        v1 = await db.documentcompletionvalue.find_unique(
            where={"sessionId_templateFieldId": {"sessionId": sess.id, "templateFieldId": f1.id}}
        )
        assert v1 is not None and v1.value == "Accepted Val"

        p_rej_after = await db.changeproposal.find_unique(where={"id": p_rej["id"]})
        assert getattr(p_rej_after.status, "value", p_rej_after.status) == "REJECTED"
        p_unres_after = await db.changeproposal.find_unique(where={"id": p_unres["id"]})
        assert getattr(p_unres_after.status, "value", p_unres_after.status) == "PENDING"
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_simultaneous_missing_value_acceptance():
    await db.connect()
    try:
        user, sess, f1, _, _ = await _create_isolated_session(db)
        p_a = await change_review_service.create_proposal(sess.id, f1.id, None, "Concurrent A", 1, user.id)
        p_b = await change_review_service.create_proposal(sess.id, f1.id, None, "Concurrent B", 1, user.id)

        r_a, r_b = await asyncio.gather(
            change_review_service.accept_proposal(sess.id, p_a["id"], user.id),
            change_review_service.accept_proposal(sess.id, p_b["id"], user.id),
            return_exceptions=True,
        )
        successes = [r for r in (r_a, r_b) if isinstance(r, dict) and r.get("status") == "ACCEPTED"]
        conflicts = [r for r in (r_a, r_b) if isinstance(r, HTTPException) and r.status_code == 409]
        assert len(successes) == 1
        assert len(conflicts) == 1

        vals = await db.documentcompletionvalue.find_many(
            where={"sessionId": sess.id, "templateFieldId": f1.id}
        )
        assert len(vals) == 1
        assert vals[0].value in ("Concurrent A", "Concurrent B")
    finally:
        await db.disconnect()
