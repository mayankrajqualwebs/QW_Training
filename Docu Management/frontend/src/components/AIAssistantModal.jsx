import { useCallback, useEffect, useRef, useState } from "react";
import { aiService, sanitizeConversationHistory } from "../services/aiService";
import { errorMessage } from "../utils/error";
import { EditProposalCard } from "../features/files/components/EditProposalCard";

export function isRequestContextCurrent(captured, current) {
    if (!current?.mounted) return false;
    if (String(captured.projectId || "") !== String(current.projectId || "")) return false;
    if (String(captured.conversationId || "") !== String(current.conversationId || "")) return false;
    return true;
}

export function shouldSyncActiveDocument(syncedMap, conversationId, documentId) {
    if (!conversationId) return false;
    const desired = documentId || null;
    if (!syncedMap.has(conversationId)) return true;
    return (syncedMap.get(conversationId) || null) !== desired;
}

export function createSingleFlightCreator(createFn) {
    let inFlight = null;
    return async (...args) => {
        if (inFlight) {
            return inFlight;
        }
        inFlight = Promise.resolve(createFn(...args)).finally(() => {
            inFlight = null;
        });
        return inFlight;
    };
}

function mapServerMessages(serverMessages = []) {
    return serverMessages.map((m) => {
        const meta = m.metadata || {};
        const proposedEdit = m.proposed_edit || null;
        return {
            id: m.id,
            role: m.role,
            text: m.content || "",
            intent: m.intent || null,
            cached: meta.cached ?? null,
            model: meta.model ?? null,
            sources: meta.sources || [],
            proposedEdit,
            editState: proposedEdit
                ? {
                      status: proposedEdit.status || "PENDING",
                      submittingAction: null,
                      error: "",
                      refreshWarning: "",
                      result: null,
                  }
                : null,
        };
    });
}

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
    const [conversations, setConversations] = useState([]);
    const [activeConversationId, setActiveConversationId] = useState(null);
    const [loadingConversations, setLoadingConversations] = useState(false);
    const [conversationError, setConversationError] = useState("");
    const messagesEndRef = useRef(null);
    const inFlightPlansRef = useRef(new Set());
    const syncedDocByConvoRef = useRef(new Map());
    const createConvoInFlightRef = useRef(null);
    const isMountedRef = useRef(true);
    const activeContextRef = useRef({
        mounted: true,
        projectId,
        conversationId: null,
    });
    const activeRequestIdRef = useRef(0);

    useEffect(() => {
        isMountedRef.current = true;
        activeContextRef.current = {
            mounted: true,
            projectId,
            conversationId: activeConversationId,
        };
        return () => {
            isMountedRef.current = false;
            activeContextRef.current = {
                ...activeContextRef.current,
                mounted: false,
            };
        };
    }, [projectId, activeConversationId]);

    useEffect(() => {
        // Switching project or conversation clears in-flight loading state for the new view
        activeRequestIdRef.current += 1;
        setLoading(false);
    }, [projectId, activeConversationId]);

    useEffect(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }, [messages, loading]);

    const storageKey = projectId ? `ai_active_convo_${projectId}` : null;

    const loadConversationMessages = useCallback(
        async (convoId) => {
            if (!projectId || !convoId) {
                setMessages([]);
                return;
            }
            const reqProjectId = projectId;
            setLoadingConversations(true);
            setConversationError("");
            try {
                const detail = await aiService.getConversation(reqProjectId, convoId);
                if (!isMountedRef.current || activeContextRef.current.projectId !== reqProjectId) {
                    return;
                }
                const serverDocId = detail?.conversation?.active_document_id || null;
                syncedDocByConvoRef.current.set(convoId, serverDocId);
                setMessages(mapServerMessages(detail?.messages || []));
                setActiveConversationId(convoId);
                if (storageKey) {
                    localStorage.setItem(storageKey, convoId);
                }
            } catch (err) {
                if (!isMountedRef.current || activeContextRef.current.projectId !== reqProjectId) {
                    return;
                }
                setConversationError(errorMessage(err));
                setActiveConversationId(null);
                setMessages([]);
                if (storageKey) {
                    localStorage.removeItem(storageKey);
                }
            } finally {
                if (isMountedRef.current && activeContextRef.current.projectId === reqProjectId) {
                    setLoadingConversations(false);
                }
            }
        },
        [projectId, storageKey]
    );

    useEffect(() => {
        if (!projectId) return;
        const reqProjectId = projectId;
        let cancelled = false;

        async function initConversations() {
            setLoadingConversations(true);
            setConversationError("");
            try {
                const list = await aiService.listConversations(reqProjectId);
                if (cancelled || activeContextRef.current.projectId !== reqProjectId) return;
                const rows = Array.isArray(list) ? list : [];
                setConversations(rows);

                const savedId = storageKey ? localStorage.getItem(storageKey) : null;
                const targetId =
                    (savedId && rows.some((c) => c.id === savedId) && savedId) ||
                    (rows[0]?.id ?? null);

                if (targetId) {
                    const detail = await aiService.getConversation(reqProjectId, targetId);
                    if (cancelled || activeContextRef.current.projectId !== reqProjectId) return;
                    const serverDocId = detail?.conversation?.active_document_id || null;
                    syncedDocByConvoRef.current.set(targetId, serverDocId);
                    setActiveConversationId(targetId);
                    setMessages(mapServerMessages(detail?.messages || []));
                    if (storageKey) {
                        localStorage.setItem(storageKey, targetId);
                    }
                } else {
                    setActiveConversationId(null);
                    setMessages([]);
                }
            } catch (err) {
                if (!cancelled && activeContextRef.current.projectId === reqProjectId) {
                    setConversationError(errorMessage(err));
                }
            } finally {
                if (!cancelled && activeContextRef.current.projectId === reqProjectId) {
                    setLoadingConversations(false);
                }
            }
        }

        void initConversations();
        return () => {
            cancelled = true;
        };
    }, [projectId, storageKey]);

    useEffect(() => {
        if (!projectId || !activeConversationId) return;
        if (!shouldSyncActiveDocument(syncedDocByConvoRef.current, activeConversationId, documentId)) {
            return;
        }
        const desiredDocId = documentId || null;
        syncedDocByConvoRef.current.set(activeConversationId, desiredDocId);
        void aiService
            .updateConversation(projectId, activeConversationId, {
                activeDocumentId: desiredDocId,
            })
            .catch(() => {
                syncedDocByConvoRef.current.delete(activeConversationId);
            });
    }, [projectId, activeConversationId, documentId]);

    const createConversationSingleFlight = useCallback(
        (reqProjectId, activeDocId) => {
            if (createConvoInFlightRef.current) {
                return createConvoInFlightRef.current;
            }
            const promise = aiService
                .createConversation(reqProjectId, {
                    activeDocumentId: activeDocId || null,
                })
                .then((created) => {
                    syncedDocByConvoRef.current.set(created.id, activeDocId || null);
                    return created;
                })
                .finally(() => {
                    if (createConvoInFlightRef.current === promise) {
                        createConvoInFlightRef.current = null;
                    }
                });
            createConvoInFlightRef.current = promise;
            return promise;
        },
        []
    );

    const handleNewConversation = async () => {
        if (!projectId || loading || loadingConversations || createConvoInFlightRef.current) return;
        const activeConvo = conversations.find((c) => c.id === activeConversationId);
        if (activeConvo && activeConvo.title === "New conversation" && messages.length === 0) {
            return;
        }
        const reqProjectId = projectId;
        setConversationError("");
        try {
            const created = await createConversationSingleFlight(reqProjectId, documentId);
            if (!isMountedRef.current || activeContextRef.current.projectId !== reqProjectId) {
                return;
            }
            setConversations((prev) =>
                prev.some((c) => c.id === created.id) ? prev : [created, ...prev]
            );
            setActiveConversationId(created.id);
            setMessages([]);
            if (storageKey) {
                localStorage.setItem(storageKey, created.id);
            }
        } catch (err) {
            setConversationError(errorMessage(err));
        }
    };

    const handleDeleteConversation = async () => {
        if (!projectId || !activeConversationId || loading || loadingConversations) return;
        const deletingId = activeConversationId;
        setConversationError("");
        try {
            await aiService.deleteConversation(projectId, deletingId);
            const remaining = conversations.filter((c) => c.id !== deletingId);
            setConversations(remaining);
            const nextId = remaining[0]?.id ?? null;
            if (nextId) {
                await loadConversationMessages(nextId);
            } else {
                setActiveConversationId(null);
                setMessages([]);
                if (storageKey) {
                    localStorage.removeItem(storageKey);
                }
            }
        } catch (err) {
            setConversationError(errorMessage(err));
        }
    };

    const handleAsk = async () => {
        const q = question.trim();
        if (!q || loading || !projectId) return;

        const reqProjectId = projectId;
        const reqInitialConvoId = activeConversationId;
        const reqId = ++activeRequestIdRef.current;

        const recentHistory = sanitizeConversationHistory(messages);
        setQuestion("");
        setConversationError("");
        setMessages((prev) => [...prev, { role: "user", text: q }]);
        setLoading(true);

        try {
            let convoId = reqInitialConvoId;
            if (!convoId) {
                const created = await createConversationSingleFlight(reqProjectId, documentId);
                convoId = created.id;
                if (
                    !isRequestContextCurrent(
                        { projectId: reqProjectId, conversationId: reqInitialConvoId },
                        activeContextRef.current
                    )
                ) {
                    return;
                }
                activeContextRef.current = {
                    ...activeContextRef.current,
                    conversationId: convoId,
                };
                setConversations((prev) =>
                    prev.some((c) => c.id === created.id) ? prev : [created, ...prev]
                );
                setActiveConversationId(convoId);
                if (storageKey) {
                    localStorage.setItem(storageKey, convoId);
                }
            }

            const sent = await aiService.sendConversationMessage(reqProjectId, convoId, {
                question: q,
                documentId,
            });

            if (
                !isRequestContextCurrent(
                    { projectId: reqProjectId, conversationId: convoId },
                    activeContextRef.current
                )
            ) {
                return;
            }

            const res = sent?.response || {};
            const assistantMsg = sent?.assistant_message;

            setMessages((prev) => [
                ...prev.slice(0, -1),
                {
                    id: sent?.user_message?.id,
                    role: "user",
                    text: q,
                },
                {
                    id: assistantMsg?.id,
                    role: "assistant",
                    text: res.summary || res.answer || assistantMsg?.content || "",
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

            setConversations((prev) =>
                prev.map((c) =>
                    c.id === convoId && c.title === "New conversation"
                        ? { ...c, title: q.slice(0, 80) }
                        : c
                )
            );
        } catch (err) {
            if (
                !isRequestContextCurrent(
                    { projectId: reqProjectId, conversationId: activeContextRef.current.conversationId },
                    { ...activeContextRef.current, projectId: reqProjectId }
                ) ||
                activeRequestIdRef.current !== reqId
            ) {
                return;
            }
            // Remove optimistic user turn and restore input so retrying never duplicates messages
            setMessages((prev) => [
                ...prev.slice(0, -1),
                {
                    role: "assistant",
                    error: errorMessage(err),
                },
            ]);
            setQuestion(q);
            void recentHistory;
        } finally {
            if (isMountedRef.current && activeRequestIdRef.current === reqId) {
                setLoading(false);
            }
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
                    flexDirection: "column",
                    gap: "8px",
                    paddingBottom: "12px",
                    borderBottom: "1px solid #e5e7eb",
                }}
            >
                <div
                    style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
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

                <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                    <select
                        aria-label="Conversation"
                        value={activeConversationId || ""}
                        onChange={(e) => void loadConversationMessages(e.target.value)}
                        disabled={loadingConversations || loading}
                        style={{
                            flex: 1,
                            minWidth: 0,
                            padding: "5px 8px",
                            borderRadius: "6px",
                            border: "1px solid #cbd5e1",
                            fontSize: "12.5px",
                            background: "#ffffff",
                        }}
                    >
                        {conversations.length === 0 ? (
                            <option value="">New conversation</option>
                        ) : (
                            conversations.map((c) => (
                                <option key={c.id} value={c.id}>
                                    {c.title || "Untitled conversation"}
                                </option>
                            ))
                        )}
                    </select>
                    <button
                        type="button"
                        onClick={() => void handleNewConversation()}
                        disabled={loading || loadingConversations}
                        className="secondary-button compact"
                    >
                        New
                    </button>
                    {activeConversationId && (
                        <button
                            type="button"
                            onClick={() => void handleDeleteConversation()}
                            disabled={loading || loadingConversations}
                            className="secondary-button compact"
                        >
                            Delete
                        </button>
                    )}
                </div>
                {conversationError && (
                    <div style={{ fontSize: "12px", color: "#991b1b" }}>{conversationError}</div>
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
