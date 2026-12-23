import { useState } from "react";
import { Upload, CheckCircle2 } from "lucide-react";
import { Modal } from "../../components/Modal";
import { Alert } from "../../components/Alert";
import { smartDocumentService, errorMessage } from "../../services";

const MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024;

export function CreateTemplateModal({
    isOpen,
    projectId,
    onClose,
    onCreated,
}) {
    const [format, setFormat] = useState("DOCX");
    const [file, setFile] = useState(null);
    const [uploading, setUploading] = useState(false);
    const [uploadResult, setUploadResult] = useState(null);

    const [name, setName] = useState("");
    const [description, setDescription] = useState("");
    const [creating, setCreating] = useState(false);
    const [error, setError] = useState("");

    if (!isOpen) return null;

    const resetAndClose = () => {
        if (uploading || creating) return;
        setFormat("DOCX");
        setFile(null);
        setUploadResult(null);
        setName("");
        setDescription("");
        setError("");
        onClose();
    };

    const handleFormatChange = (nextFormat) => {
        setFormat(nextFormat);
        setFile(null);
        setUploadResult(null);
        setError("");
    };

    const handleFileChange = (e) => {
        const chosen = e.target.files?.[0] || null;
        setFile(chosen);
        setUploadResult(null);
        setError("");
    };

    const handleUploadSource = async () => {
        if (!projectId || !file || uploading) return;

        if (file.size > MAX_FILE_SIZE_BYTES) {
            setError("Template file exceeds the 25 MB size limit.");
            return;
        }

        const lowerName = file.name.toLowerCase();
        if (format === "DOCX" && !lowerName.endsWith(".docx")) {
            setError("Please select a valid .docx file for DOCX format.");
            return;
        }
        if (format === "FILLABLE_PDF" && !lowerName.endsWith(".pdf")) {
            setError("Please select a valid .pdf file for Fillable PDF format.");
            return;
        }

        setUploading(true);
        setError("");
        try {
            const res = await smartDocumentService.uploadTemplateSource(
                projectId,
                format,
                file
            );
            setUploadResult(res);
            if (!name.trim()) {
                const base = file.name.replace(/\.(docx|pdf)$/i, "");
                setName(base);
            }
        } catch (err) {
            setError(errorMessage(err, "Failed to upload and inspect template file"));
        } finally {
            setUploading(false);
        }
    };

    const handleCreateTemplate = async (e) => {
        e.preventDefault();
        if (!projectId || !uploadResult?.fileVersionId || creating) return;

        const trimmedName = name.trim();
        if (trimmedName.length < 2) {
            setError("Template name must be at least 2 characters.");
            return;
        }

        setCreating(true);
        setError("");
        try {
            const created = await smartDocumentService.createTemplate(projectId, {
                name: trimmedName,
                description: description.trim() || null,
                format,
                sourceFileVersionId: uploadResult.fileVersionId,
            });
            setFormat("DOCX");
            setFile(null);
            setUploadResult(null);
            setName("");
            setDescription("");
            onCreated(created, uploadResult.detectedFields || []);
        } catch (err) {
            // Preserve uploadResult so user can fix metadata and retry without re-uploading
            setError(errorMessage(err, "Failed to create template"));
        } finally {
            setCreating(false);
        }
    };

    return (
        <Modal title="Create Document Template" onClose={resetAndClose}>
            <div className="sd-modal-body" style={{ gap: "1.1rem" }}>
                <Alert
                    type="error"
                    message={error}
                    onDismiss={() => setError("")}
                />

                {/* Step 1: Format & Source File */}
                <div
                    style={{
                        display: "flex",
                        flexDirection: "column",
                        gap: "0.75rem",
                        padding: "0.95rem 1rem",
                        border: "1px solid var(--border-color)",
                        borderRadius: "var(--radius-md)",
                        background: "var(--surface-card)",
                    }}
                >
                    <div
                        style={{
                            fontSize: "0.875rem",
                            fontWeight: 600,
                            color: "var(--text-primary)",
                        }}
                    >
                        1. Document Format &amp; Source File
                    </div>

                    <div>
                        <label className="sd-label" htmlFor="sd-template-format">
                            Format
                        </label>
                        <select
                            id="sd-template-format"
                            className="sd-input"
                            value={format}
                            disabled={uploading || creating}
                            onChange={(e) => handleFormatChange(e.target.value)}
                        >
                            <option value="DOCX">
                                DOCX Document Template (.docx)
                            </option>
                            <option value="FILLABLE_PDF">
                                PDF Form Template (.pdf)
                            </option>
                        </select>
                    </div>

                    <div>
                        <label className="sd-label" htmlFor="sd-template-file">
                            Source File (max 25 MB)
                        </label>
                        <div
                            style={{
                                display: "flex",
                                alignItems: "center",
                                gap: "0.65rem",
                                flexWrap: "wrap",
                                padding: "0.65rem 0.75rem",
                                border: "1px dashed var(--border-color)",
                                borderRadius: "var(--radius-md)",
                                background: "var(--surface-muted)",
                            }}
                        >
                            <input
                                id="sd-template-file"
                                type="file"
                                accept={format === "DOCX" ? ".docx" : ".pdf"}
                                disabled={uploading || creating}
                                onChange={handleFileChange}
                                style={{
                                    flex: "1 1 200px",
                                    minWidth: 0,
                                    fontSize: "0.8125rem",
                                    color: "var(--text-primary)",
                                }}
                            />
                            <button
                                type="button"
                                className="sd-btn sd-btn-secondary sd-btn-sm"
                                disabled={!file || uploading || creating}
                                onClick={handleUploadSource}
                                style={{ flexShrink: 0 }}
                            >
                                <Upload size={14} />
                                {uploading ? "Uploading..." : "Upload & Inspect"}
                            </button>
                        </div>
                        {file && (
                            <p
                                style={{
                                    margin: "0.35rem 0 0",
                                    fontSize: "0.75rem",
                                    color: "var(--text-secondary)",
                                }}
                            >
                                Selected: <strong>{file.name}</strong> (
                                {Math.max(1, Math.round(file.size / 1024))} KB)
                            </p>
                        )}
                    </div>
                </div>

                {uploadResult && (
                    <div
                        style={{
                            border: "1px solid #bbf7d0",
                            background: "var(--success-soft)",
                            borderRadius: "var(--radius-md)",
                            padding: "0.8rem 0.95rem",
                            display: "flex",
                            flexDirection: "column",
                            gap: "0.5rem",
                            fontSize: "0.8rem",
                        }}
                    >
                        <div
                            style={{
                                display: "flex",
                                alignItems: "center",
                                gap: "0.4rem",
                                color: "var(--success)",
                                fontWeight: 600,
                            }}
                        >
                            <CheckCircle2 size={15} />
                            <span>
                                Source uploaded (File Version{" "}
                                {uploadResult.versionNumber})
                            </span>
                        </div>
                        <div style={{ color: "var(--text-primary)" }}>
                            {(() => {
                                const details = Array.isArray(
                                    uploadResult.detectedFieldDetails
                                )
                                    ? uploadResult.detectedFieldDetails
                                    : [];
                                const legacy = Array.isArray(
                                    uploadResult.detectedFields
                                )
                                    ? uploadResult.detectedFields
                                    : [];
                                const total =
                                    details.length > 0
                                        ? details.length
                                        : legacy.length;
                                const items =
                                    details.length > 0
                                        ? details.map((item) => ({
                                              key:
                                                  item.detectionId ||
                                                  item.suggestedKey ||
                                                  item.label,
                                              text: item.label,
                                          }))
                                        : legacy.map((df) => ({
                                              key: df,
                                              text: df,
                                          }));
                                return (
                                    <>
                                        <span>
                                            Detected <strong>{total}</strong>{" "}
                                            {total === 1 ? "field" : "fields"}
                                            {items.length > 0 ? ":" : "."}
                                        </span>
                                        {items.length > 0 && (
                                            <div
                                                style={{
                                                    display: "flex",
                                                    flexWrap: "wrap",
                                                    gap: "0.35rem",
                                                    marginTop: "0.5rem",
                                                    maxHeight: "120px",
                                                    overflowY: "auto",
                                                }}
                                            >
                                                {items.map((item) => (
                                                    <span
                                                        key={item.key}
                                                        className="sd-badge"
                                                        style={{
                                                            background:
                                                                "#ffffff",
                                                            color: "var(--text-primary)",
                                                        }}
                                                    >
                                                        {item.text}
                                                    </span>
                                                ))}
                                            </div>
                                        )}
                                    </>
                                );
                            })()}
                        </div>
                    </div>
                )}

                {/* Step 2: Template Metadata */}
                <form
                    onSubmit={handleCreateTemplate}
                    style={{
                        display: "flex",
                        flexDirection: "column",
                        gap: "0.75rem",
                        padding: "0.95rem 1rem",
                        border: "1px solid var(--border-color)",
                        borderRadius: "var(--radius-md)",
                        background: uploadResult
                            ? "var(--surface-card)"
                            : "var(--surface-muted)",
                    }}
                >
                    <div
                        style={{
                            fontSize: "0.875rem",
                            fontWeight: 600,
                            color: "var(--text-primary)",
                        }}
                    >
                        2. Template Metadata
                    </div>

                    <div>
                        <label className="sd-label" htmlFor="sd-template-name">
                            Template Name *
                        </label>
                        <input
                            id="sd-template-name"
                            type="text"
                            className="sd-input"
                            placeholder="e.g. Mutual NDA"
                            value={name}
                            disabled={!uploadResult || creating}
                            onChange={(e) => setName(e.target.value)}
                        />
                    </div>

                    <div>
                        <label className="sd-label" htmlFor="sd-template-desc">
                            Description (optional)
                        </label>
                        <textarea
                            id="sd-template-desc"
                            className="sd-input"
                            rows={2}
                            placeholder="Short description of this template..."
                            value={description}
                            disabled={!uploadResult || creating}
                            onChange={(e) => setDescription(e.target.value)}
                            style={{ resize: "vertical" }}
                        />
                    </div>

                    <div
                        className="sd-modal-footer"
                        style={{
                            borderTop: "1px solid var(--border-color)",
                            marginTop: "0.25rem",
                            paddingTop: "0.85rem",
                        }}
                    >
                        <button
                            type="button"
                            className="sd-btn sd-btn-secondary"
                            disabled={uploading || creating}
                            onClick={resetAndClose}
                        >
                            Cancel
                        </button>
                        <button
                            type="submit"
                            className="sd-btn sd-btn-primary"
                            disabled={!uploadResult || creating || uploading}
                        >
                            {creating ? "Creating..." : "Create Template"}
                        </button>
                    </div>
                </form>
            </div>
        </Modal>
    );
}

export default CreateTemplateModal;
