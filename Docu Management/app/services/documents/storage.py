
import os
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from app.services.documents.schemas import EmbeddedDocument


def store_embedded_document(
    embedded_document: EmbeddedDocument,
    database_url: str | None = None,
) -> int:
    """
    Persist an EmbeddedDocument and all its chunks.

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

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:

            # Insert or update document information.
            cursor.execute(
                """
                INSERT INTO documents (
                    document_id,
                    document_name,
                    document_type,
                    metadata
                )
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (document_id)
                DO UPDATE SET
                    document_name = EXCLUDED.document_name,
                    document_type = EXCLUDED.document_type,
                    metadata = EXCLUDED.metadata
                """,
                (
                    document_id,
                    embedded_document.document_name,
                    embedded_document.document_type,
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

            # Insert all embedded chunks.
            for chunk in embedded_document.chunks:

                if len(chunk.embedding) != 384:
                    raise ValueError(
                        f"Chunk {chunk.chunk_id} has "
                        f"{len(chunk.embedding)} dimensions; "
                        "expected 384."
                    )

                cursor.execute(
                    """
                    INSERT INTO document_chunks (
                        chunk_id,
                        document_id,
                        chunk_index,
                        text,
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
                        %s, %s::vector, %s, %s
                    )
                    """,
                    (
                        str(chunk.chunk_id),
                        document_id,
                        chunk.chunk_index,
                        chunk.text,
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
