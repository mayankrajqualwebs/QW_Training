import os
from uuid import NAMESPACE_DNS, UUID, uuid5


def _coerce_uuid(value: str | None) -> UUID | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return UUID(s)
    except ValueError as exc:
        raise ValueError(f"Invalid UUID: {s}") from exc

import psycopg
from psycopg.rows import dict_row

from app.services.documents.embedding import (
    EmbeddingConfig,
    load_embedding_model,
)
from app.services.documents.reranking import rerank_chunks


def search_similar_chunks(
    query: str,
    top_k: int = 5,
    document_id: str | None = None,
    document_ids: list[str] | None = None,
    organization_id: str | None = None,
    project_id: str | None = None,
    search_mode: str = "hybrid",
    rerank: bool = True,
    reranker_model: str | None = None,
    rrf_k: int = 60,
    candidate_limit: int | None = None,
    database_url: str | None = None,
    config: EmbeddingConfig | None = None,
) -> list[dict]:
    """
    Search stored document chunks using 2-Stage Retrieval:
    Stage 1: Hybrid Search (Dense vector + BM25 Full-Text Search via RRF).
    Stage 2: Cross-Encoder precision reranking over the top candidates.

    Args:
        query: Natural-language search query or keyword phrase.
        top_k: Maximum number of final results to return.
        document_id: Optional document-specific filter.
        document_ids: Optional list of document-specific filters.
        organization_id: Optional organization-level isolation filter.
        project_id: Optional project-level isolation filter.
        search_mode: "hybrid" (default, Dense + BM25 with RRF), "vector" (pure vector), or "text" (pure BM25).
        rerank: Whether to apply Stage 2 Cross-Encoder reranking (default: True).
        reranker_model: Optional custom Cross-Encoder model name.
        rrf_k: Smoothing constant for Reciprocal Rank Fusion (standard default: 60).
        candidate_limit: Number of candidates to retrieve from database prior to reranking / fusion.
        database_url: Optional PostgreSQL connection URL.
        config: Embedding configuration.

    Returns:
        Ranked list of matching chunks.
    """

    if not query or not query.strip():
        raise ValueError("Search query cannot be empty.")

    if top_k < 1:
        raise ValueError("top_k must be at least 1.")

    if search_mode not in {"hybrid", "vector", "text"}:
        raise ValueError(
            f"Invalid search_mode '{search_mode}'. Expected 'hybrid', 'vector', or 'text'."
        )

    if document_id is not None and document_ids is not None:
        raise ValueError(
            "Use either document_id or document_ids, not both."
        )

    document_uuids = (
        [_coerce_uuid(item) for item in document_ids]
        if document_ids is not None
        else None
    )
    document_uuid = _coerce_uuid(document_id)
    org_uuid = _coerce_uuid(organization_id)
    proj_uuid = _coerce_uuid(project_id)

    config = config or EmbeddingConfig()

    database_url = (
        database_url
        or os.getenv("DOCU_DATABASE_URL")
    )

    if not database_url:
        raise RuntimeError(
            "DOCU_DATABASE_URL is not configured."
        )

    clean_query = query.strip()

    # If reranking is enabled, retrieve a larger pool of candidates from the database
    # to feed into the cross-encoder for fine-grained re-scoring.
    if rerank:
        candidates_count = candidate_limit or max(top_k * 5, 25)
    else:
        candidates_count = candidate_limit or top_k

    db_fetch_limit = candidates_count

    # -------------------------------------------------------------------------
    # 1. Compute query vector if needed (hybrid or vector mode)
    # -------------------------------------------------------------------------
    vector_string = None
    if search_mode in {"hybrid", "vector"}:
        model = load_embedding_model(config.model_name)
        query_embedding = model.encode(
            [clean_query],
            convert_to_numpy=True,
            normalize_embeddings=config.normalize_embeddings,
        )[0]

        if query_embedding.ndim != 1 or len(query_embedding) != 384:
            raise ValueError(
                f"Expected 384 dimensions, got {len(query_embedding)}."
            )

        vector_string = str(query_embedding.tolist())

    # -------------------------------------------------------------------------
    # 2. Stage 1: Candidate Retrieval from PostgreSQL
    # -------------------------------------------------------------------------
    with psycopg.connect(
        database_url,
        row_factory=dict_row,
    ) as connection:

        with connection.cursor() as cursor:
            if search_mode == "hybrid":
                cursor.execute(
                    """
                    WITH dense_matches AS (
                        SELECT
                            dc.chunk_id,
                            dc.document_id,
                            dc.organization_id,
                            dc.project_id,
                            d.document_name,
                            dc.chunk_index,
                            dc.text,
                            dc.contextual_text,
                            dc.section_path,
                            dc.page_numbers,
                            dc.content_types,
                            dc.metadata,
                            1 - (
                                dc.embedding <=> %(vector_string)s::vector
                            ) AS similarity,
                            ROW_NUMBER() OVER (
                                ORDER BY dc.embedding <=> %(vector_string)s::vector
                            ) AS dense_rank
                        FROM document_chunks dc
                        JOIN documents d
                            ON d.document_id = dc.document_id
                        WHERE (
                            %(org_uuid)s::uuid IS NULL
                            OR dc.organization_id = %(org_uuid)s::uuid
                        )
                        AND (
                            %(proj_uuid)s::uuid IS NULL
                            OR dc.project_id = %(proj_uuid)s::uuid
                        )
                        AND (
                            %(document_uuid)s::uuid IS NULL
                            OR dc.document_id = %(document_uuid)s::uuid
                        )
                        AND (
                            %(document_uuids)s::uuid[] IS NULL
                            OR dc.document_id = ANY(%(document_uuids)s::uuid[])
                        )
                        ORDER BY
                            dc.embedding <=> %(vector_string)s::vector
                        LIMIT %(candidate_limit)s
                    ),
                    sparse_matches AS (
                        SELECT
                            dc.chunk_id,
                            dc.document_id,
                            dc.organization_id,
                            dc.project_id,
                            d.document_name,
                            dc.chunk_index,
                            dc.text,
                            dc.contextual_text,
                            dc.section_path,
                            dc.page_numbers,
                            dc.content_types,
                            dc.metadata,
                            ts_rank_cd(
                                dc.search_vector,
                                websearch_to_tsquery('english', %(query_text)s)
                            ) AS text_rank,
                            ROW_NUMBER() OVER (
                                ORDER BY ts_rank_cd(
                                    dc.search_vector,
                                    websearch_to_tsquery('english', %(query_text)s)
                                ) DESC
                            ) AS sparse_rank
                        FROM document_chunks dc
                        JOIN documents d
                            ON d.document_id = dc.document_id
                        WHERE (
                            %(org_uuid)s::uuid IS NULL
                            OR dc.organization_id = %(org_uuid)s::uuid
                        )
                        AND (
                            %(proj_uuid)s::uuid IS NULL
                            OR dc.project_id = %(proj_uuid)s::uuid
                        )
                        AND (
                            %(document_uuid)s::uuid IS NULL
                            OR dc.document_id = %(document_uuid)s::uuid
                        )
                        AND (
                            %(document_uuids)s::uuid[] IS NULL
                            OR dc.document_id = ANY(%(document_uuids)s::uuid[])
                        )
                        AND dc.search_vector @@ websearch_to_tsquery('english', %(query_text)s)
                        ORDER BY
                            text_rank DESC
                        LIMIT %(candidate_limit)s
                    )
                    SELECT
                        COALESCE(d.chunk_id, s.chunk_id) AS chunk_id,
                        COALESCE(d.document_id, s.document_id) AS document_id,
                        COALESCE(d.organization_id, s.organization_id) AS organization_id,
                        COALESCE(d.project_id, s.project_id) AS project_id,
                        COALESCE(d.document_name, s.document_name) AS document_name,
                        COALESCE(d.chunk_index, s.chunk_index) AS chunk_index,
                        COALESCE(d.text, s.text) AS text,
                        COALESCE(d.contextual_text, s.contextual_text) AS contextual_text,
                        COALESCE(d.section_path, s.section_path) AS section_path,
                        COALESCE(d.page_numbers, s.page_numbers) AS page_numbers,
                        COALESCE(d.content_types, s.content_types) AS content_types,
                        COALESCE(d.metadata, s.metadata) AS metadata,
                        d.similarity,
                        s.text_rank,
                        d.dense_rank,
                        s.sparse_rank,
                        (
                            COALESCE(1.0 / (%(rrf_k)s + d.dense_rank), 0.0) +
                            COALESCE(1.0 / (%(rrf_k)s + s.sparse_rank), 0.0)
                        ) AS rrf_score
                    FROM dense_matches d
                    FULL OUTER JOIN sparse_matches s
                        ON d.chunk_id = s.chunk_id AND d.document_id = s.document_id
                    ORDER BY
                        rrf_score DESC
                    LIMIT %(fetch_limit)s
                    """,
                    {
                        "vector_string": vector_string,
                        "query_text": clean_query,
                        "org_uuid": org_uuid,
                        "proj_uuid": proj_uuid,
                        "document_uuid": document_uuid,
                        "document_uuids": document_uuids,
                        "candidate_limit": candidates_count,
                        "rrf_k": rrf_k,
                        "fetch_limit": db_fetch_limit,
                    },
                )
                results = cursor.fetchall()

            elif search_mode == "vector":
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
                        dc.contextual_text,
                        dc.section_path,
                        dc.page_numbers,
                        dc.content_types,
                        dc.metadata,
                        1 - (
                            dc.embedding <=> %(vector_string)s::vector
                        ) AS similarity
                    FROM document_chunks dc
                    JOIN documents d
                        ON d.document_id = dc.document_id
                    WHERE (
                        %(org_uuid)s::uuid IS NULL
                        OR dc.organization_id = %(org_uuid)s::uuid
                    )
                    AND (
                        %(proj_uuid)s::uuid IS NULL
                        OR dc.project_id = %(proj_uuid)s::uuid
                    )
                    AND (
                        %(document_uuid)s::uuid IS NULL
                        OR dc.document_id = %(document_uuid)s::uuid
                    )
                    AND (
                        %(document_uuids)s::uuid[] IS NULL
                        OR dc.document_id = ANY(%(document_uuids)s::uuid[])
                    )
                    ORDER BY
                        dc.embedding <=> %(vector_string)s::vector
                    LIMIT %(fetch_limit)s
                    """,
                    {
                        "vector_string": vector_string,
                        "org_uuid": org_uuid,
                        "proj_uuid": proj_uuid,
                        "document_uuid": document_uuid,
                        "document_uuids": document_uuids,
                        "fetch_limit": db_fetch_limit,
                    },
                )
                results = cursor.fetchall()

            elif search_mode == "text":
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
                        dc.contextual_text,
                        dc.section_path,
                        dc.page_numbers,
                        dc.content_types,
                        dc.metadata,
                        ts_rank_cd(
                            dc.search_vector,
                            websearch_to_tsquery('english', %(query_text)s)
                        ) AS text_rank
                    FROM document_chunks dc
                    JOIN documents d
                        ON d.document_id = dc.document_id
                    WHERE (
                        %(org_uuid)s::uuid IS NULL
                        OR dc.organization_id = %(org_uuid)s::uuid
                    )
                    AND (
                        %(proj_uuid)s::uuid IS NULL
                        OR dc.project_id = %(proj_uuid)s::uuid
                    )
                    AND (
                        %(document_uuid)s::uuid IS NULL
                        OR dc.document_id = %(document_uuid)s::uuid
                    )
                    AND (
                        %(document_uuids)s::uuid[] IS NULL
                        OR dc.document_id = ANY(%(document_uuids)s::uuid[])
                    )
                    AND dc.search_vector @@ websearch_to_tsquery('english', %(query_text)s)
                    ORDER BY
                        text_rank DESC
                    LIMIT %(fetch_limit)s
                    """,
                    {
                        "query_text": clean_query,
                        "org_uuid": org_uuid,
                        "proj_uuid": proj_uuid,
                        "document_uuid": document_uuid,
                        "document_uuids": document_uuids,
                        "fetch_limit": db_fetch_limit,
                    },
                )
                results = cursor.fetchall()

    formatted_results = []
    for result in results:
        raw_similarity = result.get("similarity")
        rrf_score = result.get("rrf_score")
        text_rank = result.get("text_rank")

        effective_similarity = (
            float(raw_similarity)
            if raw_similarity is not None
            else (float(rrf_score) if rrf_score is not None else float(text_rank or 0.0))
        )

        item = {
            **result,
            "document_id": str(result["document_id"]),
            "organization_id": (
                str(result["organization_id"])
                if result.get("organization_id") else None
            ),
            "project_id": (
                str(result["project_id"])
                if result.get("project_id") else None
            ),
            "similarity": (
                float(raw_similarity)
                if raw_similarity is not None
                else None
            ),
        }

        if rrf_score is not None:
            item["rrf_score"] = float(rrf_score)
        if text_rank is not None:
            item["text_rank"] = float(text_rank)
        if result.get("dense_rank") is not None:
            item["dense_rank"] = int(result["dense_rank"])
        if result.get("sparse_rank") is not None:
            item["sparse_rank"] = int(result["sparse_rank"])

        formatted_results.append(item)

    # -------------------------------------------------------------------------
    # 3. Stage 2: Cross-Encoder Reranking
    # -------------------------------------------------------------------------
    if rerank and formatted_results:
        return rerank_chunks(
            query=clean_query,
            chunks=formatted_results,
            top_k=top_k,
            model_name=reranker_model,
        )

    return formatted_results[:top_k]
