import os
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from app.services.documents.schemas import EmbeddedDocument


def ensure_document_storage_schema(connection: psycopg.Connection) -> None:
    """
    Ensure the documents and document_chunks tables have tenant isolation columns
    (organization_id, project_id), full-text search vector (search_vector),
    contextual_text column, and corresponding indexes.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            """
            ALTER TABLE documents 
                ADD COLUMN IF NOT EXISTS organization_id UUID,
                ADD COLUMN IF NOT EXISTS project_id UUID;

            ALTER TABLE document_chunks 
                ADD COLUMN IF NOT EXISTS organization_id UUID,
                ADD COLUMN IF NOT EXISTS project_id UUID,
                ADD COLUMN IF NOT EXISTS contextual_text text,
                ADD COLUMN IF NOT EXISTS search_vector tsvector;

            CREATE INDEX IF NOT EXISTS idx_documents_tenant 
                ON documents (organization_id, project_id);

            CREATE INDEX IF NOT EXISTS idx_chunks_tenant 
                ON document_chunks (organization_id, project_id);

            CREATE INDEX IF NOT EXISTS idx_chunks_search_vector 
                ON document_chunks USING GIN(search_vector);

            -- Backfill search_vector for any existing records where it is null
            UPDATE document_chunks 
            SET search_vector = to_tsvector('english', COALESCE(contextual_text, text)) 
            WHERE search_vector IS NULL;
            """
        )


def store_embedded_document(
    embedded_document: EmbeddedDocument,
    organization_id: str | None = None,
    project_id: str | None = None,
    database_url: str | None = None,
) -> int:
    """
    Persist an EmbeddedDocument and all its chunks with tenant scoping,
    contextual text, and full-text search vector generation.

    Args:
        embedded_document: Document containing embedded chunks.
        organization_id: Optional organization UUID string. Defaults to embedded_document.organization_id.
        project_id: Optional project UUID string. Defaults to embedded_document.project_id.
        database_url: Optional database connection string.

    Returns:
        Number of chunks stored.
    """

    database_url = (
        database_url
        or os.getenv("DOCU_DATABASE_URL")
    )

    if not database_url:
        raise RuntimeError(
            "DOCU_DATABASE_URL is not configured."
        )

    if not embedded_document.chunks:
        raise ValueError(
            "Cannot store a document without chunks."
        )

    document_id = UUID(
        str(embedded_document.document_id)
    )

    org_id_raw = organization_id or getattr(embedded_document, "organization_id", None)
    proj_id_raw = project_id or getattr(embedded_document, "project_id", None)

    org_uuid = UUID(str(org_id_raw)) if org_id_raw else None
    proj_uuid = UUID(str(proj_id_raw)) if proj_id_raw else None

    with psycopg.connect(database_url) as connection:
        ensure_document_storage_schema(connection)

        with connection.cursor() as cursor:

            # Insert or update document information.
            cursor.execute(
                """
                INSERT INTO documents (
                    document_id,
                    document_name,
                    document_type,
                    organization_id,
                    project_id,
                    metadata
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (document_id)
                DO UPDATE SET
                    document_name = EXCLUDED.document_name,
                    document_type = EXCLUDED.document_type,
                    organization_id = EXCLUDED.organization_id,
                    project_id = EXCLUDED.project_id,
                    metadata = EXCLUDED.metadata
                """,
                (
                    document_id,
                    embedded_document.document_name,
                    embedded_document.document_type,
                    org_uuid,
                    proj_uuid,
                    Jsonb(embedded_document.metadata),
                ),
            )

            # Replace existing chunks for this document.
            # This makes repeated processing idempotent.
            cursor.execute(
                """
                DELETE FROM document_chunks
                WHERE document_id = %s
                """,
                (document_id,),
            )

            # Insert all embedded chunks with contextual_text and tsvector.
            for chunk in embedded_document.chunks:

                if len(chunk.embedding) != 384:
                    raise ValueError(
                        f"Chunk {chunk.chunk_id} has "
                        f"{len(chunk.embedding)} dimensions; "
                        "expected 384."
                    )

                chunk_org_raw = getattr(chunk, "organization_id", None) or org_id_raw
                chunk_proj_raw = getattr(chunk, "project_id", None) or proj_id_raw

                chunk_org_uuid = UUID(str(chunk_org_raw)) if chunk_org_raw else org_uuid
                chunk_proj_uuid = UUID(str(chunk_proj_raw)) if chunk_proj_raw else proj_uuid

                contextual_text = getattr(chunk, "contextual_text", None)
                indexing_text = contextual_text or chunk.text

                cursor.execute(
                    """
                    INSERT INTO document_chunks (
                        chunk_id,
                        document_id,
                        organization_id,
                        project_id,
                        chunk_index,
                        text,
                        contextual_text,
                        search_vector,
                        section_path,
                        source_block_indices,
                        page_numbers,
                        content_types,
                        embedding,
                        embedding_model,
                        metadata
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s,
                        to_tsvector('english', %s),
                        %s, %s, %s, %s, %s::vector, %s, %s
                    )
                    """,
                    (
                        str(chunk.chunk_id),
                        document_id,
                        chunk_org_uuid,
                        chunk_proj_uuid,
                        chunk.chunk_index,
                        chunk.text,
                        contextual_text,
                        indexing_text,
                        Jsonb(chunk.section_path),
                        Jsonb(chunk.source_block_indices),
                        Jsonb(chunk.page_numbers),
                        Jsonb(chunk.content_types),
                        str(chunk.embedding),
                        chunk.embedding_model,
                        Jsonb(chunk.metadata),
                    ),
                )

    # The transaction commits when the connection context exits.
    return len(embedded_document.chunks)
