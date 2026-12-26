import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Plus, Search, ZoomIn, ZoomOut } from "lucide-react";
import { smartDocumentService, errorMessage } from "../services";
import { useAuth } from "../hooks/useAuth";
import { Alert } from "../components/Alert";
import DocumentPreviewer from "../components/DocumentPreviewer";

const FIELD_TYPES = ["TEXT", "NUMBER", "DATE", "BOOLEAN", "SELECT"];

function classifyField(f) {
    const origin = f?.document_mapping?.origin || f?.source_metadata?.origin || "DETECTED";
    if (origin === "MANUAL") return "MANUAL";
    if (f?.document_mapping?.verified || f?.source_metadata?.verified) return "VERIFIED";
    if (!f?.label || !f?.key) return "NEEDS_REVIEW";
    return "DETECTED";
}

export function TemplateEditorPage() {
    const { templateId } = useParams();
    const navigate = useNavigate();
    const { user } = useAuth();
    const canEdit = user?.platformRole !== "VIEWER";

    const [template, setTemplate] = useState(null);
    const [versions, setVersions] = useState([]);
    const [selectedVersionId, setSelectedVersionId] = useState("");
    const [selectedFieldId, setSelectedFieldId] = useState("");
    const [summaryFilter, setSummaryFilter] = useState("ALL");
    const [fieldSearch, setFieldSearch] = useState("");
    const [showAddManual, setShowAddManual] = useState(false);

    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [feedback, setFeedback] = useState("");
    const [saving, setSaving] = useState(false);

    const [currentPage, setCurrentPage] = useState(1);
    const [zoom, setZoom] = useState(100);
    const [sourceInfo, setSourceInfo] = useState(null);

    const [form, setForm] = useState({
        label: "",
        key: "",
        field_type: "TEXT",
        required: true,
        placeholder: "",
        help_text: "",
    });
    const [newField, setNewField] = useState({ label: "", key: "", field_type: "TEXT" });

    const loadEditor = useCallback(async () => {
        setLoading(true);
        setError("");
        try {
            const [tpl, vers] = await Promise.all([
                smartDocumentService.getStudioTemplate(templateId),
                smartDocumentService.listStudioTemplateVersions(templateId),
            ]);
            setTemplate(tpl);
            setVersions(vers || []);
            const activeVer = vers?.[0];
            if (activeVer) {
                setSelectedVersionId((cur) => cur || activeVer.id);
                const firstField = activeVer.fields?.[0];
                if (firstField) {
                    setSelectedFieldId((cur) => cur || firstField.id);
                }
            }
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setLoading(false);
        }
    }, [templateId]);

    useEffect(() => {
        void loadEditor();
    }, [loadEditor]);

    const activeVersion = useMemo(
        () => versions.find((v) => v.id === selectedVersionId) || versions[0] || null,
        [versions, selectedVersionId]
    );

    useEffect(() => {
        if (!activeVersion?.id || !activeVersion?.source_file_version_id) {
            setSourceInfo(null);
            return;
        }
        let cancelled = false;
        smartDocumentService
            .getStudioVersionSourceUrl(templateId, activeVersion.id)
            .then((info) => {
                if (!cancelled) setSourceInfo(info);
            })
            .catch(() => {
                if (!cancelled) setSourceInfo(null);
            });
        return () => {
            cancelled = true;
        };
    }, [templateId, activeVersion?.id, activeVersion?.source_file_version_id]);

    const fields = useMemo(() => activeVersion?.fields || [], [activeVersion]);

    const counts = useMemo(() => {
        let detected = 0;
        let verified = 0;
        let review = 0;
        let manual = 0;
        for (const f of fields) {
            const c = classifyField(f);
            if (c === "MANUAL") manual += 1;
            else if (c === "VERIFIED") verified += 1;
            else if (c === "NEEDS_REVIEW") review += 1;
            else detected += 1;
        }
        return { detected: fields.length, verified, review, manual, unverified: detected };
    }, [fields]);

    const filteredFields = useMemo(() => {
        const q = fieldSearch.trim().toLowerCase();
        return fields.filter((f) => {
            if (summaryFilter !== "ALL" && classifyField(f) !== summaryFilter) return false;
            if (
                q &&
                !(f.label || "").toLowerCase().includes(q) &&
                !(f.key || "").toLowerCase().includes(q)
            ) {
                return false;
            }
            return true;
        });
    }, [fields, summaryFilter, fieldSearch]);

    const selectedField = useMemo(
        () => fields.find((f) => f.id === selectedFieldId) || null,
        [fields, selectedFieldId]
    );

    useEffect(() => {
        if (!selectedField) return;
        setForm({
            label: selectedField.label || "",
            key: selectedField.key || "",
            field_type: selectedField.field_type || "TEXT",
            required: Boolean(selectedField.required),
            placeholder: selectedField.placeholder || "",
            help_text: selectedField.help_text || "",
        });
        const page = selectedField.document_mapping?.page || selectedField.source_metadata?.page;
        if (typeof page === "number" && page > 0) {
            setCurrentPage(page);
        }
    }, [selectedField]);

    const isPublished = activeVersion?.status === "PUBLISHED";

    const handleSaveField = async (e) => {
        e.preventDefault();
        if (!selectedField || !activeVersion || isPublished) return;
        setSaving(true);
        setError("");
        setFeedback("");
        try {
            await smartDocumentService.updateStudioField(
                templateId,
                activeVersion.id,
                selectedField.id,
                form
            );
            setFeedback(`Saved "${form.label}".`);
            await loadEditor();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setSaving(false);
        }
    };

    const handleDeleteField = async () => {
        if (!selectedField || !activeVersion || isPublished) return;
        setSaving(true);
        setError("");
        try {
            await smartDocumentService.deleteStudioField(
                templateId,
                activeVersion.id,
                selectedField.id
            );
            setSelectedFieldId("");
            setFeedback(`Removed "${selectedField.label}".`);
            await loadEditor();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setSaving(false);
        }
    };

    const handleAddManualField = async (e) => {
        e.preventDefault();
        if (!activeVersion || isPublished || !newField.label.trim() || !newField.key.trim()) return;
        setSaving(true);
        setError("");
        try {
            const created = await smartDocumentService.createStudioField(
                templateId,
                activeVersion.id,
                newField
            );
            setNewField({ label: "", key: "", field_type: "TEXT" });
            setShowAddManual(false);
            setSelectedFieldId(created.id);
            setFeedback(`Added "${created.label}".`);
            await loadEditor();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setSaving(false);
        }
    };

    const handlePublish = async () => {
        if (!activeVersion || isPublished) return;
        setSaving(true);
        setError("");
        try {
            await smartDocumentService.publishStudioVersion(templateId, activeVersion.id);
            setFeedback("Template version published.");
            await loadEditor();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setSaving(false);
        }
    };

    if (loading) {
        return <div className="p-8 text-[13px] text-[var(--text-secondary)]">Loading Template Editor...</div>;
    }

    return (
        <div className="-m-6 flex flex-col min-h-[calc(100vh-var(--topbar-height))]">
            {/* Sub-header */}
            <div className="px-6 py-3 bg-[var(--surface-card)] border-b border-[var(--border-color)] flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3 flex-wrap">
                    <button
                        type="button"
                        onClick={() => navigate("/workspace/templates")}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border border-[var(--border-color)] text-[12px] font-medium text-[var(--text-primary)] hover:bg-[var(--surface-muted)] cursor-pointer"
                    >
                        <ArrowLeft size={13} /> Back to Templates
                    </button>
                    <h1
                        className="text-[18px] leading-[24px] font-medium text-[var(--text-primary)] m-0"
                        style={{ fontFamily: "var(--font-display)" }}
                    >
                        {template?.name || "Template Editor"}
                    </h1>
                    <span
                        className="px-2 py-0.5 rounded-[4px] bg-[var(--surface-muted)] border border-[var(--border-color)] text-[11px] text-[var(--text-secondary)]"
                        style={{ fontFamily: "var(--font-mono)" }}
                    >
                        {template?.format || "DOCX"}
                    </span>
                    {activeVersion && (
                        <span
                            className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[var(--warning-soft)] text-[#6C3718] text-[12px]"
                            style={{ fontFamily: "var(--font-mono)" }}
                        >
                            • v{activeVersion.version_number} · {activeVersion.status}
                        </span>
                    )}
                </div>

                {canEdit && activeVersion && !isPublished && (
                    <div className="flex items-center gap-2">
                        <button
                            type="button"
                            disabled={saving}
                            onClick={handlePublish}
                            className="px-3.5 py-1.5 rounded-[6px] bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-white text-[13px] font-medium cursor-pointer"
                        >
                            Publish
                        </button>
                    </div>
                )}
            </div>

            {error && (
                <div className="px-6 pt-3">
                    <Alert type="error" message={error} />
                </div>
            )}
            {feedback && (
                <div className="px-6 pt-3">
                    <Alert type="success" message={feedback} />
                </div>
            )}

            {/* Flush Split Pane (38% / 62%) */}
            <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 min-h-0">
                {/* Left Pane (~38% -> 5 cols) */}
                <aside className="lg:col-span-5 bg-[var(--surface-card)] border-r border-[var(--border-color)] p-4 flex flex-col gap-4 overflow-y-auto">
                    {/* 4-metric clickable summary strip */}
                    <div className="grid grid-cols-4 gap-2">
                        {[
                            { key: "ALL", label: "Detected", val: counts.detected, cls: "text-[var(--text-primary)]" },
                            { key: "VERIFIED", label: "Verified", val: counts.verified, cls: "text-[var(--success)]" },
                            { key: "NEEDS_REVIEW", label: "Review", val: counts.review, cls: "text-[var(--warning)]" },
                            { key: "MANUAL", label: "Manual", val: counts.manual, cls: "text-[var(--text-primary)]" },
                        ].map((m) => {
                            const active = summaryFilter === m.key;
                            return (
                                <button
                                    key={m.key}
                                    type="button"
                                    onClick={() => setSummaryFilter(m.key)}
                                    className={`text-left px-2.5 py-2 rounded-[6px] border transition-colors cursor-pointer ${
                                        active
                                            ? "bg-[var(--surface-muted)] border-[var(--text-muted)]"
                                            : "bg-[var(--surface-card)] border-[var(--border-color)] hover:bg-[var(--surface-sidebar)]"
                                    }`}
                                >
                                    <div className="text-[11px] text-[var(--text-secondary)]">{m.label}</div>
                                    <div
                                        className={`text-[15px] font-semibold tabular-nums ${m.cls}`}
                                        style={{ fontFamily: "var(--font-mono)" }}
                                    >
                                        {m.val}
                                    </div>
                                </button>
                            );
                        })}
                    </div>

                    {/* Fields Header + Search */}
                    <div className="flex items-center justify-between">
                        <h2 className="text-[13px] font-semibold text-[var(--text-primary)] m-0">Fields</h2>
                        {canEdit && activeVersion && !isPublished && (
                            <button
                                type="button"
                                onClick={() => setShowAddManual((v) => !v)}
                                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border border-[var(--border-color)] text-[12px] font-medium hover:bg-[var(--surface-muted)] cursor-pointer"
                            >
                                <Plus size={12} /> Add Field
                            </button>
                        )}
                    </div>

                    {showAddManual && canEdit && !isPublished && (
                        <form
                            onSubmit={handleAddManualField}
                            className="p-3 rounded-[6px] bg-[var(--surface-sidebar)] border border-[var(--border-color)] space-y-2"
                        >
                            <div className="grid grid-cols-2 gap-2">
                                <input
                                    type="text"
                                    value={newField.label}
                                    onChange={(e) => setNewField((p) => ({ ...p, label: e.target.value }))}
                                    placeholder="Label"
                                    className="px-2.5 py-1 text-[12px] border border-[var(--border-color)] rounded-[4px] bg-[var(--surface-card)]"
                                />
                                <input
                                    type="text"
                                    value={newField.key}
                                    onChange={(e) => setNewField((p) => ({ ...p, key: e.target.value }))}
                                    placeholder="key_name"
                                    className="px-2.5 py-1 text-[12px] border border-[var(--border-color)] rounded-[4px] bg-[var(--surface-card)]"
                                />
                            </div>
                            <button
                                type="submit"
                                disabled={saving}
                                className="px-3 py-1 text-[12px] font-medium text-white bg-[var(--accent-primary)] rounded-[4px] cursor-pointer"
                            >
                                Save Manual Field
                            </button>
                        </form>
                    )}

                    <div className="relative">
                        <Search
                            size={13}
                            className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-secondary)]"
                        />
                        <input
                            type="search"
                            value={fieldSearch}
                            onChange={(e) => setFieldSearch(e.target.value)}
                            placeholder="Search fields..."
                            className="w-full h-8 pl-8 pr-3 rounded-[6px] border border-[var(--border-color)] bg-[var(--surface-page)] text-[12px]"
                        />
                    </div>

                    {/* Field Cards */}
                    <div className="space-y-1.5 max-h-60 overflow-y-auto pr-1">
                        {filteredFields.length === 0 ? (
                            <div className="py-4 text-[12px] text-[var(--text-secondary)] text-center">
                                No fields in this category.
                            </div>
                        ) : (
                            filteredFields.map((f) => {
                                const active = selectedFieldId === f.id;
                                return (
                                    <button
                                        key={f.id}
                                        type="button"
                                        onClick={() => setSelectedFieldId(f.id)}
                                        className={`w-full text-left px-3 py-2 rounded-[6px] border transition-colors cursor-pointer ${
                                            active
                                                ? "bg-[var(--surface-muted)] border-[var(--text-muted)]"
                                                : "bg-[var(--surface-card)] border-[var(--border-color)] hover:bg-[var(--surface-sidebar)]"
                                        }`}
                                    >
                                        <div className="flex items-center justify-between">
                                            <span className="text-[13px] font-medium text-[var(--text-primary)]">
                                                {f.label}
                                            </span>
                                            <span className="text-[11px] text-[var(--text-secondary)]">
                                                {f.field_type}
                                            </span>
                                        </div>
                                        <div className="flex items-center justify-between mt-0.5 text-[11px] text-[var(--text-secondary)]">
                                            <span>{f.required ? "Required" : "Optional"}</span>
                                            <span style={{ fontFamily: "var(--font-mono)" }}>{f.key}</span>
                                        </div>
                                    </button>
                                );
                            })
                        )}
                    </div>

                    {/* Field Configuration */}
                    {selectedField && (
                        <form
                            onSubmit={handleSaveField}
                            className="pt-4 border-t border-[var(--border-color)] space-y-3"
                        >
                            <div className="flex items-center justify-between">
                                <h3 className="text-[13px] font-semibold text-[var(--text-primary)] m-0">
                                    Field configuration
                                </h3>
                                <span className="px-2 py-0.5 rounded-full bg-[var(--success-soft)] text-[#1B432A] text-[11px] font-medium">
                                    {classifyField(selectedField)}
                                </span>
                            </div>

                            <div className="grid grid-cols-2 gap-2">
                                <label className="flex flex-col gap-1 text-[11px] text-[var(--text-secondary)]">
                                    Field name
                                    <input
                                        type="text"
                                        value={form.label}
                                        disabled={isPublished || !canEdit}
                                        onChange={(e) => setForm((p) => ({ ...p, label: e.target.value }))}
                                        placeholder="Label"
                                        className="px-2.5 py-1.5 text-[13px] text-[var(--text-primary)] border border-[var(--border-color)] rounded-[6px] bg-[var(--surface-page)]"
                                    />
                                </label>
                                <label className="flex flex-col gap-1 text-[11px] text-[var(--text-secondary)]">
                                    Field type
                                    <select
                                        value={form.field_type}
                                        disabled={isPublished || !canEdit}
                                        onChange={(e) => setForm((p) => ({ ...p, field_type: e.target.value }))}
                                        className="px-2.5 py-1.5 text-[13px] text-[var(--text-primary)] border border-[var(--border-color)] rounded-[6px] bg-[var(--surface-page)]"
                                    >
                                        {FIELD_TYPES.map((t) => (
                                            <option key={t} value={t}>
                                                {t}
                                            </option>
                                        ))}
                                    </select>
                                </label>
                            </div>

                            <label className="flex flex-col gap-1 text-[11px] text-[var(--text-secondary)]">
                                Field key
                                <input
                                    type="text"
                                    value={form.key}
                                    disabled={isPublished || !canEdit}
                                    onChange={(e) => setForm((p) => ({ ...p, key: e.target.value }))}
                                    className="px-2.5 py-1.5 text-[13px] text-[var(--text-primary)] border border-[var(--border-color)] rounded-[6px] bg-[var(--surface-page)]"
                                />
                            </label>

                            <label className="flex items-center gap-2 text-[12px] text-[var(--text-primary)]">
                                <input
                                    type="checkbox"
                                    checked={form.required}
                                    disabled={isPublished || !canEdit}
                                    onChange={(e) => setForm((p) => ({ ...p, required: e.target.checked }))}
                                />
                                Required: {form.required ? "Yes" : "No"}
                            </label>

                            {canEdit && !isPublished && (
                                <div className="flex items-center justify-between pt-2">
                                    <button
                                        type="button"
                                        disabled={saving}
                                        onClick={handleDeleteField}
                                        className="px-3 py-1.5 rounded-[6px] border border-[var(--border-color)] text-[12px] font-medium text-[var(--danger)] hover:bg-[var(--danger-soft)] cursor-pointer"
                                    >
                                        Remove Field
                                    </button>
                                    <button
                                        type="submit"
                                        disabled={saving}
                                        className="px-3.5 py-1.5 rounded-[6px] bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-white text-[12px] font-medium cursor-pointer"
                                    >
                                        Save Field
                                    </button>
                                </div>
                            )}
                        </form>
                    )}
                </aside>

                {/* Right Pane (~62% -> 7 cols) */}
                <section className="lg:col-span-7 bg-[var(--surface-page)] p-5 flex flex-col gap-4">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
                        <div className="text-[var(--text-secondary)]">
                            Live Document Preview · {template?.format || "DOCX"} •{" "}
                            <span className="font-medium text-[var(--text-primary)]">
                                {selectedField
                                    ? `Highlighted: ${selectedField.label} (Page ${currentPage})`
                                    : "No field selected"}
                            </span>
                        </div>
                        <div className="flex items-center gap-1.5">
                            <button
                                type="button"
                                onClick={() => setZoom((z) => Math.max(50, z - 10))}
                                className="p-1 bg-[var(--surface-card)] border border-[var(--border-color)] rounded-[4px] cursor-pointer"
                                aria-label="Zoom out"
                            >
                                <ZoomOut size={13} />
                            </button>
                            <span
                                className="px-2 tabular-nums"
                                style={{ fontFamily: "var(--font-mono)" }}
                            >
                                {zoom}%
                            </span>
                            <button
                                type="button"
                                onClick={() => setZoom((z) => Math.min(200, z + 10))}
                                className="p-1 bg-[var(--surface-card)] border border-[var(--border-color)] rounded-[4px] cursor-pointer"
                                aria-label="Zoom in"
                            >
                                <ZoomIn size={13} />
                            </button>
                        </div>
                    </div>

                    <div className="relative flex-1 min-h-[540px] bg-[var(--surface-card)] border border-[var(--border-color)] rounded-[6px] shadow-[var(--shadow-paper)] overflow-hidden">
                        {sourceInfo?.url ? (
                            <>
                                <DocumentPreviewer
                                    url={sourceInfo.url}
                                    contentType={sourceInfo.content_type}
                                    fileName={sourceInfo.file_name}
                                />
                                {(() => {
                                    const m = selectedField?.document_mapping;
                                    const box =
                                        m?.bbox ||
                                        m?.rect ||
                                        (typeof m?.x0 === "number" &&
                                        typeof m?.y0 === "number" &&
                                        typeof m?.x1 === "number" &&
                                        typeof m?.y1 === "number"
                                            ? [m.x0, m.y0, m.x1, m.y1]
                                            : null);
                                    if (!Array.isArray(box) || box.length < 4 || !m?.pageWidth || !m?.pageHeight) {
                                        return null;
                                    }
                                    const [x0, y0, x1, y1] = box;
                                    const scale = zoom / 100;
                                    return (
                                        <div
                                            data-testid="pdf-highlight-overlay"
                                            style={{
                                                position: "absolute",
                                                left: `${(x0 / m.pageWidth) * 100 * scale}%`,
                                                top: `${(y0 / m.pageHeight) * 100 * scale}%`,
                                                width: `${((x1 - x0) / m.pageWidth) * 100 * scale}%`,
                                                height: `${((y1 - y0) / m.pageHeight) * 100 * scale}%`,
                                                border: "2px solid var(--accent-primary)",
                                                backgroundColor: "rgba(82, 107, 88, 0.16)",
                                                pointerEvents: "none",
                                            }}
                                        />
                                    );
                                })()}
                            </>
                        ) : (
                            <div className="h-[540px] flex items-center justify-center text-[13px] text-[var(--text-secondary)]">
                                No source document attached to this template version yet.
                            </div>
                        )}
                    </div>
                </section>
            </div>
        </div>
    );
}
