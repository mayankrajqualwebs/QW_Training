
from app.services.documents.schemas import (
    ParsedContentItem,
    ParsedDocument,
    ParsedSection,
)

from app.services.documents.chunking import (
    chunk_document,
    ChunkingConfig,
)

from app.services.documents.enrichment import (
    enrich_document_metadata,
)

from app.services.documents.embedding import (
    embed_enriched_document,
    EmbeddingConfig,
)


def main():
    # --------------------------------------------------
    # Test input: create a small ParsedDocument
    # --------------------------------------------------

    parsed_document = ParsedDocument(
        document_name="embedding_test.docx",
        document_type="DOCX",
        sections=[
            ParsedSection(
                section_id=1,
                title="Introduction",
                heading_level=1,
                content=[
                    ParsedContentItem(
                        content_type="paragraph",
                        text=(
                            "Document processing converts raw files "
                            "into structured and searchable content. "
                            "Text extraction identifies the content, "
                            "cleaning removes unwanted characters, "
                            "and chunking divides the text into "
                            "manageable sections."
                        ),
                        source_block_index=0,
                    ),
                    ParsedContentItem(
                        content_type="paragraph",
                        text=(
                            "Embeddings represent text as numerical "
                            "vectors. These vectors help a retrieval "
                            "system identify chunks with similar "
                            "semantic meaning, even when their "
                            "wording is different."
                        ),
                        source_block_index=1,
                    ),
                ],
            )
        ],
    )

    # --------------------------------------------------
    # Stage 8: Chunking
    # --------------------------------------------------

    chunked_document = chunk_document(
        parsed_document,
        ChunkingConfig(
            target_chars=1200,
            max_chars=1600,
            overlap_chars=150,
        ),
    )

    print("Stage 8: Chunking")
    print("Chunks:", len(chunked_document.chunks))

    # --------------------------------------------------
    # Stage 9: Metadata enrichment
    # --------------------------------------------------

    enriched_document = enrich_document_metadata(
        chunked_document
    )

    print("\nStage 9: Enrichment")
    print("Enriched chunks:", len(enriched_document.chunks))
    print("Document ID:", enriched_document.document_id)

    # --------------------------------------------------
    # Stage 10: Embeddings
    # --------------------------------------------------

    embedded_document = embed_enriched_document(
        enriched_document,
        EmbeddingConfig(
            batch_size=32,
            normalize_embeddings=True,
        ),
    )

    print("\nStage 10: Embeddings")
    print("Document:", embedded_document.document_name)
    print("Embedded chunks:", len(embedded_document.chunks))

        # Stage 11: Vector Storage
    from app.services.documents.storage import (
        store_embedded_document,
    )

    stored_count = store_embedded_document(
        embedded_document
    )

    print("\nStage 11: Vector Storage")
    print(f"Stored chunks: {stored_count}")

    assert stored_count == len(
        embedded_document.chunks
    )

    print("All storage tests passed!")
    
    # --------------------------------------------------
    # Validation
    # --------------------------------------------------

    assert len(embedded_document.chunks) == len(
        enriched_document.chunks
    )

    first_chunk = embedded_document.chunks[0]

    assert first_chunk.embedding
    assert len(first_chunk.embedding) == 384
    assert first_chunk.document_id == enriched_document.document_id
    assert first_chunk.text == enriched_document.chunks[0].text

    print("\nFirst embedded chunk")
    print("Chunk ID:", first_chunk.chunk_id)
    print("Chunk index:", first_chunk.chunk_index)
    print("Text length:", len(first_chunk.text))
    print("Embedding dimension:", len(first_chunk.embedding))
    print("Embedding model:", first_chunk.embedding_model)

    print("\nEmbedding report:")
    print(embedded_document.metadata["embedding_report"])

    print("\nAll embedding tests passed!")


    from app.services.documents.search import (
        search_similar_chunks,
    )

    # Use the actual text of the stored chunk
    # as a reliable initial retrieval test.
    query = embedded_document.chunks[0].text

    results = search_similar_chunks(
        query=query,
        top_k=3,
        document_id=embedded_document.document_id,
    )

    print("\nStage 12: Semantic Search")
    print(f"Query: {query[:100]}...")
    print(f"Results found: {len(results)}")

    for result in results:
        print("\n--- Search Result ---")
        print(f"Document: {result['document_name']}")
        print(f"Chunk ID: {result['chunk_id']}")
        print(f"Chunk index: {result['chunk_index']}")
        print(f"Similarity: {result['similarity']:.4f}")
        print(f"Text: {result['text'][:200]}")

    assert len(results) > 0

    assert (
        str(results[0]["chunk_id"])
        == str(embedded_document.chunks[0].chunk_id)
    )

    print("\nAll semantic search tests passed!")



if __name__ == "__main__":
    main()
