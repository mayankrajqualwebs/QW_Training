
from uuid import uuid4

from app.services.documents.schemas import (
    ParsedContentItem,
    ParsedDocument,
    ParsedSection,
)
from app.services.documents.chunking import chunk_document
from app.services.documents.enrichment import (
    enrich_document_metadata,
)
from app.services.documents.embedding import (
    embed_enriched_document,
    EmbeddingConfig,
)
from app.services.documents.storage import (
    store_embedded_document,
)
from app.services.documents.search import (
    search_similar_chunks,
)


EVALUATION_DOCUMENTS = [
    {
        "name": "eval_extraction.docx",
        "topic": "extraction",
        "text": (
            "Text extraction reads content from PDF and DOCX "
            "files. Scanned PDF pages contain images rather "
            "than selectable text, so optical character "
            "recognition can identify words from those images."
        ),
    },
    {
        "name": "eval_embeddings.docx",
        "topic": "embeddings",
        "text": (
            "Text embeddings represent sentences and documents "
            "as numerical vectors. Semantic search compares "
            "these vectors using similarity measures to find "
            "content that expresses related meaning."
        ),
    },
    {
        "name": "eval_storage.docx",
        "topic": "storage",
        "text": (
            "PostgreSQL stores document records and chunk text. "
            "The pgvector extension stores numerical embeddings "
            "in vector columns and supports similarity queries "
            "for retrieving related document chunks."
        ),
    },
]


EVALUATION_QUERIES = [
    {
        "query": "How can words be read from a scanned PDF?",
        "expected_topic": "extraction",
    },
    {
        "query": "How does the system find text with similar meaning?",
        "expected_topic": "embeddings",
    },
    {
        "query": "Where are the numerical representations saved?",
        "expected_topic": "storage",
    },
]


def build_parsed_document(
    document_name: str,
    text: str,
) -> ParsedDocument:
    content_item = ParsedContentItem(
        content_type="paragraph",
        text=text,
        source_block_index=0,
        page_number=1,
    )

    section = ParsedSection(
        section_id="section_1",
        title="Evaluation Content",
        heading_level=1,
        content=[content_item],
        source_block_index=0,
        page_number=1,
    )

    return ParsedDocument(
        document_name=document_name,
        document_type="docx",
        sections=[section],
        metadata={"evaluation": True},
    )


def prepare_and_store_document(document):
    parsed_document = build_parsed_document(
        document["name"],
        document["text"],
    )

    chunked_document = chunk_document(
        parsed_document
    )

    document_id = str(uuid4())

    enriched_document = enrich_document_metadata(
        chunked_document,
        document_id=document_id,
    )

    embedded_document = embed_enriched_document(
        enriched_document,
        config=EmbeddingConfig(),
    )

    store_embedded_document(embedded_document)

    return document_id


def main():
    print("Stage 13: Retrieval Quality Evaluation")

    evaluation_ids = {}

    # Prepare and store evaluation documents.
    for document in EVALUATION_DOCUMENTS:
        document_id = prepare_and_store_document(
            document
        )

        evaluation_ids[document["topic"]] = document_id

        print(
            f"Stored evaluation document: "
            f"{document['name']}"
        )


    passed = 0

    # Search only across our three evaluation documents.
    allowed_document_ids = list(
        evaluation_ids.values()
    )

    for evaluation in EVALUATION_QUERIES:
        expected_topic = evaluation["expected_topic"]

        expected_document_id = evaluation_ids[
            expected_topic
        ]

        results = search_similar_chunks(
            query=evaluation["query"],
            top_k=3,
            document_ids=allowed_document_ids,
        )

        print("\nQuery:", evaluation["query"])

        if not results:
            print("FAIL: No results returned")
            continue

        print("Ranked results:")

        for rank, result in enumerate(results, start=1):
            print(
                f"{rank}. {result['document_name']} "
                f"| similarity={result['similarity']:.4f}"
            )

        best_result = results[0]

        is_correct = (
            str(best_result["document_id"])
            == str(expected_document_id)
        )

        if is_correct:
            passed += 1
            print("PASS: Expected document ranked first")
        else:
            print("FAIL: Incorrect document ranked first")

    print(
        f"\nTop-1 accuracy: "
        f"{passed}/{len(EVALUATION_QUERIES)} "
        f"({passed / len(EVALUATION_QUERIES) * 100:.1f}%)"
    )

    assert passed == len(EVALUATION_QUERIES), (
        "Retrieval ranking evaluation failed."
    )

    print(
        f"\nEvaluation completed: "
        f"{passed}/{len(EVALUATION_QUERIES)} queries passed"
    )


if __name__ == "__main__":
    main()
