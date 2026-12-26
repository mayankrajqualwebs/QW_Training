import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { AlertTriangle, ArrowLeft } from "lucide-react";
import { smartDocumentService, errorMessage } from "../services";
import { Alert } from "../components/Alert";

export function ChangeReviewPage() {
    const { sessionId } = useParams();
    const navigate = useNavigate();

    const [session, setSession] = useState(null);
    const [proposals, setProposals] = useState([]);
    const [unresolved, setUnresolved] = useState([]);
    const [selectedId, setSelectedId] = useState("");
    const [loading, setLoading] = useState(true);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [feedback, setFeedback] = useState("");

    const loadReview = useCallback(async () => {
        setLoading(true);
        setError("");
        try {
            const [sess, data] = await Promise.all([
                smartDocumentService.getStudioSession(sessionId),
                smartDocumentService.listStudioSessionChanges(sessionId),
            ]);
            setSession(sess);
            const list = data?.proposals || [];
            setProposals(list);
            setUnresolved(data?.unresolved || []);
            if (list.length > 0) {
                setSelectedId((cur) => (list.some((p) => p.id === cur) ? cur : list[0].id));
            }
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setLoading(false);
        }
    }, [sessionId]);

    useEffect(() => {
        void loadReview();
    }, [loadReview]);

    const selected = useMemo(
        () => proposals.find((p) => p.id === selectedId) || null,
        [proposals, selectedId]
    );

    const acceptedCount = proposals.filter((p) => p.status === "ACCEPTED").length;
    const pendingCount = proposals.filter((p) => p.status === "PENDING").length;
    const rejectedCount = proposals.filter((p) => p.status === "REJECTED").length;

    const handleAccept = async (id) => {
        setBusy(true);
        setError("");
        setFeedback("");
        try {
            await smartDocumentService.acceptStudioChange(sessionId, id);
            setFeedback("Change accepted.");
            await loadReview();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setBusy(false);
        }
    };

    const handleReject = async (id) => {
        setBusy(true);
        setError("");
        setFeedback("");
        try {
            await smartDocumentService.rejectStudioChange(sessionId, id);
            setFeedback("Change rejected.");
            await loadReview();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setBusy(false);
        }
    };

    const handleBulkAccept = async () => {
        if (!window.confirm("Accept all remaining pending proposals? Rejected and unresolved items will be excluded.")) {
            return;
        }
        setBusy(true);
        setError("");
        setFeedback("");
        try {
            const res = await smartDocumentService.bulkAcceptStudioChanges(sessionId);
            setFeedback(`Accepted ${res.accepted_ids?.length || 0} pending changes.`);
            await loadReview();
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setBusy(false);
        }
    };

    if (loading) {
        return <div className="p-8 text-[13px] text-[var(--text-secondary)]">Loading Change Review...</div>;
    }

    return (
        <div className="max-w-6xl w-full flex flex-col gap-6 pb-16">
            <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                    <h1
                        className="text-[24px] leading-[30px] font-medium text-[var(--text-primary)] m-0"
                        style={{ fontFamily: "var(--font-display)" }}
                    >
                        Review document changes
                    </h1>
                    <p className="text-[13.5px] text-[var(--text-secondary)] mt-1 m-0">
                        Check the proposed changes before updating {session?.template_name || "your document"}.
                    </p>
                </div>
                <button
                    type="button"
                    onClick={() => navigate(`/workspace/smart-documents/sessions/${sessionId}`)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] border border-[var(--border-color)] bg-[var(--surface-card)] text-[12px] font-medium hover:bg-[var(--surface-muted)] cursor-pointer"
                >
                    <ArrowLeft size={13} /> Back to Document
                </button>
            </div>

            {/* Summary Bar */}
            <div className="px-4 py-3 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-3 text-[13px]">
                    <span className="font-semibold text-[var(--text-primary)]">
                        {proposals.length} proposed changes
                    </span>
                    <span className="text-[var(--success)]">{acceptedCount} accepted</span>
                    <span className="px-2 py-0.5 rounded-full bg-[var(--warning-soft)] text-[#6C3718] text-[12px]">
                        • {pendingCount} pending
                    </span>
                    <span className="text-[var(--text-secondary)]">{rejectedCount} rejected</span>
                </div>
                <button
                    type="button"
                    disabled={busy || pendingCount === 0}
                    onClick={handleBulkAccept}
                    className="px-3 py-1.5 rounded-[6px] border border-[var(--border-color)] bg-[var(--surface-card)] text-[12px] font-medium hover:bg-[var(--surface-muted)] disabled:opacity-50 cursor-pointer"
                >
                    Accept all remaining changes
                </button>
            </div>

            {error && <Alert type="error" message={error} />}
            {feedback && <Alert type="success" message={feedback} />}

            {/* 2-Column Review Body */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
                {/* Left: Proposed changes + Unresolved */}
                <div className="lg:col-span-5 space-y-4">
                    <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                        Proposed changes
                    </div>
                    <div className="space-y-2">
                        {proposals.length === 0 ? (
                            <div className="p-4 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] text-[13px] text-[var(--text-secondary)]">
                                No proposed changes in this session.
                            </div>
                        ) : (
                            proposals.map((p, idx) => {
                                const active = selectedId === p.id;
                                return (
                                    <button
                                        key={p.id}
                                        type="button"
                                        onClick={() => setSelectedId(p.id)}
                                        className={`w-full text-left p-3.5 rounded-[6px] border transition-colors cursor-pointer ${
                                            active
                                                ? "bg-[var(--surface-muted)] border-[var(--text-muted)]"
                                                : "bg-[var(--surface-card)] border-[var(--border-color)] hover:bg-[var(--surface-sidebar)]"
                                        }`}
                                    >
                                        <div className="flex items-center justify-between gap-2">
                                            <span
                                                className="text-[11px] text-[var(--text-secondary)]"
                                                style={{ fontFamily: "var(--font-mono)" }}
                                            >
                                                CHANGE {String(idx + 1).padStart(2, "0")}
                                            </span>
                                            <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-[var(--surface-sidebar)] border border-[var(--border-color)]">
                                                {p.status}
                                            </span>
                                        </div>
                                        <div className="mt-1 text-[13px] font-semibold text-[var(--text-primary)]">
                                            Field {p.field_id}
                                        </div>
                                    </button>
                                );
                            })
                        )}
                    </div>

                    {unresolved.length > 0 && (
                        <div className="p-4 rounded-[6px] bg-[var(--warning-soft)] border border-[#E5CBB9] space-y-2">
                            <div className="flex items-center justify-between">
                                <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[#6C3718]">
                                    <AlertTriangle size={14} /> Needs confirmation
                                </span>
                                <span className="px-2 py-0.5 rounded-[4px] bg-white/70 text-[11px] text-[#6C3718]">
                                    Unresolved
                                </span>
                            </div>
                            <p className="text-[12px] text-[#6C3718] m-0">
                                {unresolved.length} missing field(s) are separate from the proposed changes above and excluded from bulk approval.
                            </p>
                        </div>
                    )}
                </div>

                {/* Right: Before/After Comparison Card */}
                <div className="lg:col-span-7">
                    {selected ? (
                        <div className="p-5 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] space-y-4">
                            <div className="flex items-center justify-between">
                                <h2
                                    className="text-[18px] font-medium text-[var(--text-primary)] m-0"
                                    style={{ fontFamily: "var(--font-display)" }}
                                >
                                    Field {selected.field_id}
                                </h2>
                                <span className="px-2.5 py-0.5 rounded-full bg-[var(--surface-muted)] text-[12px] font-medium">
                                    {selected.status}
                                </span>
                            </div>

                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                                <div className="p-3.5 rounded-[6px] bg-[var(--surface-page)] border border-[var(--border-color)]">
                                    <div
                                        className="text-[11px] text-[var(--text-secondary)] uppercase mb-1"
                                        style={{ fontFamily: "var(--font-mono)" }}
                                    >
                                        Original Value
                                    </div>
                                    <div className="text-[14px] text-[var(--text-primary)]">
                                        {selected.before_value ?? "—"}
                                    </div>
                                </div>
                                <div className="p-3.5 rounded-[6px] bg-[var(--surface-insert)] border border-[#C6D8C9]">
                                    <div
                                        className="text-[11px] text-[#1E3525] uppercase mb-1"
                                        style={{ fontFamily: "var(--font-mono)" }}
                                    >
                                        Proposed Value
                                    </div>
                                    <div className="text-[14px] font-medium text-[#1E3525]">
                                        {selected.proposed_value ?? "—"}
                                    </div>
                                </div>
                            </div>

                            {selected.status === "PENDING" && (
                                <div className="pt-3 border-t border-[var(--border-color)] flex items-center justify-end gap-2">
                                    <button
                                        type="button"
                                        disabled={busy}
                                        onClick={() => handleReject(selected.id)}
                                        className="px-3.5 py-1.5 rounded-[6px] border border-[var(--border-color)] text-[13px] font-medium hover:bg-[var(--surface-muted)] cursor-pointer"
                                    >
                                        Reject Change
                                    </button>
                                    <button
                                        type="button"
                                        disabled={busy}
                                        onClick={() => handleAccept(selected.id)}
                                        className="px-3.5 py-1.5 rounded-[6px] bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-white text-[13px] font-medium cursor-pointer"
                                    >
                                        Accept Change
                                    </button>
                                </div>
                            )}
                        </div>
                    ) : (
                        <div className="p-8 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] text-[13px] text-[var(--text-secondary)] text-center">
                            Select a proposed change to inspect its before/after values.
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
