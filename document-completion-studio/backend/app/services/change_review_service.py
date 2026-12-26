"""
Change Review Service
=====================
Manages structured ChangeProposal lifecycle: creation, individual accept/reject,
transactional bulk acceptance, stale-version conflict detection, and audit trail.
"""

from datetime import datetime, timezone
from fastapi import HTTPException, status
from prisma import Json
from prisma.errors import UniqueViolationError
from app.db.client import prisma


def _serialize_proposal(p) -> dict:
    return {
        "id": p.id,
        "session_id": p.sessionId,
        "field_id": p.fieldId,
        "before_value": p.beforeValue,
        "proposed_value": p.proposedValue,
        "expected_value_version": p.expectedValueVersion,
        "status": getattr(p.status, "value", p.status),
        "created_by_id": p.createdById,
        "decided_by_id": p.decidedById,
        "decided_at": p.decidedAt.isoformat() if p.decidedAt else None,
        "created_at": p.createdAt.isoformat() if p.createdAt else None,
    }


class ChangeReviewService:
    async def list_proposals(self, session_id: str) -> dict:
        proposals = await prisma.changeproposal.find_many(
            where={"sessionId": session_id},
            order={"createdAt": "asc"},
        )
        # Unresolved fields are MISSING completion values without an accepted proposal
        missing_values = await prisma.documentcompletionvalue.find_many(
            where={"sessionId": session_id, "status": "MISSING"},
            include={"templateField": True},
        )
        return {
            "proposals": [_serialize_proposal(p) for p in proposals],
            "unresolved": [
                {
                    "field_id": mv.templateFieldId,
                    "key": mv.templateField.key if mv.templateField else None,
                    "label": mv.templateField.label if mv.templateField else None,
                    "status": "MISSING",
                }
                for mv in missing_values
            ],
        }

    async def create_proposal(
        self,
        session_id: str,
        field_id: str,
        before_value,
        proposed_value,
        expected_value_version: int,
        user_id: str,
    ) -> dict:
        proposal = await prisma.changeproposal.create(
            data={
                "sessionId": session_id,
                "fieldId": field_id,
                "beforeValue": Json(before_value) if before_value is not None else Json(None),
                "proposedValue": Json(proposed_value) if proposed_value is not None else Json(None),
                "expectedValueVersion": expected_value_version,
                "status": "PENDING",
                "createdById": user_id,
            }
        )
        return _serialize_proposal(proposal)

    async def accept_proposal(self, session_id: str, proposal_id: str, user_id: str) -> dict:
        now = datetime.now(timezone.utc)
        async with prisma.tx() as tx:
            proposal = await tx.changeproposal.find_unique(where={"id": proposal_id})
            if not proposal or proposal.sessionId != session_id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
            if getattr(proposal.status, "value", proposal.status) != "PENDING":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Proposal has already been decided",
                )

            current_val = await tx.documentcompletionvalue.find_unique(
                where={
                    "sessionId_templateFieldId": {
                        "sessionId": session_id,
                        "templateFieldId": proposal.fieldId,
                    }
                }
            )
            current_ver = current_val.version if current_val else 1
            if current_ver != proposal.expectedValueVersion:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Stale proposal: document field value has changed",
                )

            if current_val:
                await tx.documentcompletionvalue.update(
                    where={"id": current_val.id},
                    data={
                        "value": Json(proposal.proposedValue),
                        "status": "VALID",
                        "source": "USER",
                        "version": current_ver + 1,
                    },
                )
            else:
                try:
                    await tx.documentcompletionvalue.create(
                        data={
                            "sessionId": session_id,
                            "templateFieldId": proposal.fieldId,
                            "value": Json(proposal.proposedValue),
                            "status": "VALID",
                            "source": "USER",
                            "version": 2,
                        }
                    )
                except UniqueViolationError:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Stale proposal: document field value was concurrently updated",
                    )

            updated = await tx.changeproposal.update(
                where={"id": proposal.id},
                data={
                    "status": "ACCEPTED",
                    "decidedById": user_id,
                    "decidedAt": now,
                },
            )
            return _serialize_proposal(updated)

    async def reject_proposal(self, session_id: str, proposal_id: str, user_id: str) -> dict:
        now = datetime.now(timezone.utc)
        proposal = await prisma.changeproposal.find_unique(where={"id": proposal_id})
        if not proposal or proposal.sessionId != session_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        if getattr(proposal.status, "value", proposal.status) != "PENDING":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Proposal has already been decided",
            )
        updated = await prisma.changeproposal.update(
            where={"id": proposal.id},
            data={
                "status": "REJECTED",
                "decidedById": user_id,
                "decidedAt": now,
            },
        )
        return _serialize_proposal(updated)

    async def bulk_accept_proposals(self, session_id: str, user_id: str) -> dict:
        now = datetime.now(timezone.utc)
        accepted_ids = []
        skipped_ids = []
        async with prisma.tx() as tx:
            pending = await tx.changeproposal.find_many(
                where={"sessionId": session_id, "status": "PENDING"},
                order={"createdAt": "asc"},
            )
            for p in pending:
                if p.proposedValue is None:
                    skipped_ids.append(p.id)
                    continue
                current_val = await tx.documentcompletionvalue.find_unique(
                    where={
                        "sessionId_templateFieldId": {
                            "sessionId": session_id,
                            "templateFieldId": p.fieldId,
                        }
                    }
                )
                current_ver = current_val.version if current_val else 1
                if current_ver != p.expectedValueVersion:
                    skipped_ids.append(p.id)
                    continue
                if current_val:
                    await tx.documentcompletionvalue.update(
                        where={"id": current_val.id},
                        data={
                            "value": Json(p.proposedValue),
                            "status": "VALID",
                            "source": "USER",
                            "version": current_ver + 1,
                        },
                    )
                else:
                    await tx.documentcompletionvalue.create(
                        data={
                            "sessionId": session_id,
                            "templateFieldId": p.fieldId,
                            "value": Json(p.proposedValue),
                            "status": "VALID",
                            "source": "USER",
                            "version": 2,
                        }
                    )
                await tx.changeproposal.update(
                    where={"id": p.id},
                    data={"status": "ACCEPTED", "decidedById": user_id, "decidedAt": now},
                )
                accepted_ids.append(p.id)
        return {"accepted_ids": accepted_ids, "skipped_ids": skipped_ids}


change_review_service = ChangeReviewService()
