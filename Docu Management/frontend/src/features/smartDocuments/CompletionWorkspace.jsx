import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, CheckCircle2, ChevronDown, ChevronRight } from "lucide-react";
import { smartDocumentService, errorMessage } from "../../services";
import { Alert } from "../../components/Alert";
import { CompletionChatPanel } from "./CompletionChatPanel";
import { FieldReviewPanel } from "./FieldReviewPanel";
import { DraftPreviewPanel } from "./DraftPreviewPanel";
import { FinalizeConfirmModal } from "./FinalizeConfirmModal";

export function CompletionWorkspace({
    projectId,
    sessionId,
    initialSession,
    template,
    onBackToTemplates,
}) {
    const [session, setSession] = useState(initialSession || null);
    const [validation, setValidation] = useState(null);
    const [loading, setLoading] = useState(!initialSession);
    const [error, setError] = useState("");
    const [chatError, setChatError] = useState("");
    const [sendingMessage, setSendingMessage] = useState(false);
    const [savingFieldKey, setSavingFieldKey] = useState(null);

    const [generatedDocument, setGeneratedDocument] = useState(null);
    const [isDraftStale, setIsDraftStale] = useState(false);
    const [rendering, setRendering] = useState(false);
    const [finalizing, setFinalizing] = useState(false);
    const [downloading, setDownloading] = useState(false);
    const [showFinalizeModal, setShowFinalizeModal] = useState(false);
    const [showFieldReview, setShowFieldReview] = useState(false);

    const isMountedRef = useRef(true);
    const activeKeyRef = useRef(`${projectId}:${sessionId}`);
    const loadSeqRef = useRef(0);
    const sendingRef = useRef(false);
    const savingRef = useRef(false);
    const renderingRef = useRef(false);
    const finalizingRef = useRef(false);

    useEffect(() => {
        isMountedRef.current = true;
        return () => {
            isMountedRef.current = false;
        };
    }, []);

    const refreshSessionState = useCallback(async () => {
        if (!projectId || !sessionId) return;
        const reqKey = `${projectId}:${sessionId}`;
        const seq = ++loadSeqRef.current;

        setLoading(true);
        setError("");
        try {
            const [sessData, valData, docData] = await Promise.all([
                smartDocumentService.getCompletionSession(projectId, sessionId),
                smartDocumentService.getValidation(projectId, sessionId),
                smartDocumentService
                    .getGeneratedDocument(projectId, sessionId)
                    .catch((docErr) => {
                        if (docErr?.response?.status === 404) return null;
                        throw docErr;
                    }),
            ]);
            if (
                !isMountedRef.current ||
                activeKeyRef.current !== reqKey ||
                loadSeqRef.current !== seq
            ) {
                return;
            }
            setSession(sessData);
            setValidation(valData);
            setGeneratedDocument(docData);
        } catch (err) {
            if (
                !isMountedRef.current ||
                activeKeyRef.current !== reqKey ||
                loadSeqRef.current !== seq
            ) {
                return;
            }
            setError(errorMessage(err, "Failed to load completion session"));
        } finally {
            if (
                isMountedRef.current &&
                activeKeyRef.current === reqKey &&
                loadSeqRef.current === seq
            ) {
                setLoading(false);
            }
        }
    }, [projectId, sessionId]);

    useEffect(() => {
        activeKeyRef.current = `${projectId}:${sessionId}`;
        loadSeqRef.current += 1;
        setSession(initialSession || null);
        setValidation(null);
        setGeneratedDocument(null);
        setIsDraftStale(false);
        setShowFinalizeModal(false);
        setError("");
        setChatError("");
        refreshSessionState();
    }, [projectId, sessionId, initialSession, refreshSessionState]);

    useEffect(() => {
        const handleGlobalRefresh = () => {
            refreshSessionState();
        };
        window.addEventListener("app:refresh", handleGlobalRefresh);
        return () => {
            window.removeEventListener("app:refresh", handleGlobalRefresh);
        };
    }, [refreshSessionState]);

    const handleSendMessage = async (message, conversationContext) => {
        if (!projectId || !sessionId || sendingRef.current) return null;

        const reqKey = `${projectId}:${sessionId}`;
        sendingRef.current = true;
        setSendingMessage(true);
        setChatError("");

        try {
            const result = await smartDocumentService.sendMessage(
                projectId,
                sessionId,
                message,
                conversationContext
            );
            if (!isMountedRef.current || activeKeyRef.current !== reqKey) {
                return null;
            }
            // Bump loadSeqRef so any older background load cannot overwrite newer state
            loadSeqRef.current += 1;
            if (result?.session) {
                setSession(result.session);
            }
            if (result?.appliedUpdates?.length > 0 && generatedDocument) {
                setIsDraftStale(true);
            }
            const valData = await smartDocumentService.getValidation(
                projectId,
                sessionId
            );
            if (isMountedRef.current && activeKeyRef.current === reqKey) {
                setValidation(valData);
            }
            return result;
        } catch (err) {
            if (isMountedRef.current && activeKeyRef.current === reqKey) {
                setChatError(errorMessage(err, "Failed to process message"));
            }
            return null;
        } finally {
            if (isMountedRef.current) {
                sendingRef.current = false;
                setSendingMessage(false);
            }
        }
    };

    const handleSaveField = async (fieldKey, value) => {
        if (!projectId || !sessionId || savingRef.current) return false;

        const reqKey = `${projectId}:${sessionId}`;
        savingRef.current = true;
        setSavingFieldKey(fieldKey);
        setError("");

        try {
            const updatedSession = await smartDocumentService.submitAnswers(
                projectId,
                sessionId,
                [{ fieldKey, value }]
            );
            if (!isMountedRef.current || activeKeyRef.current !== reqKey) {
                return false;
            }
            loadSeqRef.current += 1;
            setSession(updatedSession);
            if (generatedDocument) {
                setIsDraftStale(true);
            }
            const valData = await smartDocumentService.getValidation(
                projectId,
                sessionId
            );
            if (isMountedRef.current && activeKeyRef.current === reqKey) {
                setValidation(valData);
            }
            return true;
        } catch (err) {
            if (isMountedRef.current && activeKeyRef.current === reqKey) {
                setError(errorMessage(err, `Failed to update ${fieldKey}`));
            }
            return false;
        } finally {
            if (isMountedRef.current) {
                savingRef.current = false;
                setSavingFieldKey(null);
            }
        }
    };

    const handleRender = async () => {
        if (!projectId || !sessionId || renderingRef.current) return;

        const reqKey = `${projectId}:${sessionId}`;
        renderingRef.current = true;
        setRendering(true);
        setError("");

        try {
            const doc = await smartDocumentService.renderDocument(
                projectId,
                sessionId
            );
            if (!isMountedRef.current || activeKeyRef.current !== reqKey) {
                return;
            }
            setGeneratedDocument(doc);
            setIsDraftStale(false);
        } catch (err) {
            if (isMountedRef.current && activeKeyRef.current === reqKey) {
                setError(errorMessage(err, "Failed to generate draft document"));
            }
        } finally {
            if (isMountedRef.current) {
                renderingRef.current = false;
                setRendering(false);
            }
        }
    };

    const handleDownload = async () => {
        if (!projectId || !sessionId || downloading) return;

        const reqKey = `${projectId}:${sessionId}`;
        setDownloading(true);
        setError("");

        try {
            const freshDoc = await smartDocumentService.getGeneratedDocument(
                projectId,
                sessionId
            );
            if (!isMountedRef.current || activeKeyRef.current !== reqKey) {
                return;
            }
            setGeneratedDocument(freshDoc);
            if (freshDoc?.downloadUrl) {
                window.open(freshDoc.downloadUrl, "_blank", "noopener,noreferrer");
            }
        } catch (err) {
            if (isMountedRef.current && activeKeyRef.current === reqKey) {
                setError(errorMessage(err, "Failed to download document"));
            }
        } finally {
            if (isMountedRef.current) {
                setDownloading(false);
            }
        }
    };

    const handleFinalize = async () => {
        if (!projectId || !sessionId || finalizingRef.current) return;

        const reqKey = `${projectId}:${sessionId}`;
        finalizingRef.current = true;
        setFinalizing(true);
        setError("");

        try {
            const finalizedDoc = await smartDocumentService.finalizeDocument(
                projectId,
                sessionId
            );
            if (!isMountedRef.current || activeKeyRef.current !== reqKey) {
                return;
            }
            loadSeqRef.current += 1;
            setGeneratedDocument(finalizedDoc);
            setIsDraftStale(false);
            setShowFinalizeModal(false);

            const [sessData, valData] = await Promise.all([
                smartDocumentService.getCompletionSession(projectId, sessionId),
                smartDocumentService.getValidation(projectId, sessionId),
            ]);
            if (isMountedRef.current && activeKeyRef.current === reqKey) {
                setSession(sessData);
                setValidation(valData);
            }
        } catch (err) {
            if (isMountedRef.current && activeKeyRef.current === reqKey) {
                if (err?.response?.status === 409) {
                    setIsDraftStale(true);
                }
                setShowFinalizeModal(false);
                setError(errorMessage(err, "Failed to finalize document"));
            }
        } finally {
            if (isMountedRef.current) {
                finalizingRef.current = false;
                setFinalizing(false);
            }
        }
    };

    if (loading && !session) {
        return (
            <section className="panel">
                <p className="muted-text">Loading completion workspace...</p>
            </section>
        );
    }

    if (!session) {
        return (
            <section className="panel space-y-3">
                <Alert type="error" message={error} onDismiss={() => setError("")} />
                <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={onBackToTemplates}
                >
                    <ArrowLeft size={15} />
                    Back to Templates
                </button>
            </section>
        );
    }

    const status = session.status;
    const isReadOnly = status === "COMPLETED" || status === "CANCELLED";
    const missingRequired =
        validation?.missingRequiredFields ?? session.missingRequiredFields ?? [];
    const validationErrors =
        validation?.validationErrors ?? session.validationErrors ?? [];

    const requiredFields = (session.fields || []).filter((f) => f.required);
    const validRequiredCount = requiredFields.filter(
        (f) => f.status === "VALID"
    ).length;

    const firstMissingKey = missingRequired[0] || validationErrors[0]?.fieldKey;
    const defaultNextField = (session.fields || []).find(
        (f) => f.fieldKey === firstMissingKey
    );
    const defaultNextQuestion = defaultNextField
        ? {
              fieldKey: defaultNextField.fieldKey,
              label: defaultNextField.label,
              questionPrompt: defaultNextField.questionPrompt,
              required: defaultNextField.required,
          }
        : null;

    return (
        <div className="space-y-4">
            <section className="panel space-y-3">
                <div className="flex items-center justify-between flex-wrap gap-2">
                    <div className="flex items-center gap-3">
                        <div>
                            <h2 className="font-semibold text-lg">
                                {template?.name || "Completion Session"}
                            </h2>
                            <p className="text-xs text-gray-500">
                                Version {session.templateVersionNumber} &middot;{" "}
                                {validRequiredCount} of {requiredFields.length} required
                                fields valid
                            </p>
                        </div>
                    </div>

                    <div className="flex items-center gap-2">
                        <span className="badge">{status}</span>
                    </div>
                </div>

                {status === "READY" && (
                    <div className="flex items-center gap-2 text-sm text-green-800 bg-green-50 border border-green-200 rounded p-2.5">
                        <CheckCircle2 size={16} />
                        <span>
                            All required fields are valid. This session is ready for
                            draft document generation.
                        </span>
                    </div>
                )}

                {isReadOnly && (
                    <div className="text-sm text-gray-700 bg-gray-100 border border-gray-200 rounded p-2.5">
                        This session is <strong>{status}</strong> and is read-only.
                    </div>
                )}

                {status === "IN_PROGRESS" &&
                    (missingRequired.length > 0 || validationErrors.length > 0) && (
                        <div className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded p-2.5">
                            {missingRequired.length > 0 && (
                                <span>
                                    Missing required:{" "}
                                    <strong>{missingRequired.join(", ")}</strong>.{" "}
                                </span>
                            )}
                            {validationErrors.length > 0 && (
                                <span>
                                    Needs correction:{" "}
                                    <strong>
                                        {validationErrors.map((e) => e.fieldKey).join(", ")}
                                    </strong>
                                    .
                                </span>
                            )}
                        </div>
                    )}
            </section>

            <Alert type="error" message={error} onDismiss={() => setError("")} />

            <CompletionChatPanel
                key={session.id}
                templateName={
                    session.templateName || template?.name || "Document"
                }
                isReadOnly={isReadOnly}
                sending={sendingMessage}
                error={chatError}
                onDismissError={() => setChatError("")}
                defaultNextQuestion={defaultNextQuestion}
                onSendMessage={handleSendMessage}
            />

            <section className="sd-panel" style={{ padding: "0.85rem 1.15rem" }}>
                <button
                    type="button"
                    className="w-full flex items-center justify-between gap-2 text-left"
                    onClick={() => setShowFieldReview((prev) => !prev)}
                    aria-expanded={showFieldReview}
                >
                    <div className="flex items-center gap-2">
                        {showFieldReview ? (
                            <ChevronDown size={16} />
                        ) : (
                            <ChevronRight size={16} />
                        )}
                        <span className="font-semibold text-sm">
                            Review your answers
                        </span>
                        <span className="text-xs text-gray-500">
                            ({validRequiredCount} of {requiredFields.length}{" "}
                            required fields completed)
                        </span>
                    </div>
                    <span className="text-xs text-blue-600 font-medium">
                        {showFieldReview ? "Hide" : "Show"}
                    </span>
                </button>

                {showFieldReview && (
                    <div className="mt-3 pt-3 border-t border-gray-200">
                        <FieldReviewPanel
                            fields={session.fields}
                            templateFields={template?.publishedVersion?.fields}
                            isReadOnly={isReadOnly}
                            savingFieldKey={savingFieldKey}
                            onSaveField={handleSaveField}
                        />
                    </div>
                )}
            </section>

            <DraftPreviewPanel
                session={session}
                generatedDocument={generatedDocument}
                isDraftStale={isDraftStale}
                rendering={rendering}
                finalizing={finalizing}
                downloading={downloading}
                onRender={handleRender}
                onOpenFinalize={() => setShowFinalizeModal(true)}
                onDownload={handleDownload}
            />

            <FinalizeConfirmModal
                isOpen={showFinalizeModal}
                fileName={generatedDocument?.fileName || "Document"}
                versionNumber={generatedDocument?.versionNumber || 1}
                finalizing={finalizing}
                onClose={() => setShowFinalizeModal(false)}
                onConfirm={handleFinalize}
            />
        </div>
    );
}

export default CompletionWorkspace;
