import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
    AlertTriangle,
    CheckCircle2,
    ChevronRight,
    FileText,
    MoreHorizontal,
    Search,
} from "lucide-react";
import { smartDocumentService, errorMessage } from "../services";
import { useAuth } from "../hooks/useAuth";
import { Alert } from "../components/Alert";

const FILTER_TABS = [
    { key: "all", label: "All" },
    { key: "Draft", label: "Draft" },
    { key: "In Review", label: "In Review" },
    { key: "Ready", label: "Ready" },
    { key: "Completed", label: "Completed" },
];

function mapSessionStatus(raw) {
    switch ((raw || "").toUpperCase()) {
        case "IN_PROGRESS":
            return "Draft";
        case "IN_REVIEW":
            return "In Review";
        case "READY":
            return "Ready";
        case "FINALIZED":
        case "COMPLETED":
            return "Completed";
        default:
            return "Draft";
    }
}

function statusBadgeClass(label) {
    switch (label) {
        case "Completed":
            return "bg-[var(--success-soft)] text-[#1B432A]";
        case "Ready":
            return "bg-[var(--surface-insert)] text-[#1E3525]";
        case "In Review":
            return "bg-[var(--warning-soft)] text-[#6C3718]";
        default:
            return "bg-[var(--surface-muted)] text-[var(--text-primary)] border border-[var(--border-color)]";
    }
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

function formatShortTime(iso) {
    if (!iso) return "—";
    try {
        const d = new Date(iso);
        const now = new Date();
        const sameDay = d.toDateString() === now.toDateString();
        if (sameDay) {
            return d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
        }
        return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
    } catch {
        return "—";
    }
}

function formatType(raw) {
    if (!raw) return "DOCX";
    return raw.toUpperCase().includes("PDF") ? "PDF" : "DOCX";
}

export function SmartDocumentsPage() {
    const navigate = useNavigate();
    const { user } = useAuth();

    const [sessions, setSessions] = useState([]);
    const [templates, setTemplates] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [search, setSearch] = useState("");
    const [statusFilter, setStatusFilter] = useState("all");
    const [showAllPending, setShowAllPending] = useState(false);
    const [showAllDocs, setShowAllDocs] = useState(false);

    const loadDashboard = useCallback(async () => {
        setLoading(true);
        setError("");
        try {
            const [sessItems, tplItems] = await Promise.all([
                smartDocumentService.listStudioSessions(),
                smartDocumentService.listStudioTemplates().catch(() => []),
            ]);
            setSessions(sessItems || []);
            setTemplates(tplItems || []);
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        void loadDashboard();
    }, [loadDashboard]);

    const normalizedSessions = useMemo(
        () =>
            sessions.map((s) => ({
                ...s,
                title: s.template_name || "Untitled document",
                typeLabel: formatType(s.template_format),
                statusLabel: mapSessionStatus(s.status),
                editorLabel: s.user_id === user?.id ? (user?.email || "You") : "Team member",
            })),
        [sessions, user]
    );

    const pendingItems = useMemo(
        () =>
            normalizedSessions.filter(
                (s) =>
                    s.statusLabel === "Draft" ||
                    s.statusLabel === "In Review" ||
                    s.statusLabel === "Ready"
            ),
        [normalizedSessions]
    );

    const visiblePending = showAllPending ? pendingItems : pendingItems.slice(0, 3);

    const filteredDocs = useMemo(() => {
        const q = search.trim().toLowerCase();
        return normalizedSessions.filter((s) => {
            if (statusFilter !== "all" && s.statusLabel !== statusFilter) return false;
            if (
                q &&
                !s.title.toLowerCase().includes(q) &&
                !s.editorLabel.toLowerCase().includes(q) &&
                !s.id.toLowerCase().includes(q)
            ) {
                return false;
            }
            return true;
        });
    }, [normalizedSessions, search, statusFilter]);

    const visibleDocs = showAllDocs ? filteredDocs : filteredDocs.slice(0, 6);

    const activityItems = useMemo(() => {
        const entries = [];
        for (const s of normalizedSessions) {
            entries.push({
                id: `sess-${s.id}`,
                actor: s.editorLabel,
                title:
                    s.statusLabel === "Completed"
                        ? "finalized document"
                        : "updated draft",
                detail: `${s.title} (${s.statusLabel})`,
                ts: s.updated_at,
                dotColor:
                    s.statusLabel === "Completed"
                        ? "bg-[var(--success)]"
                        : s.statusLabel === "In Review"
                        ? "bg-[var(--warning)]"
                        : "bg-[var(--accent-primary)]",
                isSystem: false,
            });
        }
        for (const t of templates) {
            entries.push({
                id: `tpl-${t.id}`,
                actor: "Template",
                title: `${formatType(t.format)} template updated`,
                detail: `${t.name} (${(t.status || "DRAFT").toLowerCase()})`,
                ts: t.updated_at,
                dotColor: "bg-[var(--text-muted)]",
                isSystem: true,
            });
        }
        return entries
            .sort((a, b) => new Date(b.ts || 0).getTime() - new Date(a.ts || 0).getTime())
            .slice(0, 4);
    }, [normalizedSessions, templates]);

    const quickTemplates = useMemo(() => templates.slice(0, 3), [templates]);

    return (
        <div className="max-w-6xl w-full flex flex-col gap-8 pb-16">
            {/* Page Header: Left-aligned Heading + Practical Description */}
            <div className="flex flex-col gap-1 pb-4 border-b border-[var(--border-color)]">
                <h1
                    className="text-[24px] leading-[30px] font-medium tracking-[-0.25px] text-[var(--text-primary)] m-0"
                    style={{ fontFamily: "var(--font-display)" }}
                >
                    Workspace
                </h1>
                <p className="text-[13.5px] leading-[20px] text-[var(--text-secondary)] m-0">
                    Manage documents, continue drafts and review pending changes.
                </p>
            </div>

            {error && <Alert type="error" message={error} />}

            {/* SECTION 1: PENDING ATTENTION */}
            <section aria-labelledby="heading-attention" className="flex flex-col gap-2">
                <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                        <h2
                            id="heading-attention"
                            className="text-[14px] leading-[20px] font-semibold tracking-[-0.1px] text-[var(--text-primary)] m-0"
                        >
                            Pending attention
                        </h2>
                        <span
                            className="text-[12px] leading-[16px] text-[var(--warning)] bg-[var(--warning-soft)] px-2 py-0.5 rounded-full tabular-nums"
                            style={{ fontFamily: "var(--font-mono)" }}
                        >
                            {pendingItems.length} {pendingItems.length === 1 ? "item" : "items"}
                        </span>
                    </div>
                    {pendingItems.length > 3 && (
                        <button
                            type="button"
                            onClick={() => setShowAllPending((v) => !v)}
                            className="text-[12px] font-medium text-[var(--accent-primary)] hover:underline cursor-pointer"
                        >
                            {showAllPending ? "Show fewer" : "View all pending"}
                        </button>
                    )}
                </div>

                <div className="rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] divide-y divide-[var(--border-color)]">
                    {loading ? (
                        <div className="px-4 py-4 text-[13px] text-[var(--text-secondary)]">
                            Checking pending items...
                        </div>
                    ) : visiblePending.length === 0 ? (
                        <div className="px-4 py-4 text-[13px] text-[var(--text-secondary)]">
                            No items currently require attention.
                        </div>
                    ) : (
                        visiblePending.map((item) => {
                            const isReady = item.statusLabel === "Ready";
                            return (
                                <button
                                    key={item.id}
                                    type="button"
                                    onClick={() =>
                                        navigate(`/workspace/smart-documents/sessions/${item.id}`)
                                    }
                                    className="w-full text-left px-4 py-3 flex flex-wrap items-center justify-between gap-4 hover:bg-[var(--surface-muted)] transition-colors cursor-pointer"
                                >
                                    <div className="flex items-start gap-2.5 min-w-0">
                                        {isReady ? (
                                            <CheckCircle2
                                                size={15}
                                                strokeWidth={1.75}
                                                className="text-[var(--success)] mt-0.5 shrink-0"
                                            />
                                        ) : (
                                            <AlertTriangle
                                                size={15}
                                                strokeWidth={1.75}
                                                className="text-[var(--warning)] mt-0.5 shrink-0"
                                            />
                                        )}
                                        <div className="flex flex-col gap-0.5 min-w-0">
                                            <span className="text-[13px] font-medium text-[var(--text-primary)]">
                                                {item.title}
                                            </span>
                                            <span className="text-[12px] text-[var(--text-secondary)]">
                                                {item.typeLabel} · Status: {item.statusLabel} · Updated {formatDate(item.updated_at)}
                                            </span>
                                        </div>
                                    </div>
                                    <span className="inline-flex items-center gap-1 text-[12px] font-medium text-[var(--accent-primary)] shrink-0">
                                        <span>{isReady ? "Final approval" : "Review draft"}</span>
                                        <ChevronRight size={13} strokeWidth={1.75} />
                                    </span>
                                </button>
                            );
                        })
                    )}
                </div>
            </section>

            {/* SECTION 2: RECENT DOCUMENTS TABLE */}
            <section aria-labelledby="heading-recent-docs" className="flex flex-col gap-2">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <h2
                        id="heading-recent-docs"
                        className="text-[14px] leading-[20px] font-semibold tracking-[-0.1px] text-[var(--text-primary)] m-0"
                    >
                        Recent documents
                    </h2>

                    <div className="flex flex-wrap items-center gap-2">
                        <div className="relative">
                            <Search
                                size={13}
                                strokeWidth={1.75}
                                className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-secondary)] pointer-events-none"
                            />
                            <input
                                id="doc-search-input"
                                type="search"
                                value={search}
                                onChange={(e) => setSearch(e.target.value)}
                                placeholder="Filter documents..."
                                aria-label="Filter documents by name or editor"
                                className="h-7 w-48 pl-7 pr-2 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] text-[12px] text-[var(--text-primary)] placeholder:text-[var(--text-secondary)] focus:outline-none focus:border-[var(--accent-primary)]"
                            />
                        </div>

                        <div
                            role="tablist"
                            aria-label="Filter documents by status"
                            className="flex items-center gap-1 bg-[var(--surface-sidebar)] p-0.5 rounded-[6px] border border-[var(--border-color)]"
                        >
                            {FILTER_TABS.map((tab) => {
                                const active = statusFilter === tab.key;
                                return (
                                    <button
                                        key={tab.key}
                                        type="button"
                                        role="tab"
                                        aria-selected={active}
                                        onClick={() => setStatusFilter(tab.key)}
                                        className={`h-6 px-2 rounded-[4px] text-[12px] font-medium transition-colors cursor-pointer ${
                                            active
                                                ? "bg-[var(--accent-primary)] text-white"
                                                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                                        }`}
                                    >
                                        {tab.label}
                                    </button>
                                );
                            })}
                        </div>
                    </div>
                </div>

                <div className="rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                        <thead>
                            <tr className="border-b border-[var(--border-color)] bg-[var(--surface-sidebar)]">
                                <th className="py-2 px-4 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Document name
                                </th>
                                <th className="py-2 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Type
                                </th>
                                <th className="py-2 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Last modified
                                </th>
                                <th className="py-2 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Status
                                </th>
                                <th className="py-2 px-3 text-[12px] font-medium text-[var(--text-secondary)]">
                                    Last editor
                                </th>
                                <th className="py-2 px-4 text-[12px] font-medium text-[var(--text-secondary)] text-right">
                                    Actions
                                </th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border-color)]">
                            {loading ? (
                                <tr>
                                    <td
                                        colSpan={6}
                                        className="py-6 px-4 text-[13px] text-[var(--text-secondary)] text-center"
                                    >
                                        Loading documents...
                                    </td>
                                </tr>
                            ) : visibleDocs.length === 0 ? (
                                <tr>
                                    <td
                                        colSpan={6}
                                        className="py-6 px-4 text-[13px] text-[var(--text-secondary)] text-center"
                                    >
                                        No documents match your current filters.
                                    </td>
                                </tr>
                            ) : (
                                visibleDocs.map((doc) => (
                                    <tr
                                        key={doc.id}
                                        className="hover:bg-[var(--surface-sidebar)] transition-colors"
                                    >
                                        <td className="py-3 px-4">
                                            <div className="flex items-center gap-2">
                                                <FileText
                                                    size={15}
                                                    strokeWidth={1.5}
                                                    className="text-[var(--accent-primary)] shrink-0"
                                                />
                                                <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                                                    {doc.title}
                                                </span>
                                            </div>
                                        </td>
                                        <td className="py-3 px-3">
                                            <span
                                                className="text-[12px] text-[var(--text-secondary)]"
                                                style={{ fontFamily: "var(--font-mono)" }}
                                            >
                                                {doc.typeLabel}
                                            </span>
                                        </td>
                                        <td className="py-3 px-3">
                                            <span className="text-[12px] text-[var(--text-secondary)] tabular-nums">
                                                {formatDate(doc.updated_at)}
                                            </span>
                                        </td>
                                        <td className="py-3 px-3">
                                            <span
                                                className={`inline-flex items-center px-2 py-0.5 rounded-full text-[12px] font-medium ${statusBadgeClass(
                                                    doc.statusLabel
                                                )}`}
                                            >
                                                {doc.statusLabel}
                                            </span>
                                        </td>
                                        <td className="py-3 px-3">
                                            <span className="text-[12px] text-[var(--text-primary)]">
                                                {doc.editorLabel}
                                            </span>
                                        </td>
                                        <td className="py-3 px-4 text-right">
                                            <div className="inline-flex items-center gap-1">
                                                <button
                                                    type="button"
                                                    onClick={() =>
                                                        navigate(
                                                            `/workspace/smart-documents/sessions/${doc.id}`
                                                        )
                                                    }
                                                    className="h-7 px-2 rounded-[6px] text-[12px] font-medium text-[var(--accent-primary)] hover:bg-[var(--surface-muted)] cursor-pointer"
                                                >
                                                    Open
                                                </button>
                                                <button
                                                    type="button"
                                                    aria-label={`More actions for ${doc.title}`}
                                                    onClick={() =>
                                                        navigate(
                                                            `/workspace/smart-documents/sessions/${doc.id}`
                                                        )
                                                    }
                                                    className="h-7 w-7 inline-flex items-center justify-center rounded-[6px] text-[var(--text-secondary)] hover:bg-[var(--surface-muted)] cursor-pointer"
                                                >
                                                    <MoreHorizontal size={14} strokeWidth={1.5} />
                                                </button>
                                            </div>
                                        </td>
                                    </tr>
                                ))
                            )}
                        </tbody>
                    </table>
                    <div className="px-4 py-2 border-t border-[var(--border-color)] bg-[var(--surface-sidebar)] flex items-center justify-between gap-4">
                        <span className="text-[12px] text-[var(--text-secondary)] tabular-nums">
                            Showing {visibleDocs.length} of {filteredDocs.length} documents
                        </span>
                        {filteredDocs.length > 6 && (
                            <button
                                type="button"
                                onClick={() => setShowAllDocs((v) => !v)}
                                className="text-[12px] font-medium text-[var(--accent-primary)] hover:underline cursor-pointer"
                            >
                                {showAllDocs ? "Show fewer" : "View all documents"}
                            </button>
                        )}
                    </div>
                </div>
            </section>

            {/* SECTION 3 & 4: COMPACT TEMPLATES + RECENT ACTIVITY */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 pt-2 border-t border-[var(--border-color)]">
                {/* Frequently Used Templates */}
                <section aria-labelledby="heading-templates" className="flex flex-col gap-2">
                    <div className="flex items-center justify-between gap-2">
                        <h2
                            id="heading-templates"
                            className="text-[14px] leading-[20px] font-semibold tracking-[-0.1px] text-[var(--text-primary)] m-0"
                        >
                            Templates
                        </h2>
                        <Link
                            to="/workspace/templates"
                            className="text-[12px] font-medium text-[var(--accent-primary)] hover:underline"
                        >
                            Browse all templates
                        </Link>
                    </div>

                    <div className="rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] divide-y divide-[var(--border-color)]">
                        {quickTemplates.length === 0 ? (
                            <div className="px-4 py-4 text-[13px] text-[var(--text-secondary)]">
                                No templates available yet.
                            </div>
                        ) : (
                            quickTemplates.map((tpl) => (
                                <div
                                    key={tpl.id}
                                    className="px-4 py-3 flex items-center justify-between gap-4 hover:bg-[var(--surface-sidebar)] transition-colors"
                                >
                                    <div className="flex flex-col gap-0.5 min-w-0">
                                        <span className="text-[13px] font-semibold text-[var(--text-primary)] truncate">
                                            {tpl.name}
                                        </span>
                                        <span className="text-[12px] text-[var(--text-secondary)] truncate">
                                            {tpl.description || `${formatType(tpl.format)} template`}
                                        </span>
                                    </div>
                                    <button
                                        type="button"
                                        onClick={() => navigate(`/workspace/templates/${tpl.id}/edit`)}
                                        className="h-7 px-2.5 rounded-[6px] bg-[var(--surface-sidebar)] border border-[var(--border-color)] text-[12px] font-medium text-[var(--text-primary)] hover:border-[var(--accent-primary)] hover:text-[var(--accent-primary)] shrink-0 cursor-pointer"
                                    >
                                        Use
                                    </button>
                                </div>
                            ))
                        )}
                    </div>
                </section>

                {/* Recent Activity Stream */}
                <section aria-labelledby="heading-activity" className="flex flex-col gap-2">
                    <div className="flex items-center justify-between gap-2">
                        <h2
                            id="heading-activity"
                            className="text-[14px] leading-[20px] font-semibold tracking-[-0.1px] text-[var(--text-primary)] m-0"
                        >
                            Recent activity
                        </h2>
                        <span className="text-[12px] font-medium text-[var(--text-secondary)]">
                            View full log
                        </span>
                    </div>

                    <div className="rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] divide-y divide-[var(--border-color)]">
                        {activityItems.length === 0 ? (
                            <div className="px-4 py-4 text-[13px] text-[var(--text-secondary)]">
                                No recent activity yet.
                            </div>
                        ) : (
                            activityItems.map((act) => (
                                <div
                                    key={act.id}
                                    className={`px-4 py-2.5 flex items-start justify-between gap-4 ${
                                        act.isSystem ? "bg-[var(--surface-sidebar)]/50" : ""
                                    }`}
                                >
                                    <div className="flex items-start gap-2.5 min-w-0">
                                        <span
                                            className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${act.dotColor}`}
                                            aria-hidden="true"
                                        />
                                        <div className="flex flex-col gap-0.5 min-w-0">
                                            <div className="flex items-center gap-1.5 flex-wrap">
                                                <span
                                                    className={`text-[12px] ${
                                                        act.isSystem
                                                            ? "text-[var(--text-secondary)]"
                                                            : "font-medium text-[var(--text-primary)]"
                                                    }`}
                                                    style={
                                                        act.isSystem
                                                            ? { fontFamily: "var(--font-mono)" }
                                                            : undefined
                                                    }
                                                >
                                                    {act.actor}
                                                </span>
                                                <span className="text-[12px] font-medium text-[var(--text-primary)]">
                                                    {act.title}
                                                </span>
                                            </div>
                                            <span className="text-[12px] text-[var(--text-secondary)] truncate">
                                                {act.detail}
                                            </span>
                                        </div>
                                    </div>
                                    <span
                                        className="text-[12px] text-[var(--text-secondary)] shrink-0 tabular-nums"
                                        style={{ fontFamily: "var(--font-mono)" }}
                                    >
                                        {formatShortTime(act.ts)}
                                    </span>
                                </div>
                            ))
                        )}
                    </div>
                </section>
            </div>
        </div>
    );
}
