
from app.services.summarization.intent_router import route_user_intent


TEST_CASES = [
    ("Summary", "document_summary"),
    ("Overview", "document_summary"),
    ("Provide overview", "document_summary"),
    ("Give me a summary", "document_summary"),
    ("Provide a detailed summary", "document_summary"),
    ("Overview of the entire file", "document_summary"),
    ("Summarize this document", "document_summary"),
    ("Summarize the entire file", "document_summary"),
    ("Give me an overview of the entire document", "document_summary"),

    ("Summarize Chapter 4", "rag"),
    ("Explain page 5", "rag"),
    ("Explain the pricing table", "rag"),
    ("What is the reimbursement limit?", "rag"),
    ("Explain the approval process", "rag"),
    ("What does the document say about travel?", "rag"),

    ("Summary", "rag", None),
    ("Overview", "rag", None),
]


passed = 0
failed = 0

for case in TEST_CASES:
    question, expected = case[0], case[1]
    document_id = case[2] if len(case) > 2 else "test-document-id"

    actual = route_user_intent(question, document_id)

    if actual == expected:
        passed += 1
        print(f"PASS | {question!r} -> {actual}")
    else:
        failed += 1
        print(
            f"FAIL | {question!r} "
            f"| Expected: {expected} "
            f"| Actual: {actual}"
        )

print("\n--------------------------------")
print(f"Passed: {passed}")
print(f"Failed: {failed}")
print("--------------------------------")

assert failed == 0, "Intent router tests failed."
