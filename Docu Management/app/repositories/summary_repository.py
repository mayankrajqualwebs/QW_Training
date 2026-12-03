"""
Summary Repository
==================
Securely fetches all ordered chunks for a document, enforcing strict
organization_id and project_id tenant isolation.
"""

import hashlib
import os
from uuid import NAMESPACE_DNS, UUID, uuid4, uuid5

import psycopg
from psycopg.rows import dict_row

from app.schemas.summarization import SummaryCacheRecord, SummaryChunk


def _coerce_uuid(value: str | None) -> UUID | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return UUID(s)
    except ValueError:
        return uuid5(NAMESPACE_DNS, s)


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

    doc_uuid = _coerce_uuid(document_id)
    org_uuid = _coerce_uuid(organization_id)
    proj_uuid = _coerce_uuid(project_id)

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


def compute_chunks_content_hash(chunks: list[SummaryChunk]) -> str:
    """Compute a deterministic SHA-256 hash of all chunk indices and text."""
    hasher = hashlib.sha256()
    for chunk in chunks:
        hasher.update(f"{chunk.chunk_index}:{chunk.text}\n".encode("utf-8"))
    return hasher.hexdigest()


def ensure_summary_cache_schema(connection: psycopg.Connection) -> None:
    """Ensure the document_summaries table and uniqueness constraint exist."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS document_summaries (
                id UUID PRIMARY KEY,
                organization_id UUID NOT NULL,
                project_id UUID NOT NULL,
                document_id UUID NOT NULL,
                summary_type TEXT NOT NULL,
                summary_text TEXT NOT NULL,
                model_name TEXT NOT NULL,
                document_version TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                updated_at TIMESTAMPTZ DEFAULT NOW(),
                CONSTRAINT uq_document_summaries_key UNIQUE (
                    organization_id,
                    project_id,
                    document_id,
                    document_version,
                    summary_type,
                    model_name,
                    prompt_version
                )
            );
            """
        )


def get_cached_summary(
    organization_id: str,
    project_id: str,
    document_id: str,
    document_version: str,
    summary_type: str,
    model_name: str,
    prompt_version: str,
    content_hash: str,
    database_url: str | None = None,
) -> SummaryCacheRecord | None:
    """
    Return a valid cached summary if one exists with matching version, model,
    prompt_version, and content_hash.
    """
    db_url = database_url or os.getenv("DOCU_DATABASE_URL")
    if not db_url:
        raise RuntimeError("DOCU_DATABASE_URL is not configured.")

    with psycopg.connect(db_url, row_factory=dict_row) as connection:
        ensure_summary_cache_schema(connection)
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT *
                FROM document_summaries
                WHERE organization_id = %s::uuid
                  AND project_id = %s::uuid
                  AND document_id = %s::uuid
                  AND document_version = %s
                  AND summary_type = %s
                  AND model_name = %s
                  AND prompt_version = %s
                  AND content_hash = %s
                  AND status = 'completed'
                LIMIT 1
                """,
                (
                    _coerce_uuid(organization_id),
                    _coerce_uuid(project_id),
                    _coerce_uuid(document_id),
                    document_version,
                    summary_type,
                    model_name,
                    prompt_version,
                    content_hash,
                ),
            )
            row = cursor.fetchone()

    if not row:
        return None

    return SummaryCacheRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        project_id=str(row["project_id"]),
        document_id=str(row["document_id"]),
        summary_type=row["summary_type"],
        summary_text=row["summary_text"],
        model_name=row["model_name"],
        document_version=row["document_version"],
        content_hash=row["content_hash"],
        prompt_version=row["prompt_version"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def save_summary_cache(
    organization_id: str,
    project_id: str,
    document_id: str,
    document_version: str,
    summary_type: str,
    summary_text: str,
    model_name: str,
    prompt_version: str,
    content_hash: str,
    status: str = "completed",
    database_url: str | None = None,
) -> SummaryCacheRecord:
    """Upsert a generated summary into the document_summaries cache table."""
    db_url = database_url or os.getenv("DOCU_DATABASE_URL")
    if not db_url:
        raise RuntimeError("DOCU_DATABASE_URL is not configured.")

    record_id = uuid4()
    with psycopg.connect(db_url, row_factory=dict_row) as connection:
        ensure_summary_cache_schema(connection)
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO document_summaries (
                    id,
                    organization_id,
                    project_id,
                    document_id,
                    summary_type,
                    summary_text,
                    model_name,
                    document_version,
                    content_hash,
                    prompt_version,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
                ON CONFLICT (
                    organization_id,
                    project_id,
                    document_id,
                    document_version,
                    summary_type,
                    model_name,
                    prompt_version
                )
                DO UPDATE SET
                    summary_text = EXCLUDED.summary_text,
                    content_hash = EXCLUDED.content_hash,
                    status = EXCLUDED.status,
                    updated_at = NOW()
                RETURNING *
                """,
                (
                    record_id,
                    _coerce_uuid(organization_id),
                    _coerce_uuid(project_id),
                    _coerce_uuid(document_id),
                    summary_type,
                    summary_text,
                    model_name,
                    document_version,
                    content_hash,
                    prompt_version,
                    status,
                ),
            )
            row = cursor.fetchone()

    return SummaryCacheRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        project_id=str(row["project_id"]),
        document_id=str(row["document_id"]),
        summary_type=row["summary_type"],
        summary_text=row["summary_text"],
        model_name=row["model_name"],
        document_version=row["document_version"],
        content_hash=row["content_hash"],
        prompt_version=row["prompt_version"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
