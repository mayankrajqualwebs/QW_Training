"""Tests for conversational PDF editing foundation (intent, dry-run, proposal, API)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import fitz
import pytest

from app.core.dependencies import get_current_user
from app.integrations.pdf_modifier import PDFModifierAdapter
from app.main import app
from app.repositories.edit_plan_repository import EditPlanRepository
from app.schemas.ai import ParsedEditInstruction, ReplacementPair
from app.services.document_edit_proposal_service import DocumentEditProposalService
from app.services.exceptions import ForbiddenError
from app.services.summarization.intent_router import (
    _classify_intent_deterministically,
    route_intent_with_retrieval,
    route_user_intent,
)


def _create_pdf(path: Path, pages_text: list[str]) -> Path:
    doc = fitz.open()
    for text in pages_text:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=12)
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def restore_current_user_override():
    had_override = get_current_user in app.dependency_overrides
    prev = app.dependency_overrides.get(get_current_user)
    try:
        yield
    finally:
        if had_override:
            app.dependency_overrides[get_current_user] = prev
        else:
            app.dependency_overrides.pop(get_current_user, None)


# ---------------------------------------------------------------------
# 1. Intent Routing Tests
# ---------------------------------------------------------------------


def test_intent_router_detects_edit_and_preserves_rag_and_summary():
    assert route_user_intent("Replace the author placeholder with my name.", "doc-1") == "document_edit"
    assert (
        route_user_intent("Replace [Author Name 1] with Jane Doe on page 1.", "doc-1")
        == "document_edit"
    )
    assert route_user_intent("Change Acme Corp to Globex Inc in this file", None) == "document_edit"

    # Questions about editing or content must stay RAG
    assert route_user_intent("What does the author section contain?", "doc-1") == "rag"
    assert route_user_intent("How do I replace text in a document?", "doc-1") == "rag"
    assert route_user_intent("Explain what is on page 1", "doc-1") == "rag"

    # Whole-document summaries stay document_summary
    assert route_user_intent("Summarize the document.", "doc-1") == "document_summary"
    assert route_user_intent("What information does this file contain?", "doc-1") == "document_summary"

    # Route without document_id still recognizes edit intent cleanly
    res = route_intent_with_retrieval("Replace [Author Name 1] with Jane Doe", document_id=None)
    assert res.intent == "document_edit"
    assert res.decision_source == "explicit_document_edit"

    intent, source, _ = _classify_intent_deterministically("Replace Foo with Bar")
    assert intent == "document_edit"
    assert source == "explicit_document_edit"


# ---------------------------------------------------------------------
# 2. Structured Proposal Validation Tests
# ---------------------------------------------------------------------


def test_structured_instruction_validation():
    parsed_dup = ParsedEditInstruction(
        replacements=[
            ReplacementPair(old_text="Foo", new_text="Bar"),
            ReplacementPair(old_text="Foo", new_text="Baz"),
        ]
    )
    _, _, err = DocumentEditProposalService._build_validated_replacements(parsed_dup)
    assert err and "Duplicate target text" in err

    parsed_bad_pages = ParsedEditInstruction(
        replacements=[ReplacementPair(old_text="Foo", new_text="Bar")],
        page_start=3,
        page_end=1,
    )
    _, _, err_pages = DocumentEditProposalService._build_validated_replacements(parsed_bad_pages)
    assert err_pages and "start <= end" in err_pages

    parsed_multi = ParsedEditInstruction(
        replacements=[
            ReplacementPair(old_text="Foo", new_text="Bar"),
            ReplacementPair(old_text="Alpha", new_text="Beta"),
        ],
        page_start=1,
        page_end=2,
    )
    replacements, pages, err_ok = DocumentEditProposalService._build_validated_replacements(parsed_multi)
    assert err_ok is None
    assert replacements == {"Foo": "Bar", "Alpha": "Beta"}
    assert pages == (1, 2)


# ---------------------------------------------------------------------
# 3. Actual PDFModifier Dry-Run Tests (No S3 / No DB writes)
# ---------------------------------------------------------------------


def test_dry_run_exact_match_multi_replacement_and_temp_cleanup(tmp_path: Path, monkeypatch):
    pdf_path = _create_pdf(
        tmp_path / "sample.pdf",
        ["Hello [Author Name 1] on page 1", "Second page with OldCompany"],
    )
    created_temp_dirs: list[Path] = []
    real_tempdir_cls = __import__("tempfile").TemporaryDirectory

    class TrackingTempDir(real_tempdir_cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created_temp_dirs.append(Path(self.name))

    monkeypatch.setattr("app.integrations.pdf_modifier.adapter.tempfile.TemporaryDirectory", TrackingTempDir)

    adapter = PDFModifierAdapter()
    dry_run = adapter.dry_run_replace_text(
        input_path=pdf_path,
        replacements={
            "[Author Name 1]": "Mayankraj Panwar",
            "OldCompany": "NewCompany",
        },
    )
    assert dry_run.valid is True
    assert dry_run.replacements_made == 2
    assert dry_run.pages_modified_count == 2
    assert dry_run.affected_pages == [1, 2]
    assert len(created_temp_dirs) == 1
    assert not created_temp_dirs[0].exists()


def test_dry_run_zero_match_returns_zero_without_errors(tmp_path: Path):
    pdf_path = _create_pdf(tmp_path / "sample.pdf", ["Nothing relevant here"])
    adapter = PDFModifierAdapter()

    dry_run = adapter.dry_run_replace_text(
        input_path=pdf_path,
        replacements={"NonExistentPhrase": "Replacement"},
    )
    assert dry_run.replacements_made == 0
    assert dry_run.pages_modified_count == 0
    assert dry_run.affected_pages == []


# ---------------------------------------------------------------------
# 4. Document Resolution, Access Control & Plan Persistence Tests
# ---------------------------------------------------------------------


def _make_proposal_service(sample_pdf: Path):
    file_service = MagicMock()
    file_repo = MagicMock()
    edit_plan_repo = MagicMock()
    storage_service = MagicMock()

    async def fake_download(object_key: str, destination_path: str) -> None:
        Path(destination_path).write_bytes(sample_pdf.read_bytes())

    storage_service.download_file_to_path = AsyncMock(side_effect=fake_download)
    storage_service.upload_file_content = AsyncMock()
    storage_service.delete_file = AsyncMock()
    file_repo.update_file_with_version = AsyncMock()

    svc = DocumentEditProposalService(
        file_service=file_service,
        file_repo=file_repo,
        edit_plan_repo=edit_plan_repo,
        storage_service=storage_service,
        adapter=PDFModifierAdapter(),
    )
    return svc, file_service, file_repo, edit_plan_repo, storage_service


@pytest.mark.asyncio
async def test_proposal_service_explicit_doc_creates_plan_without_s3_or_version_writes(
    tmp_path: Path, monkeypatch
):
    sample_pdf = _create_pdf(tmp_path / "paper.pdf", ["Title by [Author Name 1]"])
    svc, file_service, file_repo, edit_plan_repo, storage_service = _make_proposal_service(
        sample_pdf
    )

    user = SimpleNamespace(id="user-1")
    project = SimpleNamespace(id="proj-1", organizationId="org-1")
    file_model = SimpleNamespace(
        id="file-1",
        projectId="proj-1",
        name="research_paper.pdf",
        originalName="research_paper.pdf",
        status="UPLOADED",
        contentType="application/pdf",
        objectKey="organizations/org-1/projects/proj-1/files/file-1/original.pdf",
        currentVersion=3,
    )
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(project, SimpleNamespace(role="OWNER"))
    )
    file_service._check_upload_permission = MagicMock()
    file_service._get_file_and_check_access = AsyncMock(return_value=file_model)

    monkeypatch.setattr(
        svc,
        "_parse_edit_instruction_with_gemini",
        lambda q, name: (
            ParsedEditInstruction(
                replacements=[ReplacementPair(old_text="[Author Name 1]", new_text="Mayankraj Panwar")]
            ),
            "gemini-2.5-flash",
        ),
    )
    edit_plan_repo.create_plan = AsyncMock(return_value=SimpleNamespace(id="plan-123"))

    response = await svc.create_edit_proposal(
        question="Replace [Author Name 1] with Mayankraj Panwar",
        project_id="proj-1",
        user=user,
        document_id="file-1",
    )

    assert response.intent == "document_edit"
    assert response.proposed_edit is not None
    assert response.proposed_edit.plan_id == "plan-123"
    assert response.proposed_edit.file_id == "file-1"
    assert response.proposed_edit.document_name == "research_paper.pdf"
    assert response.proposed_edit.source_version == 3
    assert response.proposed_edit.expected_replacements == 1
    assert response.proposed_edit.affected_pages == [1]
    assert response.proposed_edit.status == "PENDING"
    assert response.proposed_edit.expires_at > datetime.now(timezone.utc)

    # Confirm Plan binding & NO S3 or FileVersion writes
    plan_kwargs = edit_plan_repo.create_plan.await_args.kwargs
    assert plan_kwargs["user_id"] == "user-1"
    assert plan_kwargs["organization_id"] == "org-1"
    assert plan_kwargs["project_id"] == "proj-1"
    assert plan_kwargs["file_id"] == "file-1"
    assert plan_kwargs["source_version"] == 3
    storage_service.upload_file_content.assert_not_awaited()
    storage_service.delete_file.assert_not_awaited()
    file_repo.update_file_with_version.assert_not_awaited()
    assert "original.pdf" not in response.model_dump_json()


@pytest.mark.asyncio
async def test_proposal_service_zero_match_does_not_create_plan(tmp_path: Path, monkeypatch):
    sample_pdf = _create_pdf(tmp_path / "paper.pdf", ["Some completely different text"])
    svc, file_service, _, edit_plan_repo, storage_service = _make_proposal_service(sample_pdf)

    user = SimpleNamespace(id="user-1")
    project = SimpleNamespace(id="proj-1", organizationId="org-1")
    file_model = SimpleNamespace(
        id="file-1",
        projectId="proj-1",
        name="paper.pdf",
        status="UPLOADED",
        contentType="application/pdf",
        objectKey="k",
        currentVersion=1,
    )
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(project, SimpleNamespace(role="DEVELOPER"))
    )
    file_service._check_upload_permission = MagicMock()
    file_service._get_file_and_check_access = AsyncMock(return_value=file_model)
    monkeypatch.setattr(
        svc,
        "_parse_edit_instruction_with_gemini",
        lambda q, name: (
            ParsedEditInstruction(
                replacements=[ReplacementPair(old_text="Missing", new_text="New")]
            ),
            "gemini-2.5-flash",
        ),
    )
    edit_plan_repo.create_plan = AsyncMock()

    response = await svc.create_edit_proposal(
        question="Replace Missing with New",
        project_id="proj-1",
        user=user,
        document_id="file-1",
    )

    assert response.intent == "document_edit"
    assert response.proposed_edit is None
    assert "No matching text was found" in (response.answer or "")
    edit_plan_repo.create_plan.assert_not_awaited()
    storage_service.upload_file_content.assert_not_awaited()


@pytest.mark.asyncio
async def test_proposal_service_ambiguous_document_resolution_asks_clarification(tmp_path: Path):
    sample_pdf = _create_pdf(tmp_path / "paper.pdf", ["Text"])
    svc, file_service, file_repo, edit_plan_repo, storage_service = _make_proposal_service(
        sample_pdf
    )

    user = SimpleNamespace(id="user-1")
    project = SimpleNamespace(id="proj-1", organizationId="org-1")
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(project, SimpleNamespace(role="ADMIN"))
    )
    file_service._check_upload_permission = MagicMock()
    file_repo.list_project_files = AsyncMock(
        return_value=[
            SimpleNamespace(id="f1", name="report_a.pdf", originalName="report_a.pdf", status="UPLOADED", contentType="application/pdf"),
            SimpleNamespace(id="f2", name="report_b.pdf", originalName="report_b.pdf", status="UPLOADED", contentType="application/pdf"),
        ]
    )
    edit_plan_repo.create_plan = AsyncMock()

    res = await svc.create_edit_proposal(
        question="Replace Old with New in the report",
        project_id="proj-1",
        user=user,
        document_id=None,
    )
    assert res.intent == "document_edit"
    assert res.proposed_edit is None
    assert "Please" in (res.answer or "")
    edit_plan_repo.create_plan.assert_not_awaited()
    storage_service.download_file_to_path.assert_not_awaited()


@pytest.mark.asyncio
async def test_proposal_service_rejects_unauthorized_user(tmp_path: Path):
    sample_pdf = _create_pdf(tmp_path / "paper.pdf", ["Text"])
    svc, file_service, _, edit_plan_repo, storage_service = _make_proposal_service(sample_pdf)

    user = SimpleNamespace(id="viewer-1")
    project = SimpleNamespace(id="proj-1", organizationId="org-1")
    file_service._get_project_and_check_access = AsyncMock(
        return_value=(project, SimpleNamespace(role="VIEWER"))
    )
    file_service._check_upload_permission = MagicMock(
        side_effect=ForbiddenError("You do not have permission to manage project files")
    )
    edit_plan_repo.create_plan = AsyncMock()

    with pytest.raises(ForbiddenError):
        await svc.create_edit_proposal(
            question="Replace A with B",
            project_id="proj-1",
            user=user,
            document_id="file-1",
        )
    edit_plan_repo.create_plan.assert_not_awaited()
    storage_service.download_file_to_path.assert_not_awaited()


@pytest.mark.asyncio
async def test_edit_plan_repository_persists_plan_fields(monkeypatch):
    from app.repositories import edit_plan_repository as repo_mod

    create_mock = AsyncMock(return_value=SimpleNamespace(id="plan-xyz"))
    monkeypatch.setattr(
        repo_mod,
        "prisma",
        SimpleNamespace(documenteditplan=SimpleNamespace(create=create_mock)),
    )

    repo = EditPlanRepository()
    expires = datetime.now(timezone.utc)
    await repo.create_plan(
        user_id="u1",
        organization_id="o1",
        project_id="p1",
        file_id="f1",
        source_version=2,
        edit_payload={"replacements": {"A": "B"}},
        expected_replacements=1,
        expected_modified_pages=[1],
        expires_at=expires,
    )
    data = create_mock.await_args.kwargs["data"]
    assert data["userId"] == "u1"
    assert data["organizationId"] == "o1"
    assert data["projectId"] == "p1"
    assert data["fileId"] == "f1"
    assert data["sourceVersion"] == 2
    assert data["status"] == "PENDING"
    assert data["expectedReplacements"] == 1
    assert data["expectedModifiedPages"] == [1]


def test_ai_ask_endpoint_returns_edit_proposal_without_mutating(
    client, monkeypatch, restore_current_user_override
):
    from app.controllers.file_controller import file_controller
    from app.services import document_edit_proposal_service as prop_mod

    user = SimpleNamespace(id="user-1", email="owner@example.com")
    app.dependency_overrides[get_current_user] = lambda: user

    project = SimpleNamespace(id="proj-1", organizationId="org-1")
    monkeypatch.setattr(
        file_controller.service,
        "_get_project_and_check_access",
        AsyncMock(return_value=(project, SimpleNamespace(role="OWNER"))),
    )
    monkeypatch.setattr(
        file_controller.service,
        "_get_file_and_check_access",
        AsyncMock(return_value=SimpleNamespace(id="file-1", name="paper.pdf")),
    )

    proposal_mock = AsyncMock(
        return_value={
            "intent": "document_edit",
            "model": "gemini-2.5-flash",
            "document_id": "file-1",
            "answer": "Prepared edit plan.",
            "proposed_edit": {
                "plan_id": "plan-1",
                "file_id": "file-1",
                "document_name": "paper.pdf",
                "source_version": 1,
                "replacements": {"Old": "New"},
                "use_regex": False,
                "whole_span": False,
                "pages": [1, 1],
                "expected_replacements": 1,
                "affected_pages": [1],
                "warnings": [],
                "status": "PENDING",
                "expires_at": "2026-12-10T21:00:00Z",
            },
            "metadata": {"plan_created": True},
        }
    )
    monkeypatch.setattr(prop_mod.document_edit_proposal_service, "create_edit_proposal", proposal_mock)

    res = client.post(
        "/projects/proj-1/ai/ask",
        json={"question": "[Old] instead of this put New", "document_id": "file-1"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["intent"] == "document_edit"
    assert body["proposed_edit"]["plan_id"] == "plan-1"
    assert body["proposed_edit"]["status"] == "PENDING"
    proposal_mock.assert_awaited_once()


# ---------------------------------------------------------------------
# 5. Multi-Pair Placeholder & Dry-Run Regression Tests
# ---------------------------------------------------------------------


def test_exact_multi_placeholder_request_intent_and_parsing(tmp_path: Path):
    exact_prompt = (
        "[Author Name 2] [Department / School of Engineering] "
        "[University / Institution] [City, Country] [email address] "
        "instead of this put actual name like ABC, AIML, IIT Indore, "
        "Indore,India, [abc@gmail.com](mailto:abc@gmail.com)"
    )

    assert route_user_intent(exact_prompt, "doc-1") == "document_edit"
    routing = route_intent_with_retrieval(exact_prompt, document_id=None)
    assert routing.intent == "document_edit"
    assert routing.decision_source == "explicit_document_edit"

    parsed = DocumentEditProposalService._try_parse_edit_deterministically(exact_prompt)
    assert parsed is not None
    assert parsed.needs_clarification is False
    replacements, _, err = DocumentEditProposalService._build_validated_replacements(parsed)
    assert err is None
    assert replacements == {
        "[Author Name 2]": "ABC",
        "[Department / School of Engineering]": "AIML",
        "[University / Institution]": "IIT Indore",
        "[City, Country]": "Indore, India",
        "[email address]": "abc@gmail.com",
    }

    # Verify PDFModifier dry-run processes all 5 replacements in one operation
    pdf_path = _create_pdf(
        tmp_path / "paper.pdf",
        [
            "[Author Name 2]\n[Department / School of Engineering]\n"
            "[University / Institution]\n[City, Country]\n[email address]"
        ],
    )
    dry_run = PDFModifierAdapter().dry_run_replace_text(pdf_path, replacements)
    assert dry_run.valid is True
    assert dry_run.replacements_made == 5
    assert dry_run.affected_pages == [1]
    assert dry_run.warnings == []


def test_dry_run_reports_warning_when_one_placeholder_is_missing(tmp_path: Path):
    pdf_path = _create_pdf(tmp_path / "paper.pdf", ["[Author Name 2]"])
    dry_run = PDFModifierAdapter().dry_run_replace_text(
        pdf_path,
        {
            "[Author Name 2]": "ABC",
            "[Missing Placeholder]": "XYZ",
        },
    )
    assert dry_run.replacements_made == 1
    assert any("[Missing Placeholder]" in w for w in dry_run.warnings)


def test_ambiguous_mapping_requests_clarification_and_questions_stay_rag():
    ambiguous_prompt = (
        "[Author Name 2] [University / Institution] instead of this put ABC"
    )
    parsed = DocumentEditProposalService._try_parse_edit_deterministically(ambiguous_prompt)
    assert parsed is not None
    assert parsed.needs_clarification is True

    # Questions mentioning placeholders must remain RAG
    assert route_user_intent("What is in [Author Name 2]?", "doc-1") == "rag"
    assert route_user_intent("Why does [University / Institution] appear here?", "doc-1") == "rag"
