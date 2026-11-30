
from typing import Any


def build_rag_context(
    search_results: list[dict[str, Any]],
    max_context_chars: int = 12000,
) -> dict[str, Any]:
    """
    Build a structured context from semantic search results.

    Args:
        search_results: Ranked results from search_similar_chunks().
        max_context_chars: Maximum characters allowed in context.

    Returns:
        Dictionary containing formatted context and source metadata.
    """

    if max_context_chars < 1:
        raise ValueError(
            "max_context_chars must be at least 1."
        )

    context_parts: list[str] = []
    sources: list[dict[str, Any]] = []

    current_length = 0
    used_chunks = 0

    for rank, result in enumerate(search_results, start=1):
        text = result.get("text", "").strip()

        if not text:
            continue

        source_id = f"S{rank}"

        document_name = result.get(
            "document_name",
            "Unknown document",
        )

        chunk_index = result.get(
            "chunk_index",
            "Unknown",
        )

        page_numbers = result.get(
            "page_numbers",
            [],
        )

        similarity = result.get(
            "similarity",
            None,
        )

        source_header = (
            f"[{source_id}] "
            f"Document: {document_name} | "
            f"Chunk: {chunk_index} | "
            f"Pages: {page_numbers} | "
            f"Similarity: {similarity}"
        )

        chunk_content = (
            f"{source_header}\n"
            f"{text}"
        )

        separator = "\n\n" if context_parts else ""
        separator_length = len(separator)

        remaining_budget = (
            max_context_chars
            - current_length
            - separator_length
        )

        if remaining_budget <= 0:
            break

        truncated = False

        # Include a partial chunk only when necessary.
        if len(chunk_content) > remaining_budget:
            chunk_content = chunk_content[:remaining_budget]
            truncated = True

        if not chunk_content:
            break

        context_parts.append(
            separator + chunk_content
        )

        current_length += (
            separator_length
            + len(chunk_content)
        )

        used_chunks += 1

        sources.append({
            "source_id": source_id,
            "document_name": document_name,
            "chunk_index": chunk_index,
            "page_numbers": page_numbers,
            "similarity": similarity,
            "truncated": truncated,
        })

        # Stop after including a truncated chunk.
        if truncated:
            break

    context = "".join(context_parts)

    return {
        "context": context,
        "sources": sources,
        "used_chunks": used_chunks,
        "context_chars": len(context),
    }
