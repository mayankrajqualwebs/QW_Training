
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from sentence_transformers import SentenceTransformer

from app.services.documents.embedding_config import (
    EMBEDDING_MODEL_NAME,
    EMBEDDING_DIMENSION,
)

from app.services.documents.schemas import (
    EmbeddedChunk,
    EmbeddedDocument,
)


# ============================================================
# Embedding Configuration
# ============================================================

@dataclass
class EmbeddingConfig:
    model_name: str = EMBEDDING_MODEL_NAME
    batch_size: int = 32
    normalize_embeddings: bool = True

    def __post_init__(self):
        if not self.model_name:
            raise ValueError(
                "Embedding model name cannot be empty."
            )

        if self.batch_size <= 0:
            raise ValueError(
                "Embedding batch size must be positive."
            )


# ============================================================
# Model Loading
# ============================================================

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


# ============================================================
# Document Embedding
# ============================================================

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

    # --------------------------------------------------------
    # Validate and collect chunk text
    # --------------------------------------------------------

    texts = []

    for chunk in enriched_chunks:
        # Prefer hierarchical contextual_text when available to anchor embeddings to document topics
        contextual_text = getattr(chunk, "contextual_text", None)
        text_to_embed = (contextual_text or chunk.text).strip()

        if not text_to_embed:
            raise ValueError(
                f"Chunk {chunk.chunk_id} contains empty text."
            )

        texts.append(text_to_embed)

    # --------------------------------------------------------
    # Load the cached model
    # --------------------------------------------------------

    model = load_embedding_model(
        config.model_name
    )

    # --------------------------------------------------------
    # Validate model dimension
    # --------------------------------------------------------

    model_dimension = (
        model.get_sentence_embedding_dimension()
    )

    if model_dimension != EMBEDDING_DIMENSION:
        raise ValueError(
            "Embedding model dimension mismatch. "
            f"Expected {EMBEDDING_DIMENSION}, "
            f"received {model_dimension}."
        )

    # --------------------------------------------------------
    # Generate embeddings
    # --------------------------------------------------------

    vectors = model.encode(
        texts,
        batch_size=config.batch_size,
        convert_to_numpy=True,
        normalize_embeddings=config.normalize_embeddings,
        show_progress_bar=True,
    )

    vectors = np.asarray(
        vectors,
        dtype=np.float32,
    )

    # --------------------------------------------------------
    # Validate embedding output
    # --------------------------------------------------------

    if vectors.ndim != 2:
        raise RuntimeError(
            f"Expected a 2D embedding matrix, "
            f"received shape {vectors.shape}."
        )

    if len(vectors) != len(enriched_chunks):
        raise RuntimeError(
            "Embedding count does not match chunk count."
        )

    embedding_dimension = vectors.shape[1]

    if embedding_dimension != EMBEDDING_DIMENSION:
        raise RuntimeError(
            "Generated embedding dimension mismatch. "
            f"Expected {EMBEDDING_DIMENSION}, "
            f"received {embedding_dimension}."
        )

    if not np.isfinite(vectors).all():
        raise ValueError(
            "Non-finite values found in embeddings."
        )

    # --------------------------------------------------------
    # Build embedded chunks
    # --------------------------------------------------------

    embedded_chunks = []

    for chunk, vector in zip(
        enriched_chunks,
        vectors,
    ):
        embedded_chunk = EmbeddedChunk(
            chunk_id=chunk.chunk_id,
            chunk_index=chunk.chunk_index,
            text=chunk.text,
            contextual_text=getattr(chunk, "contextual_text", None),

            document_id=chunk.document_id,
            document_name=chunk.document_name,
            document_type=chunk.document_type,

            organization_id=getattr(chunk, "organization_id", None),
            project_id=getattr(chunk, "project_id", None),

            section_path=list(
                chunk.section_path
            ),

            source_block_indices=list(
                chunk.source_block_indices
            ),

            page_numbers=list(
                chunk.page_numbers
            ),

            content_types=list(
                chunk.content_types
            ),

            embedding=vector.tolist(),
            embedding_model=config.model_name,

            metadata=dict(
                chunk.metadata
            ),
        )

        embedded_chunks.append(
            embedded_chunk
        )

    # --------------------------------------------------------
    # Embedding report
    # --------------------------------------------------------

    document_metadata = dict(
        enriched_document.metadata
    )

    document_metadata["embedding_report"] = {
        "model_name": config.model_name,
        "embedding_dimension": embedding_dimension,
        "chunk_count": len(embedded_chunks),
        "batch_size": config.batch_size,
        "normalized": config.normalize_embeddings,
    }

    # --------------------------------------------------------
    # Return embedded document
    # --------------------------------------------------------

    return EmbeddedDocument(
        document_id=enriched_document.document_id,
        document_name=enriched_document.document_name,
        document_type=enriched_document.document_type,
        organization_id=getattr(enriched_document, "organization_id", None),
        project_id=getattr(enriched_document, "project_id", None),
        chunks=embedded_chunks,
        metadata=document_metadata,
    )
