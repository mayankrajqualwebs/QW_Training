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
    if not chunks:
        return []

    if not query or not query.strip():
        raise ValueError("Search query cannot be empty for reranking.")

    if top_k < 1:
        raise ValueError("top_k must be at least 1.")

    if score_threshold is not None and not 0.0 <= score_threshold <= 1.0:
        raise ValueError("score_threshold must be between 0 and 1.")

    clean_query = query.strip()
    target_model_name = model_name or DEFAULT_RERANKER_MODEL
    model = load_reranker_model(target_model_name)

    pairs = [
        [
            clean_query,
            (chunk.get("contextual_text") or chunk.get("text") or "").strip(),
        ]
        for chunk in chunks
    ]

    raw_scores = np.asarray(model.predict(pairs)).reshape(-1)

    if len(raw_scores) != len(chunks):
        raise RuntimeError(
            "Cross-encoder returned a different number of scores "
            "than the number of input chunks."
        )

    reranked = []

    for chunk, raw_score in zip(chunks, raw_scores):
        score_float = float(raw_score)

        # Stable sigmoid transformation.
        norm_score = float(
            1.0 / (1.0 + np.exp(-np.clip(score_float, -500, 500)))
        )

        updated_chunk = {
            **chunk,
            "rerank_score": norm_score,
            "rerank_raw_score": score_float,
            "reranker_model": target_model_name,
            # Preserve original vector similarity and RRF scores.
        }

        if score_threshold is None or norm_score >= score_threshold:
            reranked.append(updated_chunk)

    reranked.sort(
        key=lambda chunk: chunk["rerank_score"],
        reverse=True,
    )

    return reranked[:top_k]
