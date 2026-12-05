
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class AnswerStatus(str, Enum):
    ANSWERED = "answered"
    INSUFFICIENT_CONTEXT = "insufficient_context"
    NOT_FOUND = "not_found"


class SourceCitation(BaseModel):
    source_id: str = Field(
        description="Exact source ID from retrieved context, such as S1."
    )

    document_name: str = Field(
        description="Name of the source document."
    )

    page_number: Optional[int] = Field(
        description="Page number if available, otherwise null."
    )

    supporting_text: str = Field(
        description="Text supporting the generated answer."
    )


class AIAnswerResponse(BaseModel):
    status: AnswerStatus = Field(
        description="Whether the answer is supported by context."
    )

    answer: str = Field(
        description="Clear answer based only on retrieved context."
    )

    key_points: list[str] = Field(
        description="Important supporting points."
    )

    citations: list[SourceCitation] = Field(
        description="Supporting document citations."
    )

    limitations: list[str] = Field(
        description="Missing information or limitations."
    )
