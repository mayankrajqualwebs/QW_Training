import { FileCheck2, FileText } from "lucide-react";
import { EmptyMessage } from "../../components/EmptyMessage";

const FORMAT_LABELS = {
    DOCX: "DOCX Template",
    FILLABLE_PDF: "Fillable PDF",
};

export function TemplateSelector({
    templates,
    loading,
    selectedTemplateId,
    startingSession,
    onSelectTemplate,
    onStartSession,
}) {
    const publishedTemplates = (templates || []).filter(
        (tpl) => tpl.status === "PUBLISHED" && tpl.publishedVersion
    );

    if (loading) {
        return (
            <section className="panel">
                <p className="muted-text">Loading published templates...</p>
            </section>
        );
    }

    if (publishedTemplates.length === 0) {
        return (
            <section className="panel">
                <EmptyMessage
                    icon={FileText}
                    message="No published templates are available for this project yet."
                />
            </section>
        );
    }

    return (
        <section className="panel">
            <div className="panel-head">
                <div>
                    <h2>Published Templates</h2>
                    <p className="muted-text">
                        Select a published template to start a guided completion session.
                    </p>
                </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mt-4">
                {publishedTemplates.map((tpl) => {
                    const isSelected = tpl.id === selectedTemplateId;
                    const versionNumber = tpl.publishedVersion?.versionNumber;
                    const fieldCount = tpl.publishedVersion?.fields?.length ?? 0;
                    const formatLabel = FORMAT_LABELS[tpl.format] || tpl.format;

                    return (
                        <div
                            key={tpl.id}
                            className={`border rounded-lg p-4 flex flex-col justify-between transition-colors ${
                                isSelected
                                    ? "border-blue-500 bg-blue-50/30"
                                    : "border-gray-200 hover:border-gray-300"
                            }`}
                        >
                            <div>
                                <div className="flex items-start justify-between gap-2">
                                    <div className="flex items-center gap-2">
                                        <FileCheck2 size={18} />
                                        <h3 className="font-semibold text-base">
                                            {tpl.name}
                                        </h3>
                                    </div>
                                    <span className="badge">
                                        {formatLabel}
                                    </span>
                                </div>

                                {tpl.description && (
                                    <p className="text-sm text-gray-600 mt-2">
                                        {tpl.description}
                                    </p>
                                )}

                                <div className="flex items-center gap-3 text-xs text-gray-500 mt-3">
                                    {versionNumber != null && (
                                        <span>Version {versionNumber}</span>
                                    )}
                                    <span>
                                        {fieldCount} {fieldCount === 1 ? "field" : "fields"}
                                    </span>
                                </div>
                            </div>

                            <div className="flex items-center justify-end gap-2 mt-4">
                                <button
                                    type="button"
                                    className="btn btn-secondary"
                                    disabled={startingSession}
                                    onClick={() => onSelectTemplate(tpl)}
                                >
                                    {isSelected ? "Selected" : "Select"}
                                </button>
                                <button
                                    type="button"
                                    className="btn btn-primary"
                                    disabled={startingSession}
                                    onClick={() => onStartSession(tpl)}
                                >
                                    {startingSession && isSelected
                                        ? "Starting..."
                                        : "Start Session"}
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>
        </section>
    );
}

export default TemplateSelector;
