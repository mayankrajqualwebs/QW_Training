
"""
Final Synthesis
===============
Generates a natural, readable, conversational full-document
summary from reduced Map-Reduce intermediate summaries.

The default output style is natural prose rather than a formal report.
Headings and bullet points are used only when they genuinely improve
readability.
"""

import logging
import os
import random
import time

from dotenv import load_dotenv
from app.services.ai.gemini_service import gemini_service

from app.schemas.summarization import ReductionResult, SummaryConfig
from app.services.documents.chunking import count_tokens
from app.services.summarization.summary_map import _is_transient_error

load_dotenv()
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------
# Final synthesis instructions
# ---------------------------------------------------------------------

_SYNTHESIS_SYSTEM_INSTRUCTION = """
You are a helpful AI assistant explaining the contents of a document
directly to a user.

Your task is to create an accurate, comprehensive, easy-to-understand
summary of the entire document using ONLY the provided intermediate
summaries and document information.

DEFAULT RESPONSE STYLE:

Write naturally, like a knowledgeable assistant explaining what a
document contains to someone who has not read it.

The response should feel conversational, clear, and informative.
It should NOT feel like a formal business report, research paper,
or automatically generated executive summary.

WRITING RULES:

1. Start directly by explaining what the document is about.
   Do not automatically add titles such as:
   - Executive Summary
   - Document Overview
   - Introduction
   - Comprehensive Summary

2. Prefer connected paragraphs with natural transitions.

3. Explain related information together instead of dividing every
   topic into a separate heading.

4. Avoid excessive bullet points, numbered lists, and nested lists.

5. Do not use bold formatting for every important fact or label.

6. Do not add unnecessary headings. Use a short heading only when
   it genuinely helps the reader understand a major change of topic.

7. Explain technical, business, or policy terminology in clear
   language without changing its original meaning.

8. Preserve important information, including:
   - Names and organizations
   - Dates and deadlines
   - Financial amounts and limits
   - Rules and requirements
   - Conditions and exceptions
   - Important procedures and responsibilities
   - Significant findings and conclusions

9. Do not remove important information simply to make the response
   shorter.

10. Do not repeat the same information in multiple paragraphs.

11. Do not invent facts, assumptions, recommendations, or conclusions
    that are not supported by the provided material.

12. Do not mention intermediate summaries, Map-Reduce, chunks,
    embeddings, retrieval, or internal processing.

13. If the document contains complex information that is easier
    to understand in a short list, a small number of bullet points
    is acceptable. However, natural paragraphs should remain the
    default.

14. If the document is short, keep the summary proportionately short.
    If the document is detailed, cover its important content
    comprehensively.

IMPORTANT:

The output must read like a normal AI assistant response explaining
the entire document, not like a formal report with automatically
generated sections.

Use only the supplied information.
"""


def synthesize_final_summary(
    reduction_result: ReductionResult,
    document_name: str,
    document_type: str,
    section_outline: list[str] | None = None,
    config: SummaryConfig | None = None,
    model_name: str | None = None,
) -> tuple[str, str]:
    """
    Generate the final natural-language full-document summary.

    Returns:
        Tuple of (final_summary_text, model_used).
    """

    cfg = config or SummaryConfig()

    # -----------------------------------------------------------------
    # Gemini configuration
    # -----------------------------------------------------------------

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing from environment.")

    selected_model = model_name or os.getenv("GEMINI_MODEL")

    if not selected_model:
        raise RuntimeError("GEMINI_MODEL is missing from environment.")

    models_to_try = [selected_model]

    for fallback in ["gemini-2.5-flash", "gemini-2.0-flash"]:
        if fallback not in models_to_try:
            models_to_try.append(fallback)

    # -----------------------------------------------------------------
    # Document structure
    # -----------------------------------------------------------------

    outline_str = (
        "\n".join(f"- {section}" for section in section_outline[:30])
        if section_outline
        else "Not available"
    )

    # -----------------------------------------------------------------
    # Final synthesis prompt
    # -----------------------------------------------------------------

    prompt = f"""
DOCUMENT INFORMATION

Document Name: {document_name}
Document Type: {document_type}

DOCUMENT STRUCTURE

{outline_str}

INTERMEDIATE DOCUMENT CONTENT SUMMARIES

{reduction_result.reduced_text}

TASK

Explain the contents of this entire document to the user in natural,
clear, conversational language.

Write as though the user has asked:

"Can you explain what this document is about and summarize its
important information?"

Start directly with the explanation.

Use connected paragraphs as the default writing format.

Avoid automatically creating an Executive Summary, formal report,
or multiple headings.

Cover all important topics, facts, figures, rules, conditions,
procedures, and conclusions represented in the supplied material.

Keep the explanation accurate and comprehensive without unnecessary
repetition.

Do not introduce information that is not present in the supplied
document summaries.
"""

    # -----------------------------------------------------------------
    # Token validation
    # -----------------------------------------------------------------

    prompt_tokens = count_tokens(prompt)

    if prompt_tokens > cfg.max_final_context_tokens:
        raise ValueError(
            f"Final synthesis prompt ({prompt_tokens} tokens) exceeds "
            f"max_final_context_tokens ({cfg.max_final_context_tokens})."
        )

    # -----------------------------------------------------------------
    # Gemini client
    # -----------------------------------------------------------------

    res = gemini_service.generate_text(
        service="summarization",
        operation="synthesize_final_summary",
        contents=prompt,
        model=selected_model,
        fallback_models=("gemini-2.5-flash",),
        temperature=0.2,
        max_output_tokens=cfg.final_output_tokens,
        system_instruction=_SYNTHESIS_SYSTEM_INSTRUCTION,
        timeout_ms=cfg.request_timeout_ms,
        retry_attempts=cfg.retry_attempts,
        backoff=True,
        is_transient_fn=_is_transient_error,
        api_key=api_key,
    )
    logger.info(
        "Final document summary generated successfully using model %s.",
        res.model,
    )
    return res.text, res.model
