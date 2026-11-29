
from app.services.documents.extraction import extract_document
from app.services.documents.parsing import parse_document_structure
from app.services.documents.chunking import chunk_document
from app.services.documents.metadata import enrich_document_metadata


document = extract_document("sampleTS.docx")

parsed_document = parse_document_structure(document)

chunked_document = chunk_document(parsed_document)

enriched_document = enrich_document_metadata(
    chunked_document
)

print("Document ID:", enriched_document.document_id)
print("Document name:", enriched_document.document_name)
print("Document type:", enriched_document.document_type)

print(
    "Enriched chunks:",
    len(enriched_document.chunks),
)

print("\nFirst enriched chunk:")
print(enriched_document.chunks[0])
