from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Optional

from app.services.documents.embedding_config import EMBEDDING_MODEL_NAME
from app.services.documents.schemas import (
    ChunkedDocument,
    DocumentChunk,
    ParsedContentItem,
    ParsedDocument,
    ParsedSection,
)


@lru_cache(maxsize=2)
def _load_tokenizer(model_name: str = EMBEDDING_MODEL_NAME):
    """
    Load and cache the HuggingFace tokenizer for the configured embedding model.
    Falls back to None if offline/unavailable.
    """
    try:
        from transformers import AutoTokenizer

        return AutoTokenizer.from_pretrained(model_name, local_files_only=True)
    except Exception:
        return None


def count_tokens(text: str, model_name: str = EMBEDDING_MODEL_NAME) -> int:
    """
    Count tokens in text using the embedding model's tokenizer.
    Falls back to a fast word-based approximation if the tokenizer is unavailable.
    """
    if not text or not text.strip():
        return 0

    tokenizer = _load_tokenizer(model_name)
    if tokenizer is not None:
        return len(tokenizer.encode(text, add_special_tokens=False))

    # Fallback: ~1.33 tokens per whitespace-delimited word
    return max(1, (len(text.split()) * 4) // 3)


@dataclass
class ChunkingConfig:
    # Token-aware defaults (aligned with all-MiniLM-L6-v2 256-384 token sweet spot)
    target_tokens: int = 250
    max_tokens: int = 350
    overlap_tokens: int = 35
    use_token_chunking: bool = True

    # Legacy character-based defaults (used when use_token_chunking=False)
    target_chars: int = 1200
    max_chars: int = 1600
    overlap_chars: int = 150

    def __post_init__(self):
        if self.target_tokens <= 0:
            raise ValueError("target_tokens must be positive")
        if self.max_tokens < self.target_tokens:
            raise ValueError("max_tokens must be >= target_tokens")
        if self.overlap_tokens < 0:
            raise ValueError("overlap_tokens cannot be negative")
        if self.overlap_tokens >= self.target_tokens:
            raise ValueError("overlap_tokens must be smaller than target_tokens")

        if self.target_chars <= 0:
            raise ValueError("target_chars must be positive")
        if self.max_chars < self.target_chars:
            raise ValueError("max_chars must be >= target_chars")
        if self.overlap_chars < 0:
            raise ValueError("overlap_chars cannot be negative")
        if self.overlap_chars >= self.target_chars:
            raise ValueError("overlap_chars must be smaller than target_chars")


def split_text(
    text: str,
    max_chars: int,
    overlap_chars: int,
) -> list[str]:
    """
    Split oversized text into character-bounded pieces.
    """
    text = text.strip()
    if not text:
        return []
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if overlap_chars < 0:
        raise ValueError("overlap_chars cannot be negative")
    if overlap_chars >= max_chars:
        raise ValueError("overlap_chars must be smaller than max_chars")
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    start = 0
    text_length = len(text)

    while start < text_length:
        end = min(start + max_chars, text_length)
        if end < text_length:
            sentence_boundaries = [
                text.rfind(". ", start, end),
                text.rfind("? ", start, end),
                text.rfind("! ", start, end),
            ]
            sentence_boundary = max(sentence_boundaries)
            if sentence_boundary > start:
                end = sentence_boundary + 1
            else:
                whitespace_boundary = text.rfind(" ", start, end)
                if whitespace_boundary > start:
                    end = whitespace_boundary

        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= text_length:
            break

        next_start = end - overlap_chars
        if next_start <= start:
            next_start = end
        start = next_start

    return chunks


def split_text_by_tokens(
    text: str,
    max_tokens: int,
    overlap_tokens: int,
) -> list[str]:
    """
    Split oversized text into token-bounded pieces, preferring sentence boundaries
    and falling back to word boundaries.
    """
    text = text.strip()
    if not text:
        return []
    if count_tokens(text) <= max_tokens:
        return [text]

    # Split into sentences first
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    units: list[str] = []
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if count_tokens(sent) <= max_tokens:
            units.append(sent)
        else:
            # Split oversized sentence by words
            words = sent.split()
            current_words: list[str] = []
            for word in words:
                candidate = " ".join(current_words + [word])
                if current_words and count_tokens(candidate) > max_tokens:
                    units.append(" ".join(current_words))
                    current_words = [word]
                else:
                    current_words.append(word)
            if current_words:
                units.append(" ".join(current_words))

    chunks: list[str] = []
    current_units: list[str] = []

    for unit in units:
        candidate = " ".join(current_units + [unit])
        if current_units and count_tokens(candidate) > max_tokens:
            chunks.append(" ".join(current_units))
            # Build overlap from trailing units
            overlap_units: list[str] = []
            for prev_unit in reversed(current_units):
                test_overlap = " ".join([prev_unit] + overlap_units)
                if count_tokens(test_overlap) <= overlap_tokens:
                    overlap_units.insert(0, prev_unit)
                else:
                    break
            current_units = overlap_units + [unit]
        else:
            current_units.append(unit)

    if current_units:
        chunks.append(" ".join(current_units))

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
        source_block_indices=sorted(set(source_block_indices)),
        page_numbers=sorted(set(page_numbers)),
        content_types=list(dict.fromkeys(content_types)),
    )


def _extract_table_header_and_rows(rows: list[str]) -> tuple[list[str], list[str]]:
    """
    Detect if a table has a Markdown header + separator (e.g. |---|---|)
    or a plain-text header row, and return (header_lines, data_rows).
    """
    if len(rows) >= 2 and "|" in rows[0] and re.match(r"^\|?[\s\-:|]+\|?$", rows[1]):
        return rows[:2], rows[2:]
    if len(rows) >= 2:
        return rows[:1], rows[1:]
    return [], rows


def split_table(
    text: str,
    max_limit: int,
    use_tokens: bool = True,
) -> list[str]:
    """
    Split a table by rows while preserving its header row(s) on every chunk.
    """
    if max_limit <= 0:
        raise ValueError("max_limit must be positive")

    rows = [row.strip() for row in text.splitlines() if row.strip()]
    if not rows:
        return []

    measure = count_tokens if use_tokens else len
    if measure(text) <= max_limit:
        return ["\n".join(rows)]

    header_lines, data_rows = _extract_table_header_and_rows(rows)
    header_text = "\n".join(header_lines)
    header_size = measure(header_text) if header_lines else 0

    # If header alone exceeds max_limit, fall back to simple row splitting
    if header_lines and header_size >= max_limit:
        header_lines = []
        data_rows = rows
        header_text = ""

    chunks: list[str] = []
    current_rows: list[str] = list(header_lines)

    for row in data_rows:
        candidate = "\n".join(current_rows + [row])
        if len(current_rows) > len(header_lines) and measure(candidate) > max_limit:
            chunks.append("\n".join(current_rows))
            current_rows = list(header_lines) + [row]
        else:
            current_rows.append(row)

    if current_rows and (len(current_rows) > len(header_lines) or not chunks):
        chunks.append("\n".join(current_rows))

    return chunks


def chunk_document(
    document: ParsedDocument,
    config: Optional[ChunkingConfig] = None,
) -> ChunkedDocument:
    """
    Convert a parsed document into token-bounded (or character-bounded) chunks.

    - Normal paragraphs are buffered toward target_tokens (or target_chars).
    - Oversized paragraphs are split at sentence/word boundaries with overlap.
    - Tables are chunked separately by row, preserving header rows on every split.
    """
    config = config or ChunkingConfig()
    use_tokens = config.use_token_chunking

    target_limit = config.target_tokens if use_tokens else config.target_chars
    max_limit = config.max_tokens if use_tokens else config.max_chars
    overlap_limit = config.overlap_tokens if use_tokens else config.overlap_chars
    measure = count_tokens if use_tokens else len

    output = ChunkedDocument(
        document_name=document.document_name,
        document_type=document.document_type,
        metadata={
            **document.metadata,
            "chunking_mode": "token" if use_tokens else "char",
            "target_tokens": config.target_tokens,
            "max_tokens": config.max_tokens,
            "overlap_tokens": config.overlap_tokens,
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
    ) -> None:
        nonlocal next_chunk_id
        combined_text = "\n\n".join(
            part.strip() for part in text_parts if part.strip()
        ).strip()

        if not combined_text:
            return

        chunk = create_chunk(
            chunk_id=next_chunk_id,
            chunk_index=len(output.chunks),
            text=combined_text,
            section_path=section_path,
            source_block_indices=block_indices,
            page_numbers=page_numbers,
            content_types=content_types,
        )
        output.chunks.append(chunk)
        next_chunk_id += 1

    def process_section(section: ParsedSection, parent_path: list[str]) -> None:
        section_path = parent_path.copy()
        if section.title:
            section_path.append(section.title)

        text_parts: list[str] = []
        block_indices: list[int] = []
        page_numbers: list[int] = []
        content_types: list[str] = []

        def flush() -> None:
            nonlocal text_parts, block_indices, page_numbers, content_types
            if not text_parts:
                return
            emit_chunk(
                text_parts=text_parts,
                block_indices=block_indices,
                page_numbers=page_numbers,
                content_types=content_types,
                section_path=section_path,
            )
            text_parts = []
            block_indices = []
            page_numbers = []
            content_types = []

        def add_metadata(item: ParsedContentItem) -> None:
            if item.source_block_index is not None:
                block_indices.append(item.source_block_index)
            if item.page_number is not None:
                page_numbers.append(item.page_number)
            content_types.append(item.content_type)

        for item in section.content:
            if item.content_type == "section" and item.section is not None:
                flush()
                process_section(item.section, section_path)
                continue

            text = (item.text or "").strip()
            if not text:
                continue

            # Tables are chunked separately with header preservation.
            if item.content_type == "table":
                flush()
                table_pieces = split_table(
                    text,
                    max_limit=max_limit,
                    use_tokens=use_tokens,
                )
                for piece in table_pieces:
                    emit_chunk(
                        text_parts=[piece],
                        block_indices=[item.source_block_index]
                        if item.source_block_index is not None
                        else [],
                        page_numbers=[item.page_number]
                        if item.page_number is not None
                        else [],
                        content_types=["table"],
                        section_path=section_path,
                    )
                continue

            # Oversized paragraphs are split separately.
            if measure(text) > max_limit:
                flush()
                if use_tokens:
                    paragraph_pieces = split_text_by_tokens(
                        text,
                        max_tokens=max_limit,
                        overlap_tokens=overlap_limit,
                    )
                else:
                    paragraph_pieces = split_text(
                        text,
                        max_chars=max_limit,
                        overlap_chars=overlap_limit,
                    )

                for piece in paragraph_pieces:
                    emit_chunk(
                        text_parts=[piece],
                        block_indices=[item.source_block_index]
                        if item.source_block_index is not None
                        else [],
                        page_numbers=[item.page_number]
                        if item.page_number is not None
                        else [],
                        content_types=[item.content_type],
                        section_path=section_path,
                    )
                continue

            # Flush before exceeding target_limit.
            candidate_text = "\n\n".join(text_parts + [text])
            if text_parts and measure(candidate_text) > target_limit:
                flush()

            text_parts.append(text)
            add_metadata(item)

        flush()

    for section in document.sections:
        process_section(section, [])

    chunk_lengths = [len(chunk.text) for chunk in output.chunks]
    chunk_tokens = [count_tokens(chunk.text) for chunk in output.chunks]

    output.metadata.update({
        "chunk_count": len(output.chunks),
        "average_chunk_chars": round(sum(chunk_lengths) / len(chunk_lengths)) if chunk_lengths else 0,
        "largest_chunk_chars": max(chunk_lengths, default=0),
        "average_chunk_tokens": round(sum(chunk_tokens) / len(chunk_tokens)) if chunk_tokens else 0,
        "largest_chunk_tokens": max(chunk_tokens, default=0),
    })

    return output
