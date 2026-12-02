"""
Recursive Reduce
================
Recursively combines intermediate Map summaries until their total token count
fits within `max_final_context_tokens`, with strict depth and progress guards.
"""

from app.schemas.summarization import (
    IntermediateMapSummary,
    ReductionResult,
    SummaryBatch,
    SummaryConfig,
)
from app.services.documents.chunking import count_tokens
from app.services.summarization.summary_map import map_summarize_batches


def _pack_summaries_into_batches(
    summaries: list[str],
    max_input_tokens: int,
    prompt_overhead_tokens: int = 250,
) -> list[SummaryBatch]:
    """Pack intermediate summary strings into token-bounded SummaryBatch objects."""
    budget = max_input_tokens - prompt_overhead_tokens
    if budget <= 100:
        raise ValueError(
            "max_reduce_input_tokens must exceed prompt_overhead_tokens by at least 100 tokens."
        )

    batches: list[SummaryBatch] = []
    current_parts: list[str] = []
    current_tokens = 0

    def _flush() -> None:
        nonlocal current_parts, current_tokens
        if not current_parts:
            return
        text = "\n\n".join(current_parts)
        batches.append(
            SummaryBatch(
                batch_index=len(batches),
                text=text,
                token_count=count_tokens(text) + prompt_overhead_tokens,
                chunk_indices=[],
            )
        )
        current_parts = []
        current_tokens = 0

    for summary in summaries:
        s_tokens = count_tokens(summary)
        if current_parts and (current_tokens + s_tokens + 2) > budget:
            _flush()
        current_parts.append(summary)
        current_tokens += s_tokens + (2 if len(current_parts) > 1 else 0)

    _flush()
    return batches


def reduce_summaries(
    map_summaries: list[IntermediateMapSummary],
    config: SummaryConfig | None = None,
    model_name: str | None = None,
    final_prompt_overhead_tokens: int = 350,
) -> ReductionResult:
    """
    Recursively reduce intermediate Map summaries until they fit within
    `config.max_final_context_tokens - final_prompt_overhead_tokens`.

    Raises:
        ValueError: If `map_summaries` is empty.
        RuntimeError: If `max_reduce_depth` is exceeded or token count stops decreasing.
    """
    if not map_summaries:
        raise ValueError("Cannot reduce an empty list of map summaries.")

    cfg = config or SummaryConfig()
    final_budget = cfg.max_final_context_tokens - final_prompt_overhead_tokens
    if final_budget <= 100:
        raise ValueError("max_final_context_tokens is too small for final synthesis.")

    current_texts = [s.summary_text.strip() for s in map_summaries if s.summary_text.strip()]
    depth = 0
    rounds_executed = 0

    while True:
        combined_text = "\n\n".join(current_texts)
        total_tokens = count_tokens(combined_text)

        if total_tokens <= final_budget:
            return ReductionResult(
                reduced_text=combined_text,
                token_count=total_tokens,
                reduce_depth=depth,
                rounds_executed=rounds_executed,
            )

        if depth >= cfg.max_reduce_depth:
            raise RuntimeError(
                f"Recursive reduce exceeded max_reduce_depth ({cfg.max_reduce_depth}) "
                f"with {total_tokens} tokens remaining (budget: {final_budget})."
            )

        batches = _pack_summaries_into_batches(
            current_texts,
            max_input_tokens=cfg.max_reduce_input_tokens,
        )
        reduced_items = map_summarize_batches(
            batches,
            config=cfg,
            model_name=model_name,
        )

        next_texts = [item.summary_text.strip() for item in reduced_items if item.summary_text.strip()]
        next_total_tokens = count_tokens("\n\n".join(next_texts))

        if next_total_tokens >= total_tokens:
            raise RuntimeError(
                f"Recursive reduce made no progress at depth {depth + 1}: "
                f"{total_tokens} tokens -> {next_total_tokens} tokens."
            )

        current_texts = next_texts
        depth += 1
        rounds_executed += 1
