"""
Summary Repository
==================
Securely fetches all ordered chunks for a document, enforcing strict
organization_id and project_id tenant isolation.
"""

import os
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.schemas.summarization import SummaryChunk


def fetch_document_chunks_for_summary(
    document_id: str,
    organization_id: str,
    project_id: str,
    database_url: str | None = None,
) -> tuple[dict, list[SummaryChunk]]:
    """
    Verify document ownership and fetch all chunks ordered by chunk_index ASC.

    Args:
        document_id: Target document UUID string.
        organization_id: Authenticated user's organization UUID string.
        project_id: Authenticated user's project UUID string.
        database_url: Optional PostgreSQL connection URL.

    Returns:
        Tuple of (document_info_dict, list[SummaryChunk]).

    Raises:
        ValueError: If identifiers are missing, document is not found/unauthorized,
                    or document has zero chunks.
    """
    if not document_id or not organization_id or not project_id:
        raise ValueError(
            "document_id, organization_id, and project_id are all required."
        )

    doc_uuid = UUID(str(document_id))
    org_uuid = UUID(str(organization_id))
    proj_uuid = UUID(str(project_id))

    db_url = database_url or os.getenv("DOCU_DATABASE_URL")
    if not db_url:
        raise RuntimeError("DOCU_DATABASE_URL is not configured.")

    with psycopg.connect(db_url, row_factory=dict_row) as connection:
        with connection.cursor() as cursor:
            # 1. Verify document belongs to the authenticated organization and project
            cursor.execute(
                """
                SELECT document_id, document_name, document_type, metadata
                FROM documents
                WHERE document_id = %s::uuid
                  AND organization_id = %s::uuid
                  AND project_id = %s::uuid
                """,
                (doc_uuid, org_uuid, proj_uuid),
            )
            doc_row = cursor.fetchone()
            if not doc_row:
                raise ValueError(
                    f"Document {document_id} not found or access denied for "
                    f"organization {organization_id} and project {project_id}."
                )

            # 2. Fetch all chunks in strict document order
            cursor.execute(
                """
                SELECT
                    chunk_index,
                    text,
                    section_path,
                    page_numbers,
                    content_types,
                    metadata
                FROM document_chunks
                WHERE document_id = %s::uuid
                  AND organization_id = %s::uuid
                  AND project_id = %s::uuid
                ORDER BY chunk_index ASC
                """,
                (doc_uuid, org_uuid, proj_uuid),
            )
            rows = cursor.fetchall()

    if not rows:
        raise ValueError(
            f"Document {document_id} has no processed chunks available to summarize."
        )

    chunks = [
        SummaryChunk(
            chunk_index=int(row["chunk_index"]),
            text=row["text"],
            section_path=list(row.get("section_path") or []),
            page_numbers=list(row.get("page_numbers") or []),
            content_types=list(row.get("content_types") or []),
            metadata=dict(row.get("metadata") or {}),
        )
        for row in rows
    ]

    doc_info = {
        "document_id": str(doc_row["document_id"]),
        "document_name": doc_row["document_name"],
        "document_type": doc_row["document_type"],
        "metadata": dict(doc_row.get("metadata") or {}),
    }

    return doc_info, chunks
