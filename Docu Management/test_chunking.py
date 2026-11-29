
from app.services.documents.extraction import extract_document
from app.services.documents.parsing import parse_document_structure
from app.services.documents.chunking import (
    ChunkingConfig,
    chunk_document,
)

document = extract_document("sampleTS.docx")
parsed_document = parse_document_structure(document)

chunked_document = chunk_document(
    parsed_document,
    config=ChunkingConfig(
        target_chars=1200,
        max_chars=1600,
        overlap_chars=150,
    ),
)

print("Chunk count:", chunked_document.metadata["chunk_count"])
print(
    "Average chunk chars:",
    chunked_document.metadata["average_chunk_chars"],
)
print(
    "Largest chunk chars:",
    chunked_document.metadata["largest_chunk_chars"],
)

# print("\nFirst 3 chunks:")
# for chunk in chunked_document.chunks[:3]:
#     print("\nChunk ID:", chunk.chunk_id)
#     print("Section:", " > ".join(chunk.section_path))
#     print("Source blocks:", chunk.source_block_indices)
#     print("Pages:", chunk.page_numbers)
#     print("Types:", chunk.content_types)
#     print("Characters:", len(chunk.text))
#     print("Text preview:", chunk.text[:300])

for chunk in chunked_document.chunks[:10]:
    print(
        chunk.chunk_id,
        chunk.chunk_index,
        len(chunk.text),
        chunk.content_types,
        chunk.source_block_indices,
    )

from collections import Counter

text_counts = Counter(
    chunk.text for chunk in chunked_document.chunks
)

duplicates = {
    text: count
    for text, count in text_counts.items()
    if count > 1
}

print("Duplicate chunk texts:", len(duplicates))


chunks = chunked_document.chunks

assert all(chunk.text.strip() for chunk in chunks)
assert all(
    len(chunk.text) <= 1600
    for chunk in chunks
)
assert all(
    chunk.section_path
    for chunk in chunks
)
assert [
    chunk.chunk_index for chunk in chunks
] == list(range(len(chunks)))

print("Chunk validation passed.")
