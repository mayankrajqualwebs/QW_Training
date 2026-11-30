from uuid import uuid4

from app.services.documents.schemas import (
    ChunkedDocument,
    EnrichedChunk,
    EnrichedDocument,
)


PIPELINE_VERSION = "0.1.0"


def enrich_document_metadata(
    chunked_document: ChunkedDocument,
    document_id: str | None = None,
    organization_id: str | None = None,
    project_id: str | None = None,
) -> EnrichedDocument:
    document_id = document_id or str(uuid4())

    document_metadata = {
        "pipeline_version": PIPELINE_VERSION,
        "organization_id": organization_id,
        "project_id": project_id,
        "chunk_count": len(chunked_document.chunks),
        "chunking_config": {
            "target_chars": chunked_document.metadata.get(
                "target_chars"
            ),
            "max_chars": chunked_document.metadata.get(
                "max_chars"
            ),
            "overlap_chars": chunked_document.metadata.get(
                "overlap_chars"
            ),
        },
        "average_chunk_chars": (
            chunked_document.metadata.get(
                "average_chunk_chars"
            )
        ),
        "largest_chunk_chars": (
            chunked_document.metadata.get(
                "largest_chunk_chars"
            )
        ),
    }

    enriched_document = EnrichedDocument(
        document_id=document_id,
        document_name=chunked_document.document_name,
        document_type=chunked_document.document_type,
        organization_id=organization_id,
        project_id=project_id,
        metadata=document_metadata,
    )

    for chunk in chunked_document.chunks:
        enriched_chunk = EnrichedChunk(
            chunk_id=chunk.chunk_id,
            chunk_index=chunk.chunk_index,
            text=chunk.text,
            document_id=document_id,
            document_name=chunked_document.document_name,
            document_type=chunked_document.document_type,
            organization_id=organization_id,
            project_id=project_id,
            section_path=chunk.section_path.copy(),
            source_block_indices=(
                chunk.source_block_indices.copy()
            ),
            page_numbers=chunk.page_numbers.copy(),
            content_types=chunk.content_types.copy(),
            metadata={
                "pipeline_version": PIPELINE_VERSION,
                "chunk_char_count": len(chunk.text),
                "has_table": "table" in chunk.content_types,
                "has_paragraph": (
                    "paragraph" in chunk.content_types
                ),
            },
        )

        enriched_document.chunks.append(enriched_chunk)

    return enriched_document