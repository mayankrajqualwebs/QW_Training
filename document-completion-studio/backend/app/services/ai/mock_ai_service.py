"""
Development / Test Only Deterministic Mock AI Service
=====================================================
Used ONLY when AI_PROVIDER=mock and ENVIRONMENT != "production".
Returns clearly marked `model="mock-deterministic"` structured outputs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Type

from pydantic import BaseModel


@dataclass
class MockGenerationResult:
    text: str
    model: str
    parsed: Optional[BaseModel]
    is_mock: bool = True


class MockAIService:
    MODEL_NAME = "mock-deterministic"

    def startup(self, api_key: str | None = None) -> None:
        return None

    def shutdown(self) -> None:
        return None

    def generate_structured(
        self,
        *,
        service: str,
        operation: str,
        contents: str,
        response_schema: Type[BaseModel],
        model: Optional[str] = None,
        temperature: float = 0.0,
        system_instruction: Optional[str] = None,
        timeout_ms: int = 25000,
        retry_attempts: int = 1,
        **_: Any,
    ) -> MockGenerationResult:
        parsed = response_schema(
            extracted_values=[],
            ambiguous_fields=[],
            corrections=[],
            unaddressed_field_keys=[],
            message_summary="[MOCK AI] No live Gemini call was made.",
            natural_reply="[MOCK AI] Ready to continue with your next detail.",
        )
        return MockGenerationResult(
            text=parsed.model_dump_json(),
            model=self.MODEL_NAME,
            parsed=parsed,
            is_mock=True,
        )


mock_ai_service = MockAIService()
