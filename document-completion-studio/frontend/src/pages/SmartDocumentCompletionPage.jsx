import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
    AlertTriangle,
    CheckCircle2,
    Clock,
    Download,
    History,
    Send,
    XCircle,
    ZoomIn,
    ZoomOut,
} from "lucide-react";
import { smartDocumentService, errorMessage } from "../services";
import { Alert } from "../components/Alert";
import DocumentPreviewer from "../components/DocumentPreviewer";

const PROPOSAL_BADGE = {
    PENDING: { label: "Pending", cls: "bg-[var(--warning-soft)] text-[#6C3718]", Icon: Clock },
    ACCEPTED: { label: "Accepted", cls: "bg-[var(--success-soft)] text-[#1B432A]", Icon: CheckCircle2 },
    REJECTED: { label: "Rejected", cls: "bg-[var(--danger-soft)] text-[var(--danger)]", Icon: XCircle },
};

export function SmartDocumentCompletionPage() {
    const { sessionId } = useParams();
    const navigate = useNavigate();

    const [session, setSession] = useState(null);
    const [proposals, setProposals] = useState([]);
    const [unresolved, setUnresolved] = useState([]);
    const [sourceInfo, setSourceInfo] = useState(null);
    const [messages, setMessages] = useState([]);
    const [draftMessage, setDraftMessage] = useState("");
    const [zoom, setZoom] = useState(100);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    const loadWorkspace = useCallback(async () => {
        if (!sessionId) return;
        setLoading(true);
        setError("");
        try {
            const [sessData, changesData] = await Promise.all([
                smartDocumentService.getStudioSession(sessionId),
                smartDocumentService.listStudioSessionChanges(sessionId),
            ]);
            setSession(sessData);
            setProposals(changesData?.proposals || []);
            setUnresolved(changesData?.unresolved || []);

            if (sessData?.template_id && sessData?.template_version_id) {
                try {
                    const src = await smartDocumentService.getStudioVersionSourceUrl(
                        sessData.template_id,
                        sessData.template_version_id
                    );
                    setSourceInfo(src);
                } catch {
                    setSourceInfo(null);
                }
            }
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setLoading(false);
        }
    }, [sessionId]);

    useEffect(() => {
        void loadWorkspace();
    }, [loadWorkspace]);

    const handleSendMessage = (e) => {
        e.preventDefault();
        const text = draftMessage.trim();
        if (!text) return;
        setMessages((prev) => [
            ...prev,
            { id: `msg-${Date.now()}`, role: "user", content: text },
        ]);
        setDraftMessage("");
    };

    if (loading) {
        return <div className="p-8 text-[13px] text-[var(--text-secondary)]">Loading Artifact Workspace...</div>;
    }

    if (error && !session) {
        return (
            <div className="space-y-4">
                <Alert type="error" message={error} />
                <button
                    type="button"
                    onClick={() => navigate("/workspace/smart-documents")}
                    className="px-3 py-1.5 text-[12px] font-medium border border-[var(--border-color)] rounded-[6px] bg-[var(--surface-card)] cursor-pointer"
                >
                    Back to Workspace
                </button>
            </div>
        );
    }

    const pendingCount = proposals.filter((p) => p.status === "PENDING").length;
    const acceptedCount = proposals.filter((p) => p.status === "ACCEPTED").length;

    return (
        <div className="-m-6 flex flex-col min-h-[calc(100vh-var(--topbar-height))]">
            {/* Top Action Strip */}
            <div className="px-6 py-2.5 bg-[var(--surface-sidebar)] border-b border-[var(--border-color)] flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[var(--success-soft)] text-[#1B432A] text-[12px] font-medium">
                        <CheckCircle2 size={12} /> Saved
                    </span>
                    <span
                        className="text-[12px] text-[var(--text-secondary)]"
                        style={{ fontFamily: "var(--font-mono)" }}
                    >
                        {session?.status || "IN_PROGRESS"}
                    </span>
                </div>

                <div className="flex items-center gap-2">
                    <button
                        type="button"
                        onClick={() => navigate(`/workspace/smart-documents/sessions/${sessionId}/review`)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border border-[var(--border-color)] bg-[var(--surface-card)] text-[12px] font-medium text-[var(--text-primary)] hover:bg-[var(--surface-muted)] cursor-pointer"
                    >
                        <History size={13} /> Change Review ({pendingCount})
                    </button>
                    <button
                        type="button"
                        onClick={() => navigate(`/workspace/smart-documents/sessions/${sessionId}/finalize`)}
                        className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-[6px] bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-white text-[12px] font-medium cursor-pointer"
                    >
                        <CheckCircle2 size={13} /> Finalize
                    </button>
                </div>
            </div>

            {error && (
                <div className="px-6 pt-3">
                    <Alert type="error" message={error} />
                </div>
            )}

            {/* 2-Pane Split: 400px Central AI Conversation + Fluid Right Document Preview */}
            <div className="flex-1 grid grid-cols-1 lg:grid-cols-[400px_1fr] min-h-0">
                {/* Central AI Conversation Pane */}
                <section className="bg-[var(--surface-sidebar)] border-r border-[var(--border-color)] flex flex-col min-h-[540px]">
                    <div className="px-4 py-3 border-b border-[var(--border-color)] flex items-center justify-between gap-2">
                        <div className="min-w-0">
                            <h1
                                className="text-[16px] font-medium text-[var(--text-primary)] truncate m-0"
                                style={{ fontFamily: "var(--font-display)" }}
                            >
                                {session?.template_name || "Artifact Workspace"}
                            </h1>
                            <div className="text-[12px] text-[var(--text-secondary)]">
                                {acceptedCount} confirmed · {pendingCount} pending
                            </div>
                        </div>
                        <span
                            className="px-2 py-0.5 rounded-[4px] bg-[var(--surface-muted)] border border-[var(--border-color)] text-[11px] text-[var(--text-secondary)]"
                            style={{ fontFamily: "var(--font-mono)" }}
                        >
                            {session?.template_format || "DOCX"}
                        </span>
                    </div>

                    <div className="flex-1 p-4 space-y-3 overflow-y-auto">
                        {messages.length === 0 ? (
                            <div className="p-3 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] text-[13px] text-[var(--text-secondary)]">
                                Describe a clause edit, term adjustment, or missing detail below.
                            </div>
                        ) : (
                            messages.map((m) => (
                                <div
                                    key={m.id}
                                    className="p-3 rounded-[6px] bg-[var(--surface-muted)] border border-[var(--border-color)] text-[13px] text-[var(--text-primary)]"
                                >
                                    {m.content}
                                </div>
                            ))
                        )}

                        {proposals.map((p) => {
                            const badge = PROPOSAL_BADGE[p.status] || PROPOSAL_BADGE.PENDING;
                            const Icon = badge.Icon;
                            return (
                                <div
                                    key={p.id}
                                    data-testid="workspace-proposal-card"
                                    className="p-3 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] text-[12px] space-y-1.5"
                                >
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="font-semibold text-[var(--text-primary)]">
                                            Field: {p.field_id}
                                        </span>
                                        <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium ${badge.cls}`}>
                                            <Icon size={11} /> {badge.label}
                                        </span>
                                    </div>
                                    <div className="text-[var(--text-secondary)]">
                                        {p.before_value ?? "—"} → {p.proposed_value ?? "—"}
                                    </div>
                                </div>
                            );
                        })}

                        {unresolved.length > 0 && (
                            <div className="p-3 rounded-[6px] bg-[var(--warning-soft)] border border-[#E5CBB9] text-[12px] flex items-center justify-between gap-2">
                                <span className="inline-flex items-center gap-1.5 text-[#6C3718]">
                                    <AlertTriangle size={14} />
                                    {unresolved.length} unresolved {unresolved.length === 1 ? "field" : "fields"} require confirmation.
                                </span>
                                <button
                                    type="button"
                                    onClick={() => navigate(`/workspace/smart-documents/sessions/${sessionId}/review`)}
                                    className="font-medium text-[#6C3718] underline cursor-pointer"
                                >
                                    Resolve
                                </button>
                            </div>
                        )}
                    </div>

                    <form
                        onSubmit={handleSendMessage}
                        className="p-3 border-t border-[var(--border-color)] bg-[var(--surface-card)] flex gap-2"
                    >
                        <input
                            type="text"
                            value={draftMessage}
                            onChange={(e) => setDraftMessage(e.target.value)}
                            placeholder="Describe a clause edit, term adjustment, or missing detail..."
                            className="flex-1 px-3 py-1.5 text-[13px] border border-[var(--border-color)] rounded-[6px] bg-[var(--surface-page)]"
                        />
                        <button
                            type="submit"
                            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-[6px] bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-white text-[13px] font-medium cursor-pointer"
                        >
                            <Send size={13} /> Send
                        </button>
                    </form>
                </section>

                {/* Right Fluid Document Preview Pane */}
                <section className="bg-[var(--surface-page)] flex flex-col min-h-[540px]">
                    <div className="px-5 py-2.5 bg-[var(--surface-card)] border-b border-[var(--border-color)] flex flex-wrap items-center justify-between gap-3 text-[12px]">
                        <div className="flex items-center gap-2">
                            <span className="font-medium text-[var(--text-primary)]">
                                {sourceInfo?.file_name || session?.template_name || "Document Preview"}
                            </span>
                            <span
                                className="px-2 py-0.5 rounded-full bg-[var(--surface-muted)] text-[var(--text-secondary)]"
                                style={{ fontFamily: "var(--font-mono)" }}
                            >
                                Draft
                            </span>
                        </div>
                        <div className="flex items-center gap-2">
                            <button
                                type="button"
                                onClick={() => setZoom((z) => Math.max(50, z - 10))}
                                className="p-1 border border-[var(--border-color)] rounded-[4px] cursor-pointer"
                                aria-label="Zoom out"
                            >
                                <ZoomOut size={13} />
                            </button>
                            <span className="tabular-nums" style={{ fontFamily: "var(--font-mono)" }}>
                                {zoom}%
                            </span>
                            <button
                                type="button"
                                onClick={() => setZoom((z) => Math.min(200, z + 10))}
                                className="p-1 border border-[var(--border-color)] rounded-[4px] cursor-pointer"
                                aria-label="Zoom in"
                            >
                                <ZoomIn size={13} />
                            </button>
                            <button
                                type="button"
                                onClick={() => navigate(`/workspace/smart-documents/sessions/${sessionId}/finalize`)}
                                className="inline-flex items-center gap-1 px-2.5 py-1 border border-[var(--border-color)] rounded-[6px] font-medium hover:bg-[var(--surface-muted)] cursor-pointer"
                            >
                                <Download size={12} /> Export
                            </button>
                        </div>
                    </div>

                    <div className="flex-1 p-6 overflow-y-auto flex justify-center">
                        <div className="w-full max-w-3xl bg-[var(--surface-card)] border border-[var(--border-color)] rounded-[4px] shadow-[var(--shadow-paper)] overflow-hidden min-h-[500px]">
                            {sourceInfo?.url ? (
                                <DocumentPreviewer
                                    url={sourceInfo.url}
                                    contentType={sourceInfo.content_type}
                                    fileName={sourceInfo.file_name}
                                />
                            ) : (
                                <div className="h-[500px] flex items-center justify-center text-[13px] text-[var(--text-secondary)]">
                                    No rendered document preview available yet.
                                </div>
                            )}
                        </div>
                    </div>
                </section>
            </div>
        </div>
    );
}
