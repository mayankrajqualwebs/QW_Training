import { useEffect, useRef, useState } from "react";
import { aiService, sanitizeConversationHistory } from "../services/aiService";
import { errorMessage } from "../utils/error";
import { EditProposalCard } from "../features/files/components/EditProposalCard";

export function AIAssistantPanel({
    projectId,
    documentId = null,
    documentName = null,
    onClose = null,
    onDocumentUpdated = null,
}) {
    const [question, setQuestion] = useState("");
    const [loading, setLoading] = useState(false);
    const [messages, setMessages] = useState([]);
    const messagesEndRef = useRef(null);
    const inFlightPlansRef = useRef(new Set());

    useEffect(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }, [messages, loading]);

    const handleAsk = async () => {
        const q = question.trim();
        if (!q || loading) return;

        const recentHistory = sanitizeConversationHistory(messages);
        setQuestion("");
        setMessages((prev) => [...prev, { role: "user", text: q }]);
        setLoading(true);

        try {
            const res = await aiService.ask(projectId, {
                question: q,
                documentId,
                history: recentHistory,
            });
            setMessages((prev) => [
                ...prev,
                {
                    role: "assistant",
                    text: res.summary || res.answer || "",
                    intent: res.intent,
                    cached: res.cached,
                    model: res.model,
                    sources: res.sources || [],
                    proposedEdit: res.proposed_edit || null,
                    editState: res.proposed_edit
                        ? {
                              status: res.proposed_edit.status || "PENDING",
                              submittingAction: null,
                              error: "",
                              refreshWarning: "",
                              result: null,
                          }
                        : null,
                },
            ]);
        } catch (err) {
            setMessages((prev) => [
                ...prev,
                {
                    role: "assistant",
                    error: errorMessage(err),
                },
            ]);
        } finally {
            setLoading(false);
        }
    };

    const updateMessageEditState = (msgIndex, patch) => {
        setMessages((prev) =>
            prev.map((m, idx) =>
                idx === msgIndex
                    ? { ...m, editState: { ...(m.editState || {}), ...patch } }
                    : m
            )
        );
    };

    const handleConfirmEdit = async (msgIndex, planId) => {
        const target = messages[msgIndex];
        if (
            !planId ||
            !target?.editState ||
            target.editState.status !== "PENDING" ||
            inFlightPlansRef.current.has(planId)
        ) {
            return;
        }

        inFlightPlansRef.current.add(planId);
        updateMessageEditState(msgIndex, { submittingAction: "confirm", error: "", refreshWarning: "" });

        let result;
        try {
            result = await aiService.confirmEdit(projectId, planId);
            updateMessageEditState(msgIndex, {
                status: "EXECUTED",
                submittingAction: null,
                error: "",
                result,
            });
        } catch (err) {
            updateMessageEditState(msgIndex, {
                submittingAction: null,
                error: errorMessage(err),
            });
            inFlightPlansRef.current.delete(planId);
            return;
        }

        inFlightPlansRef.current.delete(planId);

        if (onDocumentUpdated) {
            try {
                await onDocumentUpdated(result);
            } catch (refreshErr) {
                updateMessageEditState(msgIndex, {
                    refreshWarning: `Saved Version ${result.new_version_number}, but preview refresh failed: ${errorMessage(refreshErr)}`,
                });
            }
        }
    };

    const handleCancelEdit = async (msgIndex, planId) => {
        const target = messages[msgIndex];
        if (
            !planId ||
            !target?.editState ||
            target.editState.status !== "PENDING" ||
            inFlightPlansRef.current.has(planId)
        ) {
            return;
        }

        inFlightPlansRef.current.add(planId);
        updateMessageEditState(msgIndex, { submittingAction: "cancel", error: "" });

        try {
            const res = await aiService.cancelEdit(projectId, planId);
            updateMessageEditState(msgIndex, {
                status: res?.status || "CANCELLED",
                submittingAction: null,
                error: "",
            });
        } catch (err) {
            updateMessageEditState(msgIndex, {
                submittingAction: null,
                error: errorMessage(err),
            });
        } finally {
            inFlightPlansRef.current.delete(planId);
        }
    };

    return (
        <div style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
            <div
                style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    paddingBottom: "12px",
                    borderBottom: "1px solid #e5e7eb",
                }}
            >
                <div>
                    <h3 style={{ margin: 0, fontSize: "15px", fontWeight: 600, color: "#111827" }}>
                        AI Document Assistant
                    </h3>
                    {documentName && (
                        <p style={{ margin: "2px 0 0", fontSize: "12px", color: "#6b7280" }}>
                            {documentName}
                        </p>
                    )}
                </div>
                {onClose && (
                    <button
                        type="button"
                        onClick={onClose}
                        className="secondary-button compact"
                    >
                        Close
                    </button>
                )}
            </div>

            <div
                style={{
                    flex: 1,
                    overflowY: "auto",
                    padding: "16px 4px",
                    display: "flex",
                    flexDirection: "column",
                    gap: "12px",
                }}
            >
                {messages.length === 0 && !loading && (
                    <div
                        style={{
                            margin: "auto",
                            textAlign: "center",
                            color: "#9ca3af",
                            fontSize: "13px",
                            maxWidth: "280px",
                        }}
                    >
                        Ask any question or request a summary of this document.
                    </div>
                )}

                {messages.map((msg, idx) =>
                    msg.role === "user" ? (
                        <div
                            key={idx}
                            style={{
                                alignSelf: "flex-end",
                                maxWidth: "82%",
                                background: "#2563eb",
                                color: "#ffffff",
                                padding: "10px 14px",
                                borderRadius: "14px 14px 4px 14px",
                                fontSize: "13.5px",
                                lineHeight: 1.5,
                                whiteSpace: "pre-wrap",
                            }}
                        >
                            {msg.text}
                        </div>
                    ) : (
                        <div
                            key={idx}
                            style={{
                                alignSelf: "flex-start",
                                maxWidth: "90%",
                                background: msg.error ? "#fef2f2" : "#f8fafc",
                                border: `1px solid ${msg.error ? "#fecaca" : "#e2e8f0"}`,
                                color: msg.error ? "#b91c1c" : "#1e293b",
                                padding: "12px 14px",
                                borderRadius: "14px 14px 14px 4px",
                                fontSize: "13.5px",
                                lineHeight: 1.55,
                            }}
                        >
                            {msg.error ? (
                                <span>{msg.error}</span>
                            ) : (
                                <>
                                    <div
                                        style={{
                                            display: "flex",
                                            flexWrap: "wrap",
                                            alignItems: "center",
                                            gap: "6px",
                                            marginBottom: "6px",
                                            fontSize: "11px",
                                        }}
                                    >
                                        <span
                                            style={{
                                                background: "#e2e8f0",
                                                color: "#334155",
                                                padding: "2px 7px",
                                                borderRadius: "999px",
                                                fontWeight: 600,
                                            }}
                                        >
                                            {msg.intent === "document_summary"
                                                ? "Full Summary"
                                                : msg.intent === "document_edit"
                                                  ? "Edit Proposal"
                                                  : "RAG Answer"}
                                        </span>
                                        {msg.cached && (
                                            <span
                                                style={{
                                                    background: "#dcfce7",
                                                    color: "#166534",
                                                    padding: "2px 7px",
                                                    borderRadius: "999px",
                                                    fontWeight: 600,
                                                }}
                                            >
                                                Cached
                                            </span>
                                        )}
                                        {msg.model && (
                                            <span style={{ color: "#64748b" }}>{msg.model}</span>
                                        )}
                                    </div>

                                    <div style={{ whiteSpace: "pre-wrap" }}>{msg.text}</div>

                                    {msg.proposedEdit && (
                                        <EditProposalCard
                                            proposedEdit={msg.proposedEdit}
                                            editState={msg.editState}
                                            onConfirm={() =>
                                                void handleConfirmEdit(idx, msg.proposedEdit.plan_id)
                                            }
                                            onCancel={() =>
                                                void handleCancelEdit(idx, msg.proposedEdit.plan_id)
                                            }
                                        />
                                    )}

                                    {/* {msg.sources && msg.sources.length > 0 && (
                                        <div
                                            style={{
                                                marginTop: "10px",
                                                paddingTop: "8px",
                                                borderTop: "1px solid #e2e8f0",
                                                fontSize: "11.5px",
                                                color: "#475569",
                                            }}
                                        >
                                            <strong style={{ display: "block", marginBottom: "4px" }}>
                                                Sources
                                            </strong>
                                            {msg.sources.map((src) => (
                                                <div key={src.source_id}>
                                                    <strong>[{src.source_id}]</strong> {src.document_name} (Chunk{" "}
                                                    {src.chunk_index}, Pages:{" "}
                                                    {(src.page_numbers || []).join(", ") || "N/A"})
                                                </div>
                                            ))}
                                        </div>
                                    )} */}
                                </>
                            )}
                        </div>
                    )
                )}

                {loading && (
                    <div
                        style={{
                            alignSelf: "flex-start",
                            background: "#f8fafc",
                            border: "1px solid #e2e8f0",
                            color: "#64748b",
                            padding: "10px 14px",
                            borderRadius: "14px 14px 14px 4px",
                            fontSize: "13px",
                        }}
                    >
                        Thinking...
                    </div>
                )}
                <div ref={messagesEndRef} />
            </div>

            <form
                onSubmit={(e) => {
                    e.preventDefault();
                    handleAsk();
                }}
                style={{
                    display: "flex",
                    gap: "8px",
                    paddingTop: "12px",
                    borderTop: "1px solid #e5e7eb",
                }}
            >
                <input
                    type="text"
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    placeholder="Message AI Assistant..."
                    style={{
                        flex: 1,
                        padding: "10px 12px",
                        borderRadius: "8px",
                        border: "1px solid #cbd5e1",
                        fontSize: "13.5px",
                        outline: "none",
                    }}
                />
                <button
                    type="submit"
                    disabled={loading || !question.trim()}
                    className="primary-button"
                >
                    Send
                </button>
            </form>
        </div>
    );
}

export function AIAssistantModal({ isOpen, onClose, projectId, documentId = null, documentName = null }) {
    if (!isOpen) return null;

    return (
        <div className="modal-overlay">
            <div
                className="modal"
                style={{ width: "100%", maxWidth: "680px", height: "75vh", display: "flex", flexDirection: "column" }}
            >
                <AIAssistantPanel
                    projectId={projectId}
                    documentId={documentId}
                    documentName={documentName}
                    onClose={onClose}
                />
            </div>
        </div>
    );
}

export default AIAssistantModal;
