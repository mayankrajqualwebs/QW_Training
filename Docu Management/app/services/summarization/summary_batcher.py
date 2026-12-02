
"""
Summary Batcher
===============
Packs ordered document chunks into token-bounded batches for the Map stage.

Features:
- Preserves original chunk order.
- Includes section/page metadata in token calculations.
- Uses exact candidate batch token counts.
- Splits oversized chunks and verifies formatted pieces.
- Includes prompt overhead in the final token_count.
"""

from app.schemas.summarization import (
    SummaryBatch,
    SummaryChunk,
    SummaryConfig,
)
from app.services.documents.chunking import (
    count_tokens,
    split_text_by_tokens,
)


DEFAULT_PROMPT_OVERHEAD_TOKENS = 250
DEFAULT_SPLIT_OVERLAP_TOKENS = 25
SPLIT_SAFETY_MARGIN_TOKENS = 10


def format_chunk_for_summary(chunk: SummaryChunk) -> str:
    """Format a chunk with lightweight source metadata."""

    section_str = (
        " > ".join(chunk.section_path)
        if chunk.section_path
        else "General"
    )

    pages_str = (
        ", ".join(str(page) for page in chunk.page_numbers)
        if chunk.page_numbers
        else "N/A"
    )

    header = (
        f"[Chunk {chunk.chunk_index} | "
        f"Pages: {pages_str} | "
        f"Section: {section_str}]"
    )

    text = chunk.text.strip()

    return f"{header}\n{text}"


def _split_oversized_chunk(
    chunk: SummaryChunk,
    max_content_tokens: int,
) -> list[str]:
    """
    Split an oversized chunk into formatted pieces.

    Each returned piece is already formatted with metadata and is
    guaranteed to fit within max_content_tokens.

    The function progressively reduces the split size if the initial
    split still exceeds the budget after metadata is added.
    """

    original_text = chunk.text.strip()

    if not original_text:
        return []

    # Metadata consumes tokens too, so calculate its cost first.
    empty_chunk = SummaryChunk(
        chunk_index=chunk.chunk_index,
        text="",
        section_path=chunk.section_path,
        page_numbers=chunk.page_numbers,
        content_types=chunk.content_types,
        metadata=chunk.metadata,
    )

    header_tokens = count_tokens(format_chunk_for_summary(empty_chunk))

    available_text_tokens = (
        max_content_tokens
        - header_tokens
        - SPLIT_SAFETY_MARGIN_TOKENS
    )

    if available_text_tokens <= 0:
        raise ValueError(
            f"Metadata for chunk {chunk.chunk_index} exceeds "
            "the available batch token budget."
        )

    pending_texts = [original_text]
    formatted_pieces: list[str] = []

    while pending_texts:
        text = pending_texts.pop(0)

        piece_chunk = SummaryChunk(
            chunk_index=chunk.chunk_index,
            text=text,
            section_path=chunk.section_path,
            page_numbers=chunk.page_numbers,
            content_types=chunk.content_types,
            metadata=chunk.metadata,
        )

        formatted = format_chunk_for_summary(piece_chunk)

        if count_tokens(formatted) <= max_content_tokens:
            formatted_pieces.append(formatted)
            continue

        text_tokens = count_tokens(text)

        if text_tokens <= 1:
            raise ValueError(
                f"Unable to split chunk {chunk.chunk_index} "
                "within the configured token budget."
            )

        # Start with the metadata-adjusted budget.
        split_limit = min(
            available_text_tokens,
            text_tokens - 1,
        )

        overlap = min(
            DEFAULT_SPLIT_OVERLAP_TOKENS,
            max(0, split_limit // 10),
        )

        split_pieces = split_text_by_tokens(
            text,
            max_tokens=split_limit,
            overlap_tokens=overlap,
        )

        # Detect a splitter that cannot make progress.
        if (
            len(split_pieces) <= 1
            and split_pieces
            and split_pieces[0].strip() == text
        ):
            split_limit = max(1, split_limit // 2)

            if split_limit >= text_tokens:
                raise ValueError(
                    f"Splitter made no progress for chunk "
                    f"{chunk.chunk_index}."
                )

            split_pieces = split_text_by_tokens(
                text,
                max_tokens=split_limit,
                overlap_tokens=min(overlap, split_limit // 2),
            )

        if not split_pieces:
            raise ValueError(
                f"Splitter returned no pieces for chunk "
                f"{chunk.chunk_index}."
            )

        # Add pieces to the front in their original order.
        pending_texts = [
            piece.strip()
            for piece in split_pieces
            if piece.strip()
        ] + pending_texts

    return formatted_pieces


def pack_chunks_into_batches(
    chunks: list[SummaryChunk],
    config: SummaryConfig | None = None,
    prompt_overhead_tokens: int = DEFAULT_PROMPT_OVERHEAD_TOKENS,
) -> list[SummaryBatch]:
    """
    Pack ordered chunks into token-bounded SummaryBatch objects.

    map_batch_input_tokens represents the maximum total input budget
    for the Map request, including reserved prompt overhead.

    The final token_count is:
        count_tokens(batch.text) + prompt_overhead_tokens
    """

    if not chunks:
        return []

    if prompt_overhead_tokens < 0:
        raise ValueError(
            "prompt_overhead_tokens cannot be negative."
        )

    cfg = config or SummaryConfig()

    max_content_tokens = (
        cfg.map_batch_input_tokens - prompt_overhead_tokens
    )

    if max_content_tokens <= 100:
        raise ValueError(
            "map_batch_input_tokens must exceed "
            "prompt_overhead_tokens by more than 100 tokens."
        )

    batches: list[SummaryBatch] = []

    current_parts: list[str] = []
    current_indices: list[int] = []

    def _flush() -> None:
        """Finalize the current batch using an exact token count."""

        nonlocal current_parts, current_indices

        if not current_parts:
            return

        batch_text = "\n\n".join(current_parts)

        total_tokens = (
            count_tokens(batch_text)
            + prompt_overhead_tokens
        )

        if total_tokens > cfg.map_batch_input_tokens:
            raise ValueError(
                "Internal batching error: finalized batch exceeds "
                "map_batch_input_tokens."
            )

        batches.append(
            SummaryBatch(
                batch_index=len(batches),
                text=batch_text,
                token_count=total_tokens,
                chunk_indices=list(current_indices),
            )
        )

        current_parts = []
        current_indices = []

    for chunk in chunks:
        formatted = format_chunk_for_summary(chunk)
        formatted_tokens = count_tokens(formatted)

        # Oversized chunks must be split before normal packing.
        if formatted_tokens > max_content_tokens:
            _flush()

            formatted_pieces = _split_oversized_chunk(
                chunk,
                max_content_tokens=max_content_tokens,
            )

            for formatted_piece in formatted_pieces:
                piece_tokens = count_tokens(formatted_piece)

                # Final defensive check.
                if piece_tokens > max_content_tokens:
                    raise ValueError(
                        f"Split piece from chunk {chunk.chunk_index} "
                        "still exceeds the content token budget."
                    )

                batches.append(
                    SummaryBatch(
                        batch_index=len(batches),
                        text=formatted_piece,
                        token_count=(
                            piece_tokens + prompt_overhead_tokens
                        ),
                        chunk_indices=[chunk.chunk_index],
                    )
                )

            continue

        # Test the complete candidate batch, including separators.
        candidate_parts = current_parts + [formatted]
        candidate_text = "\n\n".join(candidate_parts)

        candidate_tokens = count_tokens(candidate_text)

        if (
            current_parts
            and candidate_tokens > max_content_tokens
        ):
            _flush()

        current_parts.append(formatted)
        current_indices.append(chunk.chunk_index)

    _flush()

    return batches
