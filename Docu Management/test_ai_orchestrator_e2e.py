"""
Phase 7 Verification: Two-Stage AI Orchestrator End-to-End Tests.

Run with:
    .\\venv\\Scripts\\python.exe test_ai_orchestrator_e2e.py
"""

import logging
import sys
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
load_dotenv(PROJECT_ROOT / ".env")

logging.basicConfig(level=logging.INFO, format="%(name)s | %(levelname)s | %(message)s")

from app.services.ai_orchestrator import finalize_rag_answer, orchestrate_ai_request
from app.services.documents.sufficiency_evaluator import evaluate_context_sufficiency
from app.services.summarization.intent_router import route_intent_with_retrieval


def main():
    print("=" * 70)
    print("PHASE 7 VERIFICATION: Two-Stage AI Orchestrator E2E")
    print("=" * 70)

    doc_id = "cmwryq8hx0001oqzm2u3fjsx1"
    org_id = "cmwnm86ys00061216i3hdjf5e"
    proj_id = "cmwqryj6b00037ft6zt4n23n3"

    # A. Stage 1 Intent Routing
    print("\n1. Testing Stage 1 Intent Routing...")
    r_sum = route_intent_with_retrieval("Summarize this entire document", document_id=doc_id)
    assert r_sum.intent == "document_summary"
    r_rag = route_intent_with_retrieval(
        "What is the Material Circularity Indicator?",
        document_id=doc_id,
        organization_id=org_id,
        project_id=proj_id,
    )
    assert r_rag.intent == "rag" and len(r_rag.initial_chunks) > 0
    print("PASS: Stage 1 Intent Routing verified.")

    # B. Stage 2 Sufficiency Evaluator
    print("\n2. Testing Stage 2 Sufficiency Evaluator...")
    ev_ins = evaluate_context_sufficiency("What is the CEO's personal phone?", [], can_expand=False)
    assert ev_ins.recommended_action == "insufficient_evidence"
    print("PASS: Stage 2 Sufficiency Evaluator verified.")

    # C. End-to-End Orchestration: Summary (reuses cache)
    print("\n3. Testing E2E Orchestrator -> Summary (cacheable)...")
    orch_sum = orchestrate_ai_request(
        question="Summarize this entire document",
        project_id=proj_id,
        organization_id=org_id,
        document_id=doc_id,
    )
    assert orch_sum["response"] is not None
    assert orch_sum["response"].intent == "document_summary"
    orch_sum_2 = orchestrate_ai_request(
        question="Summarize this entire document",
        project_id=proj_id,
        organization_id=org_id,
        document_id=doc_id,
    )
    assert orch_sum_2["response"].cached is True
    print(f"PASS: Summary returned from cache (chunks={orch_sum_2['response'].source_chunks}).")

    # D. End-to-End Orchestration: RAG with citations
    print("\n4. Testing E2E Orchestrator -> RAG + Citations...")
    orch_rag = orchestrate_ai_request(
        question="What is the Material Circularity Indicator?",
        project_id=proj_id,
        organization_id=org_id,
        document_id=doc_id,
    )
    assert orch_rag["rag_context"] is not None
    final_rag = finalize_rag_answer("What is the Material Circularity Indicator?", orch_rag["rag_context"])
    assert final_rag.intent == "rag" and len(final_rag.answer or "") > 0
    assert len(final_rag.sources) > 0
    print(f"PASS: RAG answered ({len(final_rag.answer)} chars, {len(final_rag.sources)} sources).")

    # E. Tenant Isolation
    print("\n5. Testing Tenant Isolation...")
    orch_wrong_org = orchestrate_ai_request(
        question="What is the Material Circularity Indicator?",
        project_id=proj_id,
        organization_id=str(uuid4()),
        document_id=doc_id,
    )
    assert orch_wrong_org["response"] is not None
    assert orch_wrong_org["response"].metadata.get("insufficient_evidence") is True
    print("PASS: Tenant isolation enforced.")

    print("\n" + "=" * 70)
    print("ALL PHASE 7 TWO-STAGE ORCHESTRATOR TESTS PASSED!")
    print("=" * 70)


if __name__ == "__main__":
    main()
