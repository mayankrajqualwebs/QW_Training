import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { CheckCircle2, ArrowLeft } from "lucide-react";
import { smartDocumentService, errorMessage } from "../services";
import { Alert } from "../components/Alert";
import DocumentPreviewer from "../components/DocumentPreviewer";

export function FinalizationExportPage() {
    const { sessionId } = useParams();
    const navigate = useNavigate();

    const [session, setSession] = useState(null);
    const [proposals, setProposals] = useState([]);
    const [unresolved, setUnresolved] = useState([]);
    const [sourceInfo, setSourceInfo] = useState(null);
    const [format, setFormat] = useState("PDF");
    const [fileName, setFileName] = useState("Final_Document");
    const [docRef, setDocRef] = useState("");
    const [embedChecksum, setEmbedChecksum] = useState(true);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    const loadFinalization = useCallback(async () => {
        setLoading(true);
        setError("");
        try {
            const [sess, changes] = await Promise.all([
                smartDocumentService.getStudioSession(sessionId),
                smartDocumentService.listStudioSessionChanges(sessionId),
            ]);
            setSession(sess);
            setProposals(changes?.proposals || []);
            setUnresolved(changes?.unresolved || []);
            if (sess?.template_name) {
                setFileName(sess.template_name.replace(/\s+/g, "_") + "_Final");
            }
            if (sess?.template_id && sess?.template_version_id) {
                try {
                    const src = await smartDocumentService.getStudioVersionSourceUrl(
                        sess.template_id,
                        sess.template_version_id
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
        void loadFinalization();
    }, [loadFinalization]);

    if (loading) {
        return <div className="p-8 text-[13px] text-[var(--text-secondary)]">Loading Finalization...</div>;
    }

    const pendingCount = proposals.filter((p) => p.status === "PENDING").length;
    const isEligible = pendingCount === 0 && unresolved.length === 0;

    return (
        <div className="max-w-6xl w-full flex flex-col gap-6 pb-16">
            <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                    <div className="flex items-center gap-3 flex-wrap">
                        <h1
                            className="text-[24px] leading-[30px] font-medium text-[var(--text-primary)] m-0"
                            style={{ fontFamily: "var(--font-display)" }}
                        >
                            {session?.template_name || "Finalization & Export"}
                        </h1>
                        <span
                            className={`px-2.5 py-0.5 rounded-full text-[12px] font-medium ${
                                isEligible
                                    ? "bg-[var(--success-soft)] text-[#1B432A]"
                                    : "bg-[var(--warning-soft)] text-[#6C3718]"
                            }`}
                        >
                            • {isEligible ? "Ready for finalization" : "Pending items remain"}
                        </span>
                    </div>
                    <p
                        className="text-[12px] text-[var(--text-secondary)] mt-1 m-0"
                        style={{ fontFamily: "var(--font-mono)" }}
                    >
                        Session {sessionId} · {session?.template_format || "DOCX"}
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

            {error && <Alert type="error" message={error} />}

            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
                {/* Left Column: 3 stacked cards */}
                <div className="lg:col-span-5 space-y-4">
                    <div className="p-4 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] space-y-2.5 text-[12px]">
                        <div className="flex justify-between font-semibold text-[13px]">
                            <span>Document readiness</span>
                            <span className="text-[var(--success)]" style={{ fontFamily: "var(--font-mono)" }}>
                                {isEligible ? "Eligible" : "Blocked"}
                            </span>
                        </div>
                        <div className="flex justify-between text-[var(--text-secondary)]">
                            <span>Pending changes</span>
                            <span style={{ fontFamily: "var(--font-mono)" }}>{pendingCount}</span>
                        </div>
                        <div className="flex justify-between text-[var(--text-secondary)]">
                            <span>Unresolved fields</span>
                            <span style={{ fontFamily: "var(--font-mono)" }}>{unresolved.length}</span>
                        </div>
                    </div>

                    <div className="p-4 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] space-y-2 text-[12px]">
                        <div className="font-semibold text-[13px] mb-1">Final review checklist</div>
                        <div className="flex items-center justify-between text-[var(--text-primary)]">
                            <span className="inline-flex items-center gap-1.5">
                                <CheckCircle2 size={13} className="text-[var(--success)]" /> All proposed changes reviewed
                            </span>
                            <button
                                type="button"
                                onClick={() => navigate(`/workspace/smart-documents/sessions/${sessionId}/review`)}
                                className="text-[var(--accent-primary)] hover:underline cursor-pointer"
                            >
                                Change Review
                            </button>
                        </div>
                    </div>

                    <div className="p-4 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] space-y-3 text-[12px]">
                        <div className="font-semibold text-[13px]">Export settings</div>
                        <div className="grid grid-cols-2 gap-2">
                            {["PDF", "DOCX"].map((fmt) => (
                                <button
                                    key={fmt}
                                    type="button"
                                    onClick={() => setFormat(fmt)}
                                    className={`py-1.5 rounded-[6px] border font-medium cursor-pointer ${
                                        format === fmt
                                            ? "bg-[var(--surface-muted)] border-[var(--text-muted)] text-[var(--text-primary)]"
                                            : "bg-[var(--surface-card)] border-[var(--border-color)] text-[var(--text-secondary)]"
                                    }`}
                                >
                                    {fmt} (.{fmt.toLowerCase()})
                                </button>
                            ))}
                        </div>
                        <label className="block space-y-1">
                            <span className="text-[var(--text-secondary)]">File name</span>
                            <input
                                type="text"
                                value={fileName}
                                onChange={(e) => setFileName(e.target.value)}
                                className="w-full px-3 py-1.5 rounded-[6px] border border-[var(--border-color)] bg-[var(--surface-page)]"
                            />
                        </label>
                        <label className="block space-y-1">
                            <span className="text-[var(--text-secondary)]">Document reference (optional)</span>
                            <input
                                type="text"
                                value={docRef}
                                onChange={(e) => setDocRef(e.target.value)}
                                placeholder="e.g. HR-2026-0418"
                                className="w-full px-3 py-1.5 rounded-[6px] border border-[var(--border-color)] bg-[var(--surface-page)]"
                            />
                        </label>
                        <label className="flex items-center gap-2 text-[var(--text-secondary)]">
                            <input
                                type="checkbox"
                                checked={embedChecksum}
                                onChange={(e) => setEmbedChecksum(e.target.checked)}
                            />
                            Embed version & audit checksum in document properties
                        </label>
                        <button
                            type="button"
                            disabled={!isEligible}
                            className="w-full py-2 rounded-[6px] bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-white font-medium disabled:opacity-50 cursor-pointer"
                        >
                            Finalize document
                        </button>
                    </div>
                </div>

                {/* Right Column: Final candidate preview */}
                <div className="lg:col-span-7 rounded-[6px] bg-[var(--surface-card)] border border-[var(--border-color)] shadow-[var(--shadow-paper)] overflow-hidden min-h-[520px]">
                    <div className="px-4 py-2.5 bg-[var(--surface-sidebar)] border-b border-[var(--border-color)] flex items-center justify-between text-[12px]">
                        <span className="font-semibold text-[var(--text-primary)]">Final candidate preview</span>
                        <span
                            className="px-2 py-0.5 rounded-full bg-[var(--surface-insert)] text-[#1E3525]"
                            style={{ fontFamily: "var(--font-mono)" }}
                        >
                            {session?.status || "DRAFT"}
                        </span>
                    </div>
                    {sourceInfo?.url ? (
                        <DocumentPreviewer
                            url={sourceInfo.url}
                            contentType={sourceInfo.content_type}
                            fileName={sourceInfo.file_name}
                        />
                    ) : (
                        <div className="h-[480px] flex items-center justify-center text-[13px] text-[var(--text-secondary)]">
                            No rendered document preview available yet.
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
