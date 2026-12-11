import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import path from "node:path";

const frontendRoot = path.resolve(import.meta.dirname, "..");

test("aiService defines confirmEdit and cancelEdit sending only plan_id", () => {
    const src = fs.readFileSync(path.join(frontendRoot, "src/services/aiService.js"), "utf8");
    assert.match(src, /confirmEdit\(projectId,\s*planId\)/);
    assert.match(src, /post\(`\/projects\/\$\{projectId\}\/ai\/edit\/confirm`,\s*\{\s*plan_id:\s*planId,?\s*\}\)/);
    assert.match(src, /cancelEdit\(projectId,\s*planId\)/);
    assert.match(src, /post\(`\/projects\/\$\{projectId\}\/ai\/edit\/cancel`,\s*\{\s*plan_id:\s*planId,?\s*\}\)/);
});

test("EditProposalCard displays required proposal fields, executed, cancelled, and error states", () => {
    const src = fs.readFileSync(
        path.join(frontendRoot, "src/features/files/components/EditProposalCard.jsx"),
        "utf8"
    );
    assert.match(src, /proposedEdit\.document_name/);
    assert.match(src, /proposedEdit\.source_version/);
    assert.match(src, /proposedEdit\.replacements/);
    assert.match(src, /proposedEdit\.expected_replacements/);
    assert.match(src, /proposedEdit\.affected_pages/);
    assert.match(src, /proposedEdit\.warnings/);
    assert.match(src, /proposedEdit\.expires_at/);
    assert.match(src, /Confirm Edit/);
    assert.match(src, /Cancel/);
    assert.match(src, /Saved as Version/);
    assert.match(src, /editState\?\.error/);
    assert.match(src, /editState\?\.refreshWarning/);
});

test("AIAssistantPanel tracks per-message editState, blocks duplicate clicks, and refreshes preview", () => {
    const src = fs.readFileSync(
        path.join(frontendRoot, "src/components/AIAssistantModal.jsx"),
        "utf8"
    );
    assert.match(src, /inFlightPlansRef/);
    assert.match(src, /msg\.proposedEdit &&/);
    assert.match(src, /updateMessageEditState/);
    assert.match(src, /onDocumentUpdated/);
    assert.match(src, /Edit Proposal/);
});

test("FilesPage passes onDocumentUpdated callback and keys iframe on preview.url", () => {
    const src = fs.readFileSync(path.join(frontendRoot, "src/pages/FilesPage.jsx"), "utf8");
    assert.match(src, /key=\{preview\.url\}/);
    assert.match(src, /onDocumentUpdated=/);
    assert.match(src, /await loadFiles\(\)/);
    assert.match(src, /await handlePreview\(preview\.file\)/);
});
