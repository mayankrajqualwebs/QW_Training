
from app.services.documents.context_builder import (
    build_rag_context,
)


def main():
    sample_results = [
        {
            "document_name": "sampleTS.docx",
            "chunk_id": "chunk_1",
            "chunk_index": 0,
            "text": (
                "Text extraction identifies content "
                "from digital documents."
            ),
            "page_numbers": [1],
            "similarity": 0.82,
        },
        {
            "document_name": "sampleTS.docx",
            "chunk_id": "chunk_2",
            "chunk_index": 1,
            "text": (
                "OCR recognizes text from scanned "
                "document images."
            ),
            "page_numbers": [2],
            "similarity": 0.76,
        },
    ]

    result = build_rag_context(
        sample_results,
        max_context_chars=12000,
    )

    print("Stage 14: RAG Context Construction")
    print("\nContext:")
    print(result["context"])

    print("\nSources:")
    for source in result["sources"]:
        print(source)

    print("\nContext characters:")
    print(result["context_chars"])

    print("Chunks used:", result["used_chunks"])

    assert result["used_chunks"] == 2
    assert len(result["sources"]) == 2
    assert "[S1]" in result["context"]
    assert "[S2]" in result["context"]
    assert result["context_chars"] <= 12000

    print("\nAll context builder tests passed!")


if __name__ == "__main__":
    main()
