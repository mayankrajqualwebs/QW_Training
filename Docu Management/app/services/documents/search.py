import os
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.services.documents.embedding import (
    EmbeddingConfig,
    load_embedding_model,
)


def search_similar_chunks(
    query: str,
    top_k: int = 5,
    document_id: str | None = None,
    document_ids: list[str] | None = None,
    organization_id: str | None = None,
    project_id: str | None = None,
    database_url: str | None = None,
    config: EmbeddingConfig | None = None,
) -> list[dict]:
    """
    Search stored document chunks using cosine similarity with optional tenant scoping.

    Args:
        query: Natural-language search query.
        top_k: Maximum number of results.
        document_id: Optional document-specific filter.
        document_ids: Optional list of document-specific filters.
        organization_id: Optional organization-level isolation filter.
        project_id: Optional project-level isolation filter.
        database_url: Optional PostgreSQL connection URL.
        config: Embedding configuration.

    Returns:
        Ranked list of matching chunks.
    """

    if not query or not query.strip():
        raise ValueError("Search query cannot be empty.")

    if top_k < 1:
        raise ValueError("top_k must be at least 1.")

    if document_id is not None and document_ids is not None:
        raise ValueError(
            "Use either document_id or document_ids, not both."
        )

    document_uuids = (
        [UUID(str(item)) for item in document_ids]
        if document_ids is not None
        else None
    )
    document_uuid = (
        UUID(str(document_id))
        if document_id is not None
        else None
    )

    org_uuid = (
        UUID(str(organization_id))
        if organization_id is not None
        else None
    )
    proj_uuid = (
        UUID(str(project_id))
        if project_id is not None
        else None
    )

    config = config or EmbeddingConfig()

    database_url = (
        database_url
        or os.getenv("DOCU_DATABASE_URL")
    )

    if not database_url:
        raise RuntimeError(
            "DOCU_DATABASE_URL is not configured."
        )

    # Generate query embedding using the same model.
    model = load_embedding_model(config.model_name)

    query_embedding = model.encode(
        [query.strip()],
        convert_to_numpy=True,
        normalize_embeddings=config.normalize_embeddings,
    )[0]

    if query_embedding.ndim != 1:
        raise ValueError(
            "Query embedding must be a 1D vector."
        )

    if len(query_embedding) != 384:
        raise ValueError(
            f"Expected 384 dimensions, got "
            f"{len(query_embedding)}."
        )

    # pgvector accepts vector values in this format:
    # '[0.12,0.34,...]'
    vector_string = str(query_embedding.tolist())

    with psycopg.connect(
        database_url,
        row_factory=dict_row,
    ) as connection:

        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    dc.chunk_id,
                    dc.document_id,
                    dc.organization_id,
                    dc.project_id,
                    d.document_name,
                    dc.chunk_index,
                    dc.text,
                    dc.section_path,
                    dc.page_numbers,
                    dc.content_types,
                    dc.metadata,
                    1 - (
                        dc.embedding <=> %s::vector
                    ) AS similarity
                FROM document_chunks dc
                JOIN documents d
                    ON d.document_id = dc.document_id
                WHERE (
                    %s::uuid IS NULL
                    OR dc.organization_id = %s::uuid
                )
                AND (
                    %s::uuid IS NULL
                    OR dc.project_id = %s::uuid
                )
                AND (
                    %s::uuid IS NULL
                    OR dc.document_id = %s::uuid
                )
                AND (
                    %s::uuid[] IS NULL
                    OR dc.document_id = ANY(%s::uuid[])
                )
                ORDER BY
                    dc.embedding <=> %s::vector
                LIMIT %s
                """,
                (
                    vector_string,
                    org_uuid,
                    org_uuid,
                    proj_uuid,
                    proj_uuid,
                    document_uuid,
                    document_uuid,
                    document_uuids,
                    document_uuids,
                    vector_string,
                    top_k,
                ),
            )

            results = cursor.fetchall()

    return [
        {
            **result,
            "document_id": str(result["document_id"]),
            "organization_id": str(result["organization_id"]) if result.get("organization_id") else None,
            "project_id": str(result["project_id"]) if result.get("project_id") else None,
            "similarity": float(result["similarity"]),
        }
        for result in results
    ]
