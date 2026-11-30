
from app.services.documents.answer_generation import (
    generate_grounded_answer,
)


rag_context = {
    "context": """
[S1] Document: sampleTS.docx | Chunk: 0 | Pages: [1]
Text extraction identifies content from digital documents.

[S2] Document: sampleTS.docx | Chunk: 1 | Pages: [2]
OCR recognizes text from scanned document images.
""",
    "sources": [
        {
            "source_id": "S1",
            "document_name": "sampleTS.docx",
            "chunk_index": 0,
            "page_numbers": [1],
            "similarity": 0.82,
            "truncated": False,
        },
        {
            "source_id": "S2",
            "document_name": "sampleTS.docx",
            "chunk_index": 1,
            "page_numbers": [2],
            "similarity": 0.76,
            "truncated": False,
        },
    ],
    "used_chunks": 2,
    "context_chars": 255,
}


question = (
    "What is the difference between text extraction "
    "and OCR?"
)

result = generate_grounded_answer(
    question=question,
    rag_context=rag_context,
)

print("\nStage 15: Grounded Answer Generation")
print("\nQuestion:")
print(question)

print("\nAnswer:")
print(result["answer"])

print("\nSources:")
for source in result["sources"]:
    print(source)

print("\nModel:")
print(result["model"])
