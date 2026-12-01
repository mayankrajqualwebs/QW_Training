import os
from functools import lru_cache

import numpy as np
from sentence_transformers import CrossEncoder

DEFAULT_RERANKER_MODEL = os.getenv(
    "DOCU_RERANKER_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2"
)


@lru_cache(maxsize=2)
def load_reranker_model(
    model_name: str = DEFAULT_RERANKER_MODEL,
) -> CrossEncoder:
    """
    Load and cache CrossEncoder model in memory.
    Cached per unique model_name.
    """
    return CrossEncoder(model_name)


def rerank_chunks(
    query: str,
    chunks: list[dict],
    top_k: int = 5,
    model_name: str | None = None,
    score_threshold: float | None = None,
) -> list[dict]:
    """
    Rerank a list of candidate chunks against a query using a Cross-Encoder.

    A cross-encoder performs joint self-attention across (query, text) tokens,
    yielding significantly higher retrieval precision than bi-encoder vector similarity.

    Args:
        query: User search query.
        chunks: List of chunk dictionaries (must contain "text").
        top_k: Maximum number of highest-scoring chunks to return.
        model_name: Optional custom cross-encoder model name.
        score_threshold: Optional minimum normalized score filter (0.0 to 1.0).

    Returns:
        List of reranked chunk dictionaries, sorted descending by rerank_score.
    """
    if not chunks:
        return []

    if not query or not query.strip():
        raise ValueError("Search query cannot be empty for reranking.")

    clean_query = query.strip()
    target_model_name = model_name or DEFAULT_RERANKER_MODEL
    model = load_reranker_model(target_model_name)

    # Prepare (query, text) pairs - prefer contextual_text if available for full topic grounding
    pairs = [
        [clean_query, chunk.get("contextual_text") or chunk.get("text", "")]
        for chunk in chunks
    ]

    # Predict cross-encoder raw logits
    raw_scores = model.predict(pairs)

    reranked = []
    for chunk, raw_score in zip(chunks, raw_scores):
        score_float = float(raw_score)
        # Apply sigmoid to normalize logit to [0, 1] probability range
        norm_score = float(1.0 / (1.0 + np.exp(-score_float)))

        updated_chunk = {
            **chunk,
            "rerank_score": norm_score,
            "rerank_raw_score": score_float,
            "reranker_model": target_model_name,
            # Update effective similarity so downstream context builders use reranked confidence
            "similarity": norm_score,
        }

        if score_threshold is None or norm_score >= score_threshold:
            reranked.append(updated_chunk)

    # Sort descending by rerank_score
    reranked.sort(key=lambda c: c["rerank_score"], reverse=True)

    return reranked[:top_k]
