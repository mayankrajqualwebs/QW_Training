import {
    AlertTriangle,
    CheckCircle2,
    Download,
    FileCheck2,
    FileText,
    RefreshCw,
} from "lucide-react";
import { DocumentPreviewer } from "../../components/DocumentPreviewer";

export function DraftPreviewPanel({
    session,
    generatedDocument,
    isDraftStale,
    rendering,
    finalizing,
    downloading,
    onRender,
    onOpenFinalize,
    onDownload,
}) {
    const status = session?.status;
    const isFinalized =
        status === "COMPLETED" || generatedDocument?.status === "FINALIZED";
    const isCancelled = status === "CANCELLED";
    const canRender = status === "READY" && !isFinalized && !isCancelled;
    const canFinalize =
        canRender &&
        generatedDocument?.status === "DRAFT" &&
        !isDraftStale;

    const isPdf = generatedDocument?.contentType === "application/pdf";

    return (
        <section className="panel space-y-4">
            <div className="flex items-center justify-between flex-wrap gap-2">
                <div>
                    <h3 className="font-semibold text-base">
                        Document Preview &amp; Finalization
                    </h3>
                    <p className="muted-text text-xs">
                        Generate a draft from validated fields, review it, and finalize when ready.
                    </p>
                </div>

                <div className="flex items-center gap-2 flex-wrap">
                    {!isFinalized && !isCancelled && (
                        <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={!canRender || rendering || finalizing}
                            onClick={onRender}
                        >
                            <RefreshCw size={14} />
                            {rendering
                                ? "Generating..."
                                : generatedDocument
                                ? "Regenerate Draft"
                                : "Generate Draft"}
                        </button>
                    )}

                    {generatedDocument && (
                        <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={downloading || rendering}
                            onClick={onDownload}
                        >
                            <Download size={14} />
                            {downloading
                                ? "Preparing..."
                                : isFinalized
                                ? "Download Final Document"
                                : "Download Draft"}
                        </button>
                    )}

                    {!isFinalized && !isCancelled && generatedDocument && (
                        <button
                            type="button"
                            className="btn btn-primary"
                            disabled={!canFinalize || rendering || finalizing}
                            onClick={onOpenFinalize}
                        >
                            <FileCheck2 size={14} />
                            {finalizing ? "Finalizing..." : "Finalize Document"}
                        </button>
                    )}
                </div>
            </div>

            {isFinalized && (
                <div className="flex items-center gap-2 text-sm text-green-800 bg-green-50 border border-green-200 rounded p-3">
                    <CheckCircle2 size={16} />
                    <span>
                        Document finalized and session completed. No further edits are
                        permitted.
                    </span>
                </div>
            )}

            {isDraftStale && generatedDocument && !isFinalized && (
                <div className="flex items-center gap-2 text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded p-3">
                    <AlertTriangle size={16} />
                    <span>
                        Field values have changed since this draft was generated.
                        Regenerate the draft before finalizing.
                    </span>
                </div>
            )}

            {!generatedDocument ? (
                <div className="border rounded-md p-4 text-sm text-gray-600 bg-gray-50/40">
                    {status === "READY"
                        ? "All required fields are valid. Click 'Generate Draft' to render your document."
                        : "Complete all required fields before generating a draft document."}
                </div>
            ) : (
                <div className="space-y-3">
                    <div className="flex items-center justify-between flex-wrap gap-2 text-xs text-gray-600 border rounded p-2.5 bg-gray-50/40">
                        <div className="flex items-center gap-2">
                            <FileText size={15} />
                            <strong>{generatedDocument.fileName}</strong>
                            <span>&middot; Version {generatedDocument.versionNumber}</span>
                            <span>
                                &middot; {Math.max(1, Math.round((generatedDocument.size || 0) / 1024))} KB
                            </span>
                        </div>
                        <span className="badge">
                            {isDraftStale && !isFinalized
                                ? "STALE DRAFT"
                                : generatedDocument.status}
                        </span>
                    </div>

                    {generatedDocument.downloadUrl && (
                        <DocumentPreviewer
                            url={generatedDocument.downloadUrl}
                            fileName={generatedDocument.fileName}
                            contentType={generatedDocument.contentType}
                            onDownload={onDownload}
                            height={520}
                        />
                    )}

                    {!isPdf && (session?.fields || []).length > 0 && (
                        <div className="border rounded-md overflow-hidden">
                            <div className="px-3 py-2 bg-gray-50 border-b text-xs font-semibold text-gray-600">
                                DOCX Structured Content Review
                            </div>
                            <div className="divide-y">
                                {(session?.fields || []).map((field) => (
                                    <div
                                        key={field.fieldId}
                                        className="px-3 py-2 flex items-center justify-between gap-4 text-sm"
                                    >
                                        <span className="font-medium text-gray-700">
                                            {field.label}
                                        </span>
                                        <span className="text-gray-900">
                                            {field.value === null || field.value === undefined
                                                ? "—"
                                                : field.fieldType === "BOOLEAN"
                                                ? field.value
                                                    ? "Yes"
                                                    : "No"
                                                : String(field.value)}
                                        </span>
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}
                </div>
            )}
        </section>
    );
}

export default DraftPreviewPanel;
