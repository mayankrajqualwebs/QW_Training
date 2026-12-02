"""
Summary Batcher
===============
Packs ordered document chunks into token-bounded batches for the Map stage,
accounting for prompt instructions and chunk metadata.
"""

from app.schemas.summarization import SummaryBatch, SummaryChunk, SummaryConfig
from app.services.documents.chunking import count_tokens, split_text_by_tokens

DEFAULT_PROMPT_OVERHEAD_TOKENS = 250


def format_chunk_for_summary(chunk: SummaryChunk) -> str:
    """Format a SummaryChunk with lightweight section/page metadata."""
    section_str = " > ".join(chunk.section_path) if chunk.section_path else "General"
    pages_str = ", ".join(str(p) for p in chunk.page_numbers) if chunk.page_numbers else "N/A"
    header = f"[Chunk {chunk.chunk_index} | Pages: {pages_str} | Section: {section_str}]"
    return f"{header}\n{chunk.text.strip()}"


def pack_chunks_into_batches(
    chunks: list[SummaryChunk],
    config: SummaryConfig | None = None,
    prompt_overhead_tokens: int = DEFAULT_PROMPT_OVERHEAD_TOKENS,
) -> list[SummaryBatch]:
    """
    Pack ordered SummaryChunks into token-aware SummaryBatch objects.

    Leaves `prompt_overhead_tokens` of headroom inside `config.map_batch_input_tokens`
    so the complete Gemini request fits within the configured token budget.
    Oversized single chunks are safely split using `split_text_by_tokens()`.
    """
    if not chunks:
        return []

    cfg = config or SummaryConfig()
    max_content_tokens = cfg.map_batch_input_tokens - prompt_overhead_tokens
    if max_content_tokens <= 100:
        raise ValueError(
            "map_batch_input_tokens must exceed prompt_overhead_tokens by at least 100 tokens."
        )

    batches: list[SummaryBatch] = []
    current_parts: list[str] = []
    current_indices: list[int] = []
    current_tokens = 0

    def _flush() -> None:
        nonlocal current_parts, current_indices, current_tokens
        if not current_parts:
            return
        batch_text = "\n\n".join(current_parts)
        batches.append(
            SummaryBatch(
                batch_index=len(batches),
                text=batch_text,
                token_count=count_tokens(batch_text) + prompt_overhead_tokens,
                chunk_indices=list(current_indices),
            )
        )
        current_parts = []
        current_indices = []
        current_tokens = 0

    for chunk in chunks:
        formatted = format_chunk_for_summary(chunk)
        chunk_tokens = count_tokens(formatted)

        # If a single chunk exceeds the entire batch budget, split it safely
        if chunk_tokens > max_content_tokens:
            _flush()
            pieces = split_text_by_tokens(
                chunk.text.strip(),
                max_tokens=max_content_tokens - 50,
                overlap_tokens=25,
            )
            for piece in pieces:
                piece_chunk = SummaryChunk(
                    chunk_index=chunk.chunk_index,
                    text=piece,
                    section_path=chunk.section_path,
                    page_numbers=chunk.page_numbers,
                    content_types=chunk.content_types,
                    metadata=chunk.metadata,
                )
                formatted_piece = format_chunk_for_summary(piece_chunk)
                batches.append(
                    SummaryBatch(
                        batch_index=len(batches),
                        text=formatted_piece,
                        token_count=count_tokens(formatted_piece) + prompt_overhead_tokens,
                        chunk_indices=[chunk.chunk_index],
                    )
                )
            continue

        # Flush if adding this chunk would exceed the batch budget
        if current_parts and (current_tokens + chunk_tokens + 2) > max_content_tokens:
            _flush()

        current_parts.append(formatted)
        current_indices.append(chunk.chunk_index)
        current_tokens += chunk_tokens + (2 if len(current_parts) > 1 else 0)

    _flush()
    return batches
