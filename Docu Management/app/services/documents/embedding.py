
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from sentence_transformers import SentenceTransformer

from app.services.documents.schemas import (
    EmbeddedChunk,
    EmbeddedDocument,
)


@dataclass
class EmbeddingConfig:
    model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
    batch_size: int = 32
    normalize_embeddings: bool = True


@lru_cache(maxsize=2)
def load_embedding_model(
    model_name: str,
) -> SentenceTransformer:
    """
    Load and cache the embedding model.

    The model is loaded only once per model name
    within the current Python process.
    """
    return SentenceTransformer(model_name)


def embed_enriched_document(
    enriched_document,
    config: EmbeddingConfig | None = None,
) -> EmbeddedDocument:
    """
    Convert enriched document chunks into embeddings.

    Input:
        EnrichedDocument

    Output:
        EmbeddedDocument
    """
    if config is None:
        config = EmbeddingConfig()

    enriched_chunks = enriched_document.chunks

    if not enriched_chunks:
        raise ValueError(
            "Cannot generate embeddings: document has no chunks."
        )

    texts = []

    for chunk in enriched_chunks:
        text = chunk.text.strip()

        if not text:
            raise ValueError(
                f"Chunk {chunk.chunk_id} contains empty text."
            )

        texts.append(text)

    model = load_embedding_model(config.model_name)

    vectors = model.encode(
        texts,
        batch_size=config.batch_size,
        convert_to_numpy=True,
        normalize_embeddings=config.normalize_embeddings,
        show_progress_bar=True,
    )

    if len(vectors) != len(enriched_chunks):
        raise RuntimeError(
            "Embedding count does not match chunk count."
        )

    embedding_dimension = int(vectors.shape[1])

    embedded_chunks = []

    for chunk, vector in zip(enriched_chunks, vectors):
        vector = np.asarray(vector, dtype=np.float32)

        if vector.ndim != 1:
            raise ValueError(
                f"Invalid embedding shape for chunk "
                f"{chunk.chunk_id}: {vector.shape}"
            )

        if not np.isfinite(vector).all():
            raise ValueError(
                f"Non-finite values found in chunk "
                f"{chunk.chunk_id} embedding."
            )

        embedded_chunk = EmbeddedChunk(
            chunk_id=chunk.chunk_id,
            chunk_index=chunk.chunk_index,
            text=chunk.text,

            document_id=chunk.document_id,
            document_name=chunk.document_name,
            document_type=chunk.document_type,

            section_path=list(chunk.section_path),
            source_block_indices=list(
                chunk.source_block_indices
            ),
            page_numbers=list(chunk.page_numbers),
            content_types=list(chunk.content_types),

            embedding=vector.tolist(),
            embedding_model=config.model_name,

            metadata=dict(chunk.metadata),
        )

        embedded_chunks.append(embedded_chunk)

    document_metadata = dict(enriched_document.metadata)

    document_metadata["embedding_report"] = {
        "model_name": config.model_name,
        "embedding_dimension": embedding_dimension,
        "chunk_count": len(embedded_chunks),
        "batch_size": config.batch_size,
        "normalized": config.normalize_embeddings,
    }

    return EmbeddedDocument(
        document_id=enriched_document.document_id,
        document_name=enriched_document.document_name,
        document_type=enriched_document.document_type,
        chunks=embedded_chunks,
        metadata=document_metadata,
    )
