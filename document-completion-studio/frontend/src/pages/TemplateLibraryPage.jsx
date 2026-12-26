import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Plus, Search } from "lucide-react";
import { smartDocumentService, errorMessage } from "../services";
import { useAuth } from "../hooks/useAuth";
import { Alert } from "../components/Alert";

const FORMAT_FILTERS = [
    { key: "ALL", label: "All formats" },
    { key: "DOCX", label: "DOCX" },
    { key: "PDF", label: "PDF" },
];

const STATUS_FILTERS = [
    { key: "ALL", label: "All" },
    { key: "DRAFT", label: "Draft" },
    { key: "PUBLISHED", label: "Published" },
    { key: "ARCHIVED", label: "Archived" },
];

function formatType(raw) {
    if (!raw) return "DOCX";
    return raw.toUpperCase().includes("PDF") ? "PDF" : "DOCX";
}

function statusPill(status) {
    const s = (status || "DRAFT").toUpperCase();
    if (s === "PUBLISHED") {
        return {
            label: "Published",
            cls: "bg-[var(--success-soft)] text-[#1B432A]",
            dot: "bg-[var(--success)]",
        };
    }
    if (s === "ARCHIVED") {
        return {
            label: "Archived",
            cls: "bg-[var(--surface-muted)] text-[var(--text-secondary)]",
            dot: "bg-[var(--text-muted)]",
        };
    }
    return {
        label: "Draft",
        cls: "bg-[var(--warning-soft)] text-[#6C3718]",
        dot: "bg-[var(--warning)]",
    };
}

function formatDate(iso) {
    if (!iso) return "—";
    try {
        return new Date(iso).toLocaleDateString("en-US", {
            month: "short",
            day: "numeric",
            year: "numeric",
        });
    } catch {
        return "—";
    }
}

export function TemplateLibraryPage() {
    const navigate = useNavigate();
    const { user } = useAuth();
    const canMutate = user?.platformRole !== "VIEWER";

    const [templates, setTemplates] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [feedback, setFeedback] = useState("");
    const [search, setSearch] = useState("");
    const [formatFilter, setFormatFilter] = useState("ALL");
    const [statusFilter, setStatusFilter] = useState("ALL");
    const [busyId, setBusyId] = useState("");

    const [showCreate, setShowCreate] = useState(false);
    const [newName, setNewName] = useState("");
    const [newDesc, setNewDesc] = useState("");
    const [newFormat, setNewFormat] = useState("DOCX");
    const [newFile, setNewFile] = useState(null);
    const [uploading, setUploading] = useState(false);

    const loadTemplates = useCallback(async () => {
        setLoading(true);
        setError("");
        try {
            const items = await smartDocumentService.listStudioTemplates();
            setTemplates(items || []);
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        void loadTemplates();
    }, [loadTemplates]);

    const filtered = useMemo(() => {
        const q = search.trim().toLowerCase();
        return templates.filter((t) => {
            const fmt = formatType(t.format);
            if (formatFilter !== "ALL" && fmt !== formatFilter) return false;
            if (statusFilter !== "ALL" && (t.status || "DRAFT").toUpperCase() !== statusFilter) {
                return false;
            }
            if (
                q &&
                !(t.name || "").toLowerCase().includes(q) &&
                !(t.description || "").toLowerCase().includes(q)
            ) {
                return false;
            }
            return true;
        });
    }, [templates, search, formatFilter, statusFilter]);

    const handleCreateTemplate = async (e) => {
        e.preventDefault();
        if (!newName.trim() || !newFile) {
            setError("Template name and DOCX/PDF file are required.");
            return;
        }
        setUploading(true);
        setError("");
        try {
            const created = await smartDocumentService.uploadStudioTemplateSource(
                newFormat,
                newName.trim(),
                newDesc.trim(),
                newFile
            );
            setShowCreate(false);
            navigate(`/workspace/templates/${created.id}/edit`);
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setUploading(false);
        }
    };

    const handleDuplicate = async (tpl) => {
        setBusyId(tpl.id);
        setError("");
        setFeedback("");
        try {
            const dup = await smartDocumentService.duplicateStudioTemplate(tpl.id);
            setFeedback(`Duplicated "${tpl.name}" as "${dup.name}" (Draft).`);
            await loadTemplates();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setBusyId("");
        }
    };

    const handleArchive = async (tpl) => {
        if (!window.confirm(`Archive template "${tpl.name}"?`)) return;
        setBusyId(tpl.id);
        setError("");
        setFeedback("");
        try {
            await smartDocumentService.archiveStudioTemplate(tpl.id);
            setFeedback(`Archived "${tpl.name}".`);
            await loadTemplates();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setBusyId("");
        }
    };

    return (
        <div className="max-w-6xl w-full flex flex-col gap-6 pb-16">
            {/* Header */}
            <div className="flex flex-wrap items-end justify-between gap-4">
                <div className="flex flex-col gap-1">
                    <h1
                        className="text-[24px] leading-[30px] font-medium tracking-[-0.25px] text-[var(--text-primary)] m-0"
                        style={{ fontFamily: "var(--font-display)" }}
                    >
                        Template Studio
                    </h1>
                    <p className="text-[13.5px] leading-[20px] text-[var(--text-secondary)] m-0">
                        Create and manage reusable document templates.
                    </p>
                </div>
                {canMutate && (
                    <button
                        type="button"
                        onClick={() => setShowCreate((v) => !v)}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-[6px] bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-white text-[13px] font-medium transition-colors cursor-pointer"
                    >
                        <Plus size={15} strokeWidth={1.75} />
                        <span>Create Template</span>
                    </button>
                )}
            </div>

            {/* Canvas-level Filter Row */}
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="relative flex-1 min-w-[260px] max-w-md">
                    <Search
                        size={14}
                        strokeWidth={1.75}
                        className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--text-secondary)] pointer-events-none"
                    />
                    <input
                        type="search"
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                        placeholder="Search templates by name..."
                        className="w-full h-9 pl-9 pr-3 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-secondary)] focus:outline-none focus:border-[var(--accent-primary)]"
                    />
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    <div
                        role="group"
                        aria-label="Format filter"
                        className="inline-flex items-center gap-0.5 bg-[var(--surface-sidebar)] p-0.5 rounded-[6px] border border-[var(--border-color)]"
                    >
                        {FORMAT_FILTERS.map((fmt) => {
                            const active = formatFilter === fmt.key;
                            return (
                                <button
                                    key={fmt.key}
                                    type="button"
                                    onClick={() => setFormatFilter(fmt.key)}
                                    className={`px-2.5 py-1 rounded-[4px] text-[12px] font-medium transition-colors cursor-pointer ${
                                        active
                                            ? "bg-[var(--surface-muted)] text-[var(--text-primary)]"
                                            : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                                    }`}
                                >
                                    {fmt.label}
                                </button>
                            );
                        })}
                    </div>

                    <div
                        role="group"
                        aria-label="Status filter"
                        className="inline-flex items-center gap-0.5 bg-[var(--surface-sidebar)] p-0.5 rounded-[6px] border border-[var(--border-color)]"
                    >
                        {STATUS_FILTERS.map((st) => {
                            const active = statusFilter === st.key;
                            return (
                                <button
                                    key={st.key}
                                    type="button"
                                    onClick={() => setStatusFilter(st.key)}
                                    className={`px-2.5 py-1 rounded-[4px] text-[12px] font-medium transition-colors cursor-pointer ${
                                        active
                                            ? "bg-[var(--surface-muted)] text-[var(--text-primary)]"
                                            : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                                    }`}
                                >
                                    {st.label}
                                </button>
                            );
                        })}
                    </div>
                </div>
            </div>

            {error && <Alert type="error" message={error} />}
            {feedback && <Alert type="success" message={feedback} />}

            {showCreate && canMutate && (
                <section className="rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] p-5">
                    <h2 className="text-[14px] font-semibold text-[var(--text-primary)] mb-3">
                        Create template from document
                    </h2>
                    <form onSubmit={handleCreateTemplate} className="space-y-3 max-w-xl">
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                            <input
                                type="text"
                                value={newName}
                                onChange={(e) => setNewName(e.target.value)}
                                placeholder="Template name"
                                className="px-3 py-1.5 text-[13px] border border-[var(--border-color)] rounded-[6px] bg-[var(--surface-page)]"
                            />
                            <select
                                value={newFormat}
                                onChange={(e) => setNewFormat(e.target.value)}
                                className="px-3 py-1.5 text-[13px] border border-[var(--border-color)] rounded-[6px] bg-[var(--surface-page)]"
                            >
                                <option value="DOCX">DOCX</option>
                                <option value="FILLABLE_PDF">PDF</option>
                            </select>
                        </div>
                        <input
                            type="text"
                            value={newDesc}
                            onChange={(e) => setNewDesc(e.target.value)}
                            placeholder="Optional description"
                            className="w-full px-3 py-1.5 text-[13px] border border-[var(--border-color)] rounded-[6px] bg-[var(--surface-page)]"
                        />
                        <input
                            type="file"
                            accept=".docx,.pdf"
                            onChange={(e) => setNewFile(e.target.files?.[0] || null)}
                            className="block text-[13px] text-[var(--text-secondary)]"
                        />
                        <div className="flex items-center gap-2">
                            <button
                                type="submit"
                                disabled={uploading}
                                className="px-4 py-1.5 text-[13px] font-medium text-white bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] rounded-[6px] cursor-pointer"
                            >
                                {uploading ? "Uploading..." : "Upload & discover fields"}
                            </button>
                            <button
                                type="button"
                                onClick={() => setShowCreate(false)}
                                className="px-3 py-1.5 text-[13px] border border-[var(--border-color)] rounded-[6px] cursor-pointer"
                            >
                                Cancel
                            </button>
                        </div>
                    </form>
                </section>
            )}

            {/* Monospace count */}
            <div className="flex flex-col gap-2">
                <span
                    className="text-[12px] text-[var(--text-secondary)] tabular-nums"
                    style={{ fontFamily: "var(--font-mono)" }}
                >
                    {filtered.length} {filtered.length === 1 ? "template" : "templates"}
                </span>

                {/* Table */}
                <div className="rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                        <thead>
                            <tr className="border-b border-[var(--border-color)] bg-[var(--surface-sidebar)]">
                                <th className="py-2.5 px-4 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Template name
                                </th>
                                <th className="py-2.5 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Format
                                </th>
                                <th className="py-2.5 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Fields detected
                                </th>
                                <th className="py-2.5 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Version
                                </th>
                                <th className="py-2.5 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Status
                                </th>
                                <th className="py-2.5 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Last modified
                                </th>
                                <th className="py-2.5 px-4 text-[12px] font-medium text-[var(--text-secondary)] text-right">
                                    Actions
                                </th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border-color)]">
                            {loading ? (
                                <tr>
                                    <td
                                        colSpan={7}
                                        className="py-8 px-4 text-[13px] text-[var(--text-secondary)] text-center"
                                    >
                                        Loading templates...
                                    </td>
                                </tr>
                            ) : filtered.length === 0 ? (
                                <tr>
                                    <td
                                        colSpan={7}
                                        className="py-8 px-4 text-[13px] text-[var(--text-secondary)] text-center"
                                    >
                                        No templates match your current filters.
                                    </td>
                                </tr>
                            ) : (
                                filtered.map((tpl) => {
                                    const fmt = formatType(tpl.format);
                                    const pill = statusPill(tpl.status);
                                    return (
                                        <tr
                                            key={tpl.id}
                                            className="hover:bg-[var(--surface-sidebar)] transition-colors"
                                        >
                                            <td className="py-3.5 px-4">
                                                <div className="font-semibold text-[13px] text-[var(--text-primary)]">
                                                    {tpl.name}
                                                </div>
                                                {tpl.description && (
                                                    <div className="text-[12px] text-[var(--text-secondary)] truncate max-w-xs">
                                                        {tpl.description}
                                                    </div>
                                                )}
                                            </td>
                                            <td className="py-3.5 px-3">
                                                <span
                                                    className="inline-flex items-center px-2 py-0.5 rounded-[4px] bg-[var(--surface-muted)] border border-[var(--border-color)] text-[11px] text-[var(--text-secondary)]"
                                                    style={{ fontFamily: "var(--font-mono)" }}
                                                >
                                                    {fmt}
                                                </span>
                                            </td>
                                            <td className="py-3.5 px-3">
                                                <span
                                                    className="text-[12px] text-[var(--text-primary)] tabular-nums"
                                                    style={{ fontFamily: "var(--font-mono)" }}
                                                >
                                                    {tpl.field_count ?? "—"}
                                                </span>
                                            </td>
                                            <td className="py-3.5 px-3">
                                                <span
                                                    className="text-[12px] text-[var(--text-secondary)] tabular-nums"
                                                    style={{ fontFamily: "var(--font-mono)" }}
                                                >
                                                    {tpl.version_number ? `v${tpl.version_number}` : "v1.0"}
                                                </span>
                                            </td>
                                            <td className="py-3.5 px-3">
                                                <span
                                                    className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[12px] font-medium ${pill.cls}`}
                                                >
                                                    <span className={`w-1.5 h-1.5 rounded-full ${pill.dot}`} />
                                                    {pill.label}
                                                </span>
                                            </td>
                                            <td className="py-3.5 px-3">
                                                <span className="text-[12px] text-[var(--text-secondary)] tabular-nums">
                                                    {formatDate(tpl.updated_at)}
                                                </span>
                                            </td>
                                            <td className="py-3.5 px-4 text-right">
                                                <div className="inline-flex items-center gap-3 text-[12px] font-medium">
                                                    <button
                                                        type="button"
                                                        onClick={() =>
                                                            navigate(`/workspace/templates/${tpl.id}/edit`)
                                                        }
                                                        className="text-[var(--text-primary)] hover:text-[var(--accent-primary)] cursor-pointer"
                                                    >
                                                        Open
                                                    </button>
                                                    {canMutate && (
                                                        <>
                                                            <button
                                                                type="button"
                                                                disabled={busyId === tpl.id}
                                                                onClick={() => handleDuplicate(tpl)}
                                                                className="text-[var(--text-primary)] hover:text-[var(--accent-primary)] cursor-pointer"
                                                            >
                                                                Duplicate
                                                            </button>
                                                            {tpl.status !== "ARCHIVED" && (
                                                                <button
                                                                    type="button"
                                                                    disabled={busyId === tpl.id}
                                                                    onClick={() => handleArchive(tpl)}
                                                                    className="text-[var(--text-primary)] hover:text-[var(--danger)] cursor-pointer"
                                                                >
                                                                    Archive
                                                                </button>
                                                            )}
                                                        </>
                                                    )}
                                                </div>
                                            </td>
                                        </tr>
                                    );
                                })
                            )}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    );
}
