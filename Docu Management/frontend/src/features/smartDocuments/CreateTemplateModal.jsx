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
            <div className="space-y-4">
                <Alert
                    type="error"
                    message={error}
                    onDismiss={() => setError("")}
                />

                <div className="space-y-2">
                    <label className="block text-sm font-medium">
                        1. Document Format &amp; Source File
                    </label>
                    <select
                        className="input w-full"
                        value={format}
                        disabled={uploading || creating}
                        onChange={(e) => handleFormatChange(e.target.value)}
                    >
                        <option value="DOCX">DOCX Placeholder Template (.docx)</option>
                        <option value="FILLABLE_PDF">
                            Fillable PDF AcroForm (.pdf)
                        </option>
                    </select>

                    <div className="flex items-center gap-2">
                        <input
                            type="file"
                            accept={format === "DOCX" ? ".docx" : ".pdf"}
                            disabled={uploading || creating}
                            onChange={handleFileChange}
                            className="text-sm flex-1"
                        />
                        <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={!file || uploading || creating}
                            onClick={handleUploadSource}
                        >
                            <Upload size={14} />
                            {uploading ? "Uploading..." : "Upload & Inspect"}
                        </button>
                    </div>
                </div>

                {uploadResult && (
                    <div className="border border-green-200 bg-green-50/50 rounded p-3 space-y-2 text-xs">
                        <div className="flex items-center gap-1.5 text-green-800 font-medium">
                            <CheckCircle2 size={14} />
                            <span>
                                Source uploaded (File Version {uploadResult.versionNumber})
                            </span>
                        </div>
                        <div className="text-gray-700">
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
                                return (
                                    <>
                                        Detected {total}{" "}
                                        {total === 1 ? "field" : "fields"}:
                                        {details.length > 0 ? (
                                            <div className="flex flex-wrap gap-1 mt-1.5">
                                                {details.map((item) => (
                                                    <span
                                                        key={
                                                            item.detectionId ||
                                                            item.suggestedKey ||
                                                            item.label
                                                        }
                                                        className="px-1.5 py-0.5 bg-white border rounded text-gray-800"
                                                    >
                                                        {item.label}
                                                    </span>
                                                ))}
                                            </div>
                                        ) : legacy.length > 0 ? (
                                            <div className="flex flex-wrap gap-1 mt-1.5">
                                                {legacy.map((df) => (
                                                    <span
                                                        key={df}
                                                        className="px-1.5 py-0.5 bg-white border rounded text-gray-800"
                                                    >
                                                        {df}
                                                    </span>
                                                ))}
                                            </div>
                                        ) : null}
                                    </>
                                );
                            })()}
                        </div>
                    </div>
                )}

                <form onSubmit={handleCreateTemplate} className="space-y-3 pt-2 border-t">
                    <label className="block text-sm font-medium">
                        2. Template Metadata
                    </label>
                    <div>
                        <label className="block text-xs text-gray-600 mb-1">
                            Template Name *
                        </label>
                        <input
                            type="text"
                            className="input w-full"
                            placeholder="e.g. Mutual NDA"
                            value={name}
                            disabled={!uploadResult || creating}
                            onChange={(e) => setName(e.target.value)}
                        />
                    </div>
                    <div>
                        <label className="block text-xs text-gray-600 mb-1">
                            Description (optional)
                        </label>
                        <textarea
                            className="input w-full"
                            rows={2}
                            placeholder="Short description of this template..."
                            value={description}
                            disabled={!uploadResult || creating}
                            onChange={(e) => setDescription(e.target.value)}
                        />
                    </div>

                    <div className="flex items-center justify-end gap-2 pt-2">
                        <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={uploading || creating}
                            onClick={resetAndClose}
                        >
                            Cancel
                        </button>
                        <button
                            type="submit"
                            className="btn btn-primary"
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
