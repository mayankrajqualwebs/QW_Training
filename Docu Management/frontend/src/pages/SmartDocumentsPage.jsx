import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { useWorkspace } from "../hooks/useWorkspace";
import { smartDocumentService, errorMessage } from "../services";
import { Alert } from "../components/Alert";
import { EmptyMessage } from "../components/EmptyMessage";
import { TemplateSelector } from "../features/smartDocuments/TemplateSelector";
import { CompletionWorkspace } from "../features/smartDocuments/CompletionWorkspace";

export function SmartDocumentsPage() {
    const { projectId, selectedProject } = useWorkspace();

    const [templates, setTemplates] = useState([]);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");

    const [selectedTemplate, setSelectedTemplate] = useState(null);
    const [session, setSession] = useState(null);
    const [startingSession, setStartingSession] = useState(false);

    const activeProjectRef = useRef(projectId);
    const requestIdRef = useRef(0);
    const isMountedRef = useRef(true);
    const startingSessionRef = useRef(false);

    useEffect(() => {
        isMountedRef.current = true;
        return () => {
            isMountedRef.current = false;
        };
    }, []);

    const loadTemplates = useCallback(async () => {
        if (!projectId) {
            setTemplates([]);
            return;
        }

        const reqProjectId = projectId;
        const reqId = ++requestIdRef.current;
        setLoading(true);
        setError("");

        try {
            const data = await smartDocumentService.listTemplates(reqProjectId);
            if (
                !isMountedRef.current ||
                activeProjectRef.current !== reqProjectId ||
                requestIdRef.current !== reqId
            ) {
                return;
            }
            setTemplates(Array.isArray(data?.templates) ? data.templates : []);
        } catch (err) {
            if (
                !isMountedRef.current ||
                activeProjectRef.current !== reqProjectId ||
                requestIdRef.current !== reqId
            ) {
                return;
            }
            setError(errorMessage(err, "Failed to load templates"));
        } finally {
            if (
                isMountedRef.current &&
                activeProjectRef.current === reqProjectId &&
                requestIdRef.current === reqId
            ) {
                setLoading(false);
            }
        }
    }, [projectId]);

    useEffect(() => {
        activeProjectRef.current = projectId;
        requestIdRef.current += 1;
        setSelectedTemplate(null);
        setSession(null);
        setError("");
        startingSessionRef.current = false;
        setStartingSession(false);
        loadTemplates();
    }, [projectId, loadTemplates]);

    const handleStartSession = async (template) => {
        if (!projectId || !template || startingSessionRef.current) {
            return;
        }

        const reqProjectId = projectId;
        startingSessionRef.current = true;
        setSelectedTemplate(template);
        setStartingSession(true);
        setError("");

        try {
            const created = await smartDocumentService.startCompletionSession(
                reqProjectId,
                template.id
            );
            if (
                !isMountedRef.current ||
                activeProjectRef.current !== reqProjectId
            ) {
                return;
            }
            setSession(created);
        } catch (err) {
            if (
                !isMountedRef.current ||
                activeProjectRef.current !== reqProjectId
            ) {
                return;
            }
            setError(errorMessage(err, "Failed to start completion session"));
        } finally {
            if (isMountedRef.current) {
                startingSessionRef.current = false;
                setStartingSession(false);
            }
        }
    };

    if (!projectId) {
        return (
            <section className="panel">
                <EmptyMessage message="Select a project to browse Smart Document templates." />
            </section>
        );
    }

    return (
        <div className="space-y-4">
            <section className="panel">
                <div className="panel-head">
                    <div>
                        <h1>Smart Documents</h1>
                        <p className="muted-text">
                            Active project:{" "}
                            <strong>{selectedProject?.name || projectId}</strong>
                        </p>
                    </div>
                    <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={loadTemplates}
                        disabled={loading || startingSession}
                    >
                        <RefreshCw size={15} />
                        Refresh
                    </button>
                </div>
            </section>

            <Alert
                type="error"
                message={error}
                onDismiss={() => setError("")}
            />

            {session ? (
                <CompletionWorkspace
                    projectId={projectId}
                    sessionId={session.id}
                    initialSession={session}
                    template={selectedTemplate}
                    onBackToTemplates={() => {
                        setSession(null);
                        setSelectedTemplate(null);
                    }}
                />
            ) : (
                <TemplateSelector
                    templates={templates}
                    loading={loading}
                    selectedTemplateId={selectedTemplate?.id || null}
                    startingSession={startingSession}
                    onSelectTemplate={(tpl) => setSelectedTemplate(tpl)}
                    onStartSession={handleStartSession}
                />
            )}
        </div>
    );
}

export default SmartDocumentsPage;
