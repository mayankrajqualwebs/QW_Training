
from typing import Any


def reorder_lost_in_middle(
    search_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Reorder ranked search results into a U-shaped ("Lost-in-the-Middle") layout:
    highest-relevance chunks at the start and end of the context window,
    and lower-relevance chunks in the middle.
    """
    if len(search_results) <= 2:
        return list(search_results)

    reordered: list[dict[str, Any]] = [None] * len(search_results)  # type: ignore[list-item]
    left = 0
    right = len(search_results) - 1

    for idx, item in enumerate(search_results):
        if idx % 2 == 0:
            reordered[left] = item
            left += 1
        else:
            reordered[right] = item
            right -= 1

    return reordered


def build_rag_context(
    search_results: list[dict[str, Any]],
    max_context_chars: int = 12000,
    reorder_for_attention: bool = True,
) -> dict[str, Any]:
    """
    Build a structured context from semantic search results.

    Args:
        search_results: Ranked results from search_similar_chunks().
        max_context_chars: Maximum characters allowed in context.
        reorder_for_attention: Apply U-shaped Lost-in-the-Middle reordering (default: True).

    Returns:
        Dictionary containing formatted context and source metadata.
    """

    if max_context_chars < 1:
        raise ValueError(
            "max_context_chars must be at least 1."
        )

    ordered_results = (
        reorder_lost_in_middle(search_results)
        if reorder_for_attention
        else list(search_results)
    )

    context_parts: list[str] = []
    sources: list[dict[str, Any]] = []

    current_length = 0
    used_chunks = 0

    for rank, result in enumerate(ordered_results, start=1):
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
