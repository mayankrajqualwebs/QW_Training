"""
Studio Local Integration Tests (no external DB, S3, or Gemini required).
"""

import tempfile
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.completion_extraction import GeminiFieldExtractionOutput
from app.services.ai.mock_ai_service import mock_ai_service
from app.services.storage import get_storage_service
from app.services.storage.local_storage import LocalStorageService


def test_local_storage_docx_pdf_and_security():
    with tempfile.TemporaryDirectory() as tmp:
        svc = LocalStorageService(tmp)

        docx_key = svc.build_object_key("contract v1.docx", prefix="templates")
        pdf_key = svc.build_object_key("form.pdf", prefix="generated")
        assert docx_key.startswith("templates/") and " " not in docx_key
        assert pdf_key.startswith("generated/")

        svc.upload_bytes(docx_key, b"PK\x03\x04fake-docx")
        svc.upload_bytes(pdf_key, b"%PDF-1.4fake-pdf")

        assert svc.exists(docx_key) is True
        assert svc.download_bytes(docx_key) == b"PK\x03\x04fake-docx"
        assert svc.download_bytes(pdf_key) == b"%PDF-1.4fake-pdf"

        svc.delete_object(docx_key)
        assert svc.exists(docx_key) is False

        with pytest.raises(FileNotFoundError):
            svc.download_bytes(docx_key)

        for bad_key in ("../escape.txt", "templates/../../secret.env", ""):
            with pytest.raises(ValueError):
                svc.upload_bytes(bad_key, b"bad")


def test_mock_ai_provider_is_explicitly_marked():
    res = mock_ai_service.generate_structured(
        service="completion_field_extraction",
        operation="extract_fields",
        contents="test message",
        response_schema=GeminiFieldExtractionOutput,
    )
    assert res.is_mock is True
    assert res.model == "mock-deterministic"
    assert "[MOCK AI]" in res.parsed.message_summary
    assert "[MOCK AI]" in res.parsed.natural_reply


def test_production_safeguards_reject_local_and_mock():
    with pytest.raises(ValidationError):
        Settings(
            ENVIRONMENT="production",
            DATABASE_URL="postgresql://u:p@localhost:5432/prod",
            JWT_SECRET="prod-secret",
            STORAGE_PROVIDER="local",
            AWS_S3_BUCKET="b",
            AWS_REGION="us-east-1",
            GEMINI_API_KEY="k",
        )

    with pytest.raises(ValidationError):
        Settings(
            ENVIRONMENT="production",
            DATABASE_URL="postgresql://u:p@localhost:5432/prod",
            JWT_SECRET="prod-secret",
            STORAGE_PROVIDER="s3",
            AI_PROVIDER="mock",
            AWS_S3_BUCKET="b",
            AWS_REGION="us-east-1",
            GEMINI_API_KEY="k",
        )

    fake_settings = Settings(
        ENVIRONMENT="production",
        DATABASE_URL="postgresql://u:p@localhost:5432/prod",
        JWT_SECRET="prod-secret",
        STORAGE_PROVIDER="s3",
        AI_PROVIDER="gemini",
        AWS_S3_BUCKET="b",
        AWS_REGION="us-east-1",
        GEMINI_API_KEY="k",
    )
    fake_settings.STORAGE_PROVIDER = "local"
    with patch("app.services.storage.settings", fake_settings):
        with pytest.raises(RuntimeError):
            get_storage_service()
