
from dataclasses import dataclass
from typing import Optional

from app.services.documents.schemas import (
    ChunkedDocument,
    DocumentChunk,
    ParsedContentItem,
    ParsedDocument,
    ParsedSection,
)


@dataclass
class ChunkingConfig:
    target_chars: int = 1200
    max_chars: int = 1600
    overlap_chars: int = 150

    def __post_init__(self):
        if self.target_chars <= 0:
            raise ValueError("target_chars must be positive")

        if self.max_chars < self.target_chars:
            raise ValueError(
                "max_chars must be >= target_chars"
            )

        if self.overlap_chars < 0:
            raise ValueError(
                "overlap_chars cannot be negative"
            )

        if self.overlap_chars >= self.target_chars:
            raise ValueError(
                "overlap_chars must be smaller than target_chars"
            )


def split_text(
    text: str,
    max_chars: int,
    overlap_chars: int,
) -> list[str]:
    """
    Split oversized text into character-bounded pieces.

    Boundary preference:
    1. Sentence punctuation
    2. Whitespace
    3. Hard character boundary

    Overlap preserves some surrounding context between chunks.
    """

    text = text.strip()

    if not text:
        return []

    if max_chars <= 0:
        raise ValueError("max_chars must be positive")

    if overlap_chars < 0:
        raise ValueError(
            "overlap_chars cannot be negative"
        )

    if overlap_chars >= max_chars:
        raise ValueError(
            "overlap_chars must be smaller than max_chars"
        )

    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    start = 0
    text_length = len(text)

    while start < text_length:
        end = min(start + max_chars, text_length)

        if end < text_length:
            # Prefer the last sentence boundary within
            # the current character window.
            sentence_boundaries = [
                text.rfind(". ", start, end),
                text.rfind("? ", start, end),
                text.rfind("! ", start, end),
            ]

            sentence_boundary = max(
                sentence_boundaries
            )

            if sentence_boundary > start:
                end = sentence_boundary + 1

            else:
                # If no sentence boundary exists,
                # prefer a whitespace boundary.
                whitespace_boundary = text.rfind(
                    " ",
                    start,
                    end,
                )

                if whitespace_boundary > start:
                    end = whitespace_boundary

        piece = text[start:end].strip()

        if piece:
            chunks.append(piece)

        if end >= text_length:
            break

        # Move backward to preserve overlapping context.
        next_start = end - overlap_chars

        # Guarantee forward progress.
        if next_start <= start:
            next_start = end

        start = next_start

    return chunks


def create_chunk(
    chunk_id: int,
    chunk_index: int,
    text: str,
    section_path: list[str],
    source_block_indices: list[int],
    page_numbers: list[int],
    content_types: list[str],
) -> DocumentChunk:
    """
    Create a DocumentChunk with normalized metadata.
    """

    return DocumentChunk(
        chunk_id=chunk_id,
        text=text.strip(),
        section_path=section_path.copy(),
        chunk_index=chunk_index,
        source_block_indices=sorted(
            set(source_block_indices)
        ),
        page_numbers=sorted(
            set(page_numbers)
        ),
        content_types=list(
            dict.fromkeys(content_types)
        ),
    )


def split_table(
    text: str,
    max_chars: int,
) -> list[str]:
    """
    Split a flattened table by rows.

    Rows are kept together whenever possible.
    A single oversized row is split as a fallback.
    """

    if max_chars <= 0:
        raise ValueError("max_chars must be positive")

    rows = [
        row.strip()
        for row in text.splitlines()
        if row.strip()
    ]

    if not rows:
        return []

    chunks: list[str] = []
    current_rows: list[str] = []
    current_chars = 0

    for row in rows:

        # A row larger than the limit cannot remain intact.
        if len(row) > max_chars:

            if current_rows:
                chunks.append(
                    "\n".join(current_rows)
                )

                current_rows = []
                current_chars = 0

            chunks.extend(
                split_text(
                    row,
                    max_chars=max_chars,
                    overlap_chars=0,
                )
            )

            continue

        separator_chars = (
            1 if current_rows else 0
        )

        row_size = (
            len(row) + separator_chars
        )

        # Flush before adding a row that exceeds
        # the table chunk limit.
        if (
            current_rows
            and current_chars + row_size > max_chars
        ):
            chunks.append(
                "\n".join(current_rows)
            )

            current_rows = []
            current_chars = 0

            separator_chars = 0
            row_size = len(row)

        current_rows.append(row)
        current_chars += row_size

    if current_rows:
        chunks.append(
            "\n".join(current_rows)
        )

    return chunks


def chunk_document(
    document: ParsedDocument,
    config: Optional[ChunkingConfig] = None,
) -> ChunkedDocument:
    """
    Convert a parsed document into character-bounded chunks.

    Normal paragraphs are buffered toward target_chars.
    Oversized paragraphs are split independently.
    Tables are chunked separately from paragraphs.
    """

    config = config or ChunkingConfig()

    output = ChunkedDocument(
        document_name=document.document_name,
        document_type=document.document_type,
        metadata={
            "target_chars": config.target_chars,
            "max_chars": config.max_chars,
            "overlap_chars": config.overlap_chars,
        },
    )

    next_chunk_id = 1

    def emit_chunk(
        text_parts: list[str],
        block_indices: list[int],
        page_numbers: list[int],
        content_types: list[str],
        section_path: list[str],
    ):
        nonlocal next_chunk_id

        text = "\n\n".join(
            part.strip()
            for part in text_parts
            if part.strip()
        ).strip()

        if not text:
            return

        # Final safety check. This should not normally
        # trigger because the chunking logic already
        # respects the configured limits.
        if len(text) > config.max_chars:
            raise ValueError(
                f"Generated chunk exceeds max_chars: "
                f"{len(text)} > {config.max_chars}"
            )

        chunk = create_chunk(
            chunk_id=next_chunk_id,
            chunk_index=len(output.chunks),
            text=text,
            section_path=section_path,
            source_block_indices=block_indices,
            page_numbers=page_numbers,
            content_types=content_types,
        )

        output.chunks.append(chunk)
        next_chunk_id += 1

    def process_section(
        section: ParsedSection,
        parent_path: list[str],
    ):
        section_path = parent_path.copy()

        if section.title:
            section_path.append(section.title)

        text_parts: list[str] = []
        block_indices: list[int] = []
        page_numbers: list[int] = []
        content_types: list[str] = []

        current_chars = 0

        def flush():
            nonlocal current_chars

            emit_chunk(
                text_parts=text_parts,
                block_indices=block_indices,
                page_numbers=page_numbers,
                content_types=content_types,
                section_path=section_path,
            )

            text_parts.clear()
            block_indices.clear()
            page_numbers.clear()
            content_types.clear()

            current_chars = 0

        def add_metadata(
            item: ParsedContentItem,
        ):
            if item.source_block_index is not None:
                block_indices.append(
                    item.source_block_index
                )

            if item.page_number is not None:
                page_numbers.append(
                    item.page_number
                )

            content_types.append(
                item.content_type
            )

        for item in section.content:

            # Process nested sections separately.
            if item.content_type == "section":
                flush()

                if item.section is not None:
                    process_section(
                        item.section,
                        section_path,
                    )

                continue

            text = (item.text or "").strip()

            if not text:
                continue

            # Tables remain independent chunks.
            if item.content_type == "table":
                flush()

                table_pieces = split_table(
                    text,
                    max_chars=config.max_chars,
                )

                for table_piece in table_pieces:
                    emit_chunk(
                        text_parts=[table_piece],
                        block_indices=[
                            item.source_block_index
                        ]
                        if item.source_block_index is not None
                        else [],
                        page_numbers=[
                            item.page_number
                        ]
                        if item.page_number is not None
                        else [],
                        content_types=["table"],
                        section_path=section_path,
                    )

                continue

            # Oversized paragraphs are split separately.
            if len(text) > config.max_chars:
                flush()

                paragraph_pieces = split_text(
                    text,
                    max_chars=config.max_chars,
                    overlap_chars=config.overlap_chars,
                )

                for piece in paragraph_pieces:
                    emit_chunk(
                        text_parts=[piece],
                        block_indices=[
                            item.source_block_index
                        ]
                        if item.source_block_index is not None
                        else [],
                        page_numbers=[
                            item.page_number
                        ]
                        if item.page_number is not None
                        else [],
                        content_types=[
                            item.content_type
                        ],
                        section_path=section_path,
                    )

                continue

            separator_chars = (
                2 if text_parts else 0
            )

            # Flush before exceeding target_chars.
            if (
                text_parts
                and current_chars
                + separator_chars
                + len(text)
                > config.target_chars
            ):
                flush()

                separator_chars = 0

            text_parts.append(text)
            add_metadata(item)

            current_chars += (
                len(text)
                + separator_chars
            )

        flush()

    for section in document.sections:
        process_section(section, [])

    chunk_lengths = [
        len(chunk.text)
        for chunk in output.chunks
    ]

    output.metadata.update({
        "chunk_count": len(output.chunks),
        "average_chunk_chars": (
            round(
                sum(chunk_lengths)
                / len(chunk_lengths)
            )
            if chunk_lengths
            else 0
        ),
        "largest_chunk_chars": max(
            chunk_lengths,
            default=0,
        ),
    })

    return output
