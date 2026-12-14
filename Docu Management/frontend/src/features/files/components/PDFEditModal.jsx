import { useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { Modal } from "../../../components/Modal/Modal";
import { fileService } from "../../../services/fileService";
import { errorMessage } from "../../../utils/error";

export function PDFEditModal({ file, onClose, onEditSuccess }) {
    const [pairs, setPairs] = useState([{ oldText: "", newText: "" }]);
    const [useRegex, setUseRegex] = useState(false);
    const [wholeSpan, setWholeSpan] = useState(false);
    const [startPage, setStartPage] = useState("");
    const [endPage, setEndPage] = useState("");
    const [password, setPassword] = useState("");
    const [reprocessAi, setReprocessAi] = useState(true);

    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState("");
    const [refreshWarning, setRefreshWarning] = useState("");
    const [result, setResult] = useState(null);

    const validPairs = pairs.filter((pair) => pair.oldText.trim().length > 0);
    const hasValidPairs = validPairs.length > 0;

    const handlePairChange = (index, field, value) => {
        setPairs((prev) =>
            prev.map((item, idx) =>
                idx === index ? { ...item, [field]: value } : item
            )
        );
    };

    const handleAddPair = () => {
        setPairs((prev) => [...prev, { oldText: "", newText: "" }]);
    };

    const handleRemovePair = (index) => {
        setPairs((prev) => (prev.length > 1 ? prev.filter((_, idx) => idx !== index) : prev));
    };

    const buildPayload = () => {
        const replacements = {};
        for (const pair of validPairs) {
            if (Object.prototype.hasOwnProperty.call(replacements, pair.oldText)) {
                throw new Error(`Duplicate find text: "${pair.oldText}". Each target must be unique.`);
            }
            replacements[pair.oldText] = pair.newText;
        }

        const payload = {
            replacements,
            use_regex: useRegex,
            whole_span: wholeSpan,
            reprocess_ai: reprocessAi,
        };

        const trimmedStart = startPage.trim();
        const trimmedEnd = endPage.trim();
        if (trimmedStart || trimmedEnd) {
            const start = Number(trimmedStart || trimmedEnd);
            const end = Number(trimmedEnd || trimmedStart);
            if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end < start) {
                throw new Error("Page range must be valid 1-indexed integers with start <= end.");
            }
            payload.pages = [start, end];
        }

        if (password.trim()) {
            payload.password = password;
        }

        return payload;
    };

    const handleSubmit = async (event) => {
        event.preventDefault();
        if (!hasValidPairs || submitting || result?.version_created) return;

        setError("");
        setRefreshWarning("");
        setResult(null);

        let payload;
        try {
            payload = buildPayload();
        } catch (validationErr) {
            setError(validationErr.message);
            return;
        }

        setSubmitting(true);
        let response;
        try {
            response = await fileService.replacePdfText(file.id, payload);
            setResult(response);
        } catch (err) {
            setError(errorMessage(err));
            setSubmitting(false);
            return;
        }

        if (response.version_created && onEditSuccess) {
            try {
                await onEditSuccess(response);
            } catch (refreshErr) {
                setRefreshWarning(
                    `Version ${response.new_version_number} was saved, but refreshing the preview failed: ${errorMessage(refreshErr)}`
                );
            }
        }
        setSubmitting(false);
    };

    return (
        <Modal title={`Edit PDF: ${file.name}`} onClose={onClose}>
            <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
                <p className="text-muted" style={{ margin: 0, fontSize: "0.9rem" }}>
                    Text replacements create a new document version while preserving the original file.
                </p>

                {error && <div className="alert alert-error">{error}</div>}
                {refreshWarning && <div className="alert">{refreshWarning}</div>}

                {result && (
                    <div className={`alert ${result.version_created ? "alert-success" : ""}`}>
                        {result.version_created ? (
                            <div>
                                <strong>Saved as Version {result.new_version_number}</strong>
                                <div style={{ fontSize: "0.88rem", marginTop: "4px" }}>
                                    Replacements made: {result.replacements_made} | Pages modified:{" "}
                                    {result.pages_modified}
                                    {result.reprocess_queued ? " | AI reprocessing queued" : ""}
                                </div>
                            </div>
                        ) : (
                            <div>
                                <strong>No changes made.</strong> No matching text was found, so no new
                                version was created.
                            </div>
                        )}
                        {result.warnings?.length > 0 && (
                            <ul style={{ margin: "6px 0 0 16px", fontSize: "0.85rem" }}>
                                {result.warnings.map((warning, idx) => (
                                    <li key={idx}>{warning}</li>
                                ))}
                            </ul>
                        )}
                    </div>
                )}

                <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <label style={{ fontWeight: 600, fontSize: "0.9rem" }}>Find &amp; Replace</label>
                        <button
                            type="button"
                            className="secondary-button compact"
                            onClick={handleAddPair}
                            disabled={submitting}
                        >
                            <Plus size={14} /> Add Pair
                        </button>
                    </div>

                    {pairs.map((pair, index) => (
                        <div
                            key={index}
                            style={{ display: "grid", gridTemplateColumns: "1fr 1fr auto", gap: "8px", alignItems: "center" }}
                        >
                            <input
                                type="text"
                                className="input"
                                placeholder="Find text"
                                value={pair.oldText}
                                onChange={(e) => handlePairChange(index, "oldText", e.target.value)}
                                disabled={submitting}
                            />
                            <input
                                type="text"
                                className="input"
                                placeholder="Replace with"
                                value={pair.newText}
                                onChange={(e) => handlePairChange(index, "newText", e.target.value)}
                                disabled={submitting}
                            />
                            <button
                                type="button"
                                className="icon-button"
                                onClick={() => handleRemovePair(index)}
                                disabled={submitting || pairs.length === 1}
                                aria-label="Remove pair"
                            >
                                <Trash2 size={14} />
                            </button>
                        </div>
                    ))}
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
                    <input
                        type="number"
                        min="1"
                        className="input"
                        placeholder="Start page (optional)"
                        value={startPage}
                        onChange={(e) => setStartPage(e.target.value)}
                        disabled={submitting}
                    />
                    <input
                        type="number"
                        min="1"
                        className="input"
                        placeholder="End page (optional)"
                        value={endPage}
                        onChange={(e) => setEndPage(e.target.value)}
                        disabled={submitting}
                    />
                </div>

                <input
                    type="password"
                    className="input"
                    placeholder="PDF password (optional)"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    disabled={submitting}
                />

                <div style={{ display: "flex", flexWrap: "wrap", gap: "14px", fontSize: "0.88rem" }}>
                    <label style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                        <input
                            type="checkbox"
                            checked={useRegex}
                            onChange={(e) => setUseRegex(e.target.checked)}
                            disabled={submitting}
                        />
                        Use Regex
                    </label>
                    <label style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                        <input
                            type="checkbox"
                            checked={wholeSpan}
                            onChange={(e) => setWholeSpan(e.target.checked)}
                            disabled={submitting}
                        />
                        Whole Span
                    </label>
                    <label style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                        <input
                            type="checkbox"
                            checked={reprocessAi}
                            onChange={(e) => setReprocessAi(e.target.checked)}
                            disabled={submitting}
                        />
                        Reprocess AI
                    </label>
                </div>

                <div className="modal-actions">
                    <button
                        type="button"
                        className="secondary-button"
                        onClick={onClose}
                        disabled={submitting}
                    >
                        Close
                    </button>
                    <button
                        type="submit"
                        className="primary-button"
                        disabled={!hasValidPairs || submitting || Boolean(result?.version_created)}
                    >
                        {submitting
                            ? "Applying Edits..."
                            : result?.version_created
                              ? "Version Saved"
                              : "Apply & Save New Version"}
                    </button>
                </div>
            </form>
        </Modal>
    );
}
