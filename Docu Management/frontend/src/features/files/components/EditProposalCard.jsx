export function EditProposalCard({ proposedEdit, editState, onConfirm, onCancel }) {
    if (!proposedEdit) return null;

    const status = editState?.status || proposedEdit.status || "PENDING";
    const submittingAction = editState?.submittingAction || null;
    const isBusy = Boolean(submittingAction);
    const isPending = status === "PENDING";
    const isExecuted = status === "EXECUTED";
    const isCancelled = status === "CANCELLED";

    const pairs = Object.entries(proposedEdit.replacements || {});
    const pagesText =
        proposedEdit.affected_pages && proposedEdit.affected_pages.length > 0
            ? proposedEdit.affected_pages.join(", ")
            : "N/A";
    const expiryLabel = proposedEdit.expires_at
        ? new Date(proposedEdit.expires_at).toLocaleString()
        : null;

    return (
        <div
            style={{
                marginTop: "10px",
                padding: "12px",
                borderRadius: "10px",
                border: `1px solid ${isExecuted ? "#99f6e4" : isCancelled ? "#e2e8f0" : "#bae6fd"}`,
                background: isExecuted ? "#f0fdfa" : isCancelled ? "#f8fafc" : "#ffffff",
                display: "flex",
                flexDirection: "column",
                gap: "8px",
                fontSize: "12.5px",
            }}
        >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "6px" }}>
                <strong style={{ color: "#0f172a" }}>
                    {proposedEdit.document_name} (v{proposedEdit.source_version})
                </strong>
                <span
                    style={{
                        padding: "2px 8px",
                        borderRadius: "999px",
                        fontSize: "11px",
                        fontWeight: 600,
                        background: isExecuted
                            ? "#dcfce7"
                            : isCancelled
                              ? "#e2e8f0"
                              : "#fef3c7",
                        color: isExecuted
                            ? "#166534"
                            : isCancelled
                              ? "#475569"
                              : "#92400e",
                    }}
                >
                    {status}
                </span>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                {pairs.map(([oldText, newText], idx) => (
                    <div
                        key={idx}
                        style={{
                            padding: "6px 8px",
                            borderRadius: "6px",
                            background: "#f8fafc",
                            border: "1px solid #e2e8f0",
                            wordBreak: "break-word",
                        }}
                    >
                        <span style={{ color: "#991b1b", textDecoration: "line-through" }}>
                            {oldText}
                        </span>
                        {" → "}
                        <span style={{ color: "#0f766e", fontWeight: 600 }}>{newText}</span>
                    </div>
                ))}
            </div>

            <div style={{ color: "#475569", display: "flex", flexWrap: "wrap", gap: "10px", fontSize: "12px" }}>
                <span>Matches: {proposedEdit.expected_replacements}</span>
                <span>Pages: {pagesText}</span>
                {expiryLabel && <span>Expires: {expiryLabel}</span>}
            </div>

            {proposedEdit.warnings?.length > 0 && (
                <div className="alert" style={{ padding: "6px 10px", fontSize: "12px", margin: 0 }}>
                    {proposedEdit.warnings.join(" ")}
                </div>
            )}

            {editState?.error && (
                <div className="alert alert-error" style={{ padding: "8px 10px", fontSize: "12px", margin: 0 }}>
                    {editState.error}
                </div>
            )}

            {editState?.refreshWarning && (
                <div className="alert" style={{ padding: "8px 10px", fontSize: "12px", margin: 0 }}>
                    {editState.refreshWarning}
                </div>
            )}

            {isExecuted && editState?.result && (
                <div className="alert alert-success" style={{ padding: "8px 10px", fontSize: "12px", margin: 0 }}>
                    Saved as Version {editState.result.new_version_number} (
                    {editState.result.replacements_made} replacement(s) across{" "}
                    {editState.result.pages_modified} page(s)).
                </div>
            )}

            {isPending && (
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", marginTop: "2px" }}>
                    <button
                        type="button"
                        className="primary-button compact"
                        disabled={isBusy}
                        onClick={onConfirm}
                    >
                        {submittingAction === "confirm" ? "Applying Edit..." : "Confirm Edit"}
                    </button>
                    <button
                        type="button"
                        className="secondary-button compact"
                        disabled={isBusy}
                        onClick={onCancel}
                    >
                        {submittingAction === "cancel" ? "Cancelling..." : "Cancel"}
                    </button>
                </div>
            )}
        </div>
    );
}
