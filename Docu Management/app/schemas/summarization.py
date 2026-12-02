"""
Summary Schemas and Configuration
=================================
Centralized configuration and internal data structures for the
Map-Reduce Document Summarization pipeline.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class SummaryConfig:
    """Centralized configuration for Map-Reduce summarization."""

    map_batch_input_tokens: int = 10000
    map_output_target_chars: int = 1200
    parallel_workers: int = 8
    max_reduce_depth: int = 5
    max_reduce_input_tokens: int = 10000
    max_final_context_tokens: int = 10000
    final_output_tokens: int = 1500
    retry_attempts: int = 3
    request_timeout_ms: int = 30000
    cache_enabled: bool = True
    prompt_version: str = "1.0.0"

    def __post_init__(self) -> None:
        if self.map_batch_input_tokens <= 0:
            raise ValueError("map_batch_input_tokens must be positive")
        if self.parallel_workers <= 0:
            raise ValueError("parallel_workers must be positive")
        if self.max_reduce_depth < 1:
            raise ValueError("max_reduce_depth must be at least 1")
        if self.final_output_tokens <= 0:
            raise ValueError("final_output_tokens must be positive")
        if self.retry_attempts < 1:
            raise ValueError("retry_attempts must be at least 1")


@dataclass
class SummaryRequest:
    document_id: str
    organization_id: str
    project_id: str
    summary_type: str = "full_document"
    document_version: str = "1"
    model_name: str | None = None
    force_refresh: bool = False


@dataclass
class SummaryChunk:
    chunk_index: int
    text: str
    section_path: list[str] = field(default_factory=list)
    page_numbers: list[int] = field(default_factory=list)
    content_types: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SummaryBatch:
    batch_index: int
    text: str
    token_count: int
    chunk_indices: list[int] = field(default_factory=list)


@dataclass
class IntermediateMapSummary:
    batch_index: int
    summary_text: str
    token_count: int
    model_name: str


@dataclass
class ReductionResult:
    reduced_text: str
    token_count: int
    reduce_depth: int
    rounds_executed: int


@dataclass
class FinalDocumentSummary:
    document_id: str
    summary: str
    summary_type: str = "full_document"
    cached: bool = False
    model: str = ""
    source_chunks: int = 0
    reduce_depth: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SummaryCacheRecord:
    id: str
    organization_id: str
    project_id: str
    document_id: str
    summary_type: str
    summary_text: str
    model_name: str
    document_version: str
    content_hash: str
    prompt_version: str
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None
