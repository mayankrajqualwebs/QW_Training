import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useWorkspace } from "../hooks/useWorkspace";
import { smartDocumentService, errorMessage } from "../services";
import { Alert } from "../components/Alert";
import { EmptyMessage } from "../components/EmptyMessage";
import { TemplateSelector } from "../features/smartDocuments/TemplateSelector";
import { CompletionWorkspace } from "../features/smartDocuments/CompletionWorkspace";
import { TemplateManagementDashboard } from "../features/smartDocuments/TemplateManagementDashboard";
import { CreateTemplateModal } from "../features/smartDocuments/CreateTemplateModal";
import { TemplateFieldBuilder } from "../features/smartDocuments/TemplateFieldBuilder";
import "../styles/smartDocuments.css";

export function SmartDocumentsPage() {
    const navigate = useNavigate();
    const { projectId, selectedProject, selectedOrganization } = useWorkspace();
    const canManageTemplates =
        selectedOrganization?.role === "OWNER" ||
        selectedOrganization?.role === "ADMIN";

    const [activeMode, setActiveMode] = useState("use"); // "use" | "manage"
    const [statusFilter, setStatusFilter] = useState("ALL");

    const [templates, setTemplates] = useState([]);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");
    const [successMessage, setSuccessMessage] = useState("");

    const [selectedTemplate, setSelectedTemplate] = useState(null);
    const [session, setSession] = useState(null);
    const [startingSession, setStartingSession] = useState(false);
    const [showCreateModal, setShowCreateModal] = useState(false);
    const [configuringContext, setConfiguringContext] = useState(null);
    const [detectedFieldsByVersionId, setDetectedFieldsByVersionId] = useState({});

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
        const filterArg =
            canManageTemplates && activeMode === "manage" ? statusFilter : null;
        setLoading(true);
        setError("");

        try {
            const data = await smartDocumentService.listTemplates(
                reqProjectId,
                filterArg
            );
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
    }, [projectId, canManageTemplates, activeMode, statusFilter]);

    useEffect(() => {
        activeProjectRef.current = projectId;
        requestIdRef.current += 1;
        setSelectedTemplate(null);
        setSession(null);
        setShowCreateModal(false);
        setConfiguringContext(null);
        setDetectedFieldsByVersionId({});
        setError("");
        setSuccessMessage("");
        startingSessionRef.current = false;
        setStartingSession(false);
        if (!canManageTemplates) {
            setActiveMode("use");
        }
    }, [projectId, canManageTemplates]);

    useEffect(() => {
        loadTemplates();
    }, [loadTemplates]);

    useEffect(() => {
        const handleGlobalRefresh = () => {
            loadTemplates();
        };
        window.addEventListener("app:refresh", handleGlobalRefresh);
        return () => {
            window.removeEventListener("app:refresh", handleGlobalRefresh);
        };
    }, [loadTemplates]);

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
            navigate(`/workspace/smart-documents/sessions/${created.id}`, {
                state: { initialSession: created, template },
            });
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

    const handleTemplateCreated = (createdTemplate, detectedFields = []) => {
        setShowCreateModal(false);
        if (!createdTemplate) {
            loadTemplates();
            return;
        }
        const initialDraft = (createdTemplate.versions || []).find(
            (v) => v.status === "DRAFT"
        );
        if (
            initialDraft?.id &&
            Array.isArray(detectedFields) &&
            detectedFields.length > 0
        ) {
            setDetectedFieldsByVersionId((prev) => ({
                ...prev,
                [initialDraft.id]: detectedFields,
            }));
        }
        setSuccessMessage(
            `Template "${createdTemplate.name || "Untitled"}" created (v1 DRAFT). Configure fields below and publish when ready.`
        );
        if (initialDraft?.id) {
            setConfiguringContext({
                template: createdTemplate,
                version: initialDraft,
            });
        }
        loadTemplates();
    };

    const handleOpenConfigureFields = async (tpl, draftVer) => {
        if (!projectId || !tpl || !draftVer) return;
        setError("");
        try {
            const freshTemplate = await smartDocumentService.getTemplate(
                projectId,
                tpl.id
            );
            const freshDraft =
                (freshTemplate.versions || []).find(
                    (v) => v.id === draftVer.id
                ) || draftVer;
            setConfiguringContext({
                template: freshTemplate,
                version: freshDraft,
            });
        } catch (err) {
            setError(errorMessage(err, "Failed to load template details"));
        }
    };

    const handleCreateDraftVersion = async (tpl) => {
        if (!projectId || !tpl) return;
        const payload = tpl.publishedVersion?.id
            ? { copyFieldsFromVersionId: tpl.publishedVersion.id }
            : {};
        const createdDraft = await smartDocumentService.createTemplateVersion(
            projectId,
            tpl.id,
            payload
        );
        const freshTemplate = await smartDocumentService.getTemplate(
            projectId,
            tpl.id
        );
        const matchedDraft =
            (freshTemplate.versions || []).find(
                (v) => v.id === createdDraft.id
            ) || createdDraft;
        setSuccessMessage(
            `Draft v${matchedDraft.versionNumber} created for "${freshTemplate.name}".`
        );
        setConfiguringContext({
            template: freshTemplate,
            version: matchedDraft,
        });
        loadTemplates();
    };

    const handleTemplatePublished = (publishedTemplate) => {
        setDetectedFieldsByVersionId((prev) => {
            const versionIds = (publishedTemplate.versions || []).map((v) => v.id);
            if (publishedTemplate.publishedVersionId) {
                versionIds.push(publishedTemplate.publishedVersionId);
            }
            const hasAny = versionIds.some((id) => Boolean(prev[id]));
            if (!hasAny) return prev;
            const next = { ...prev };
            versionIds.forEach((id) => {
                delete next[id];
            });
            return next;
        });
        setConfiguringContext(null);
        setSuccessMessage(
            `Template "${publishedTemplate.name}" published (v${publishedTemplate.publishedVersion?.versionNumber ?? ""}).`
        );
        loadTemplates();
    };

    if (!projectId) {
        return (
            <section className="panel">
                <EmptyMessage message="Select a project to browse Smart Document templates." />
            </section>
        );
    }

    const effectiveMode = canManageTemplates ? activeMode : "use";

    return (
        <div className="sd-scope">
            <section className="sd-panel">
                <div className="sd-header">
                    <div>
                        <h1 className="sd-title">Smart Documents</h1>
                        <p className="sd-subtitle">
                            Active project:{" "}
                            <strong>{selectedProject?.name || projectId}</strong>
                        </p>
                    </div>
                    <div className="sd-actions">
                        {canManageTemplates && !session && (
                            <div className="sd-tabs" role="tablist">
                                <button
                                    type="button"
                                    role="tab"
                                    aria-selected={effectiveMode === "use"}
                                    className={`sd-tab ${effectiveMode === "use"
                                            ? "sd-tab-active"
                                            : ""
                                        }`}
                                    onClick={() => setActiveMode("use")}
                                >
                                    Use Templates
                                </button>
                                <button
                                    type="button"
                                    role="tab"
                                    aria-selected={effectiveMode === "manage"}
                                    className={`sd-tab ${effectiveMode === "manage"
                                            ? "sd-tab-active"
                                            : ""
                                        }`}
                                    onClick={() => setActiveMode("manage")}
                                >
                                    Manage Templates
                                </button>
                            </div>
                        )}
                    </div>
                </div>
            </section>

            <Alert
                type="success"
                message={successMessage}
                onDismiss={() => setSuccessMessage("")}
            />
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
            ) : effectiveMode === "manage" ? (
                configuringContext ? (
                    <TemplateFieldBuilder
                        key={configuringContext.version.id}
                        projectId={projectId}
                        template={configuringContext.template}
                        version={configuringContext.version}
                        detectedFields={
                            detectedFieldsByVersionId[
                            configuringContext.version.id
                            ] || []
                        }
                        onBack={() => {
                            setConfiguringContext(null);
                            loadTemplates();
                        }}
                        onTemplateUpdated={(updatedTpl) => {
                            const updatedVer = (updatedTpl.versions || []).find(
                                (v) => v.id === configuringContext.version.id
                            );
                            if (updatedVer) {
                                setConfiguringContext({
                                    template: updatedTpl,
                                    version: updatedVer,
                                });
                            }
                            loadTemplates();
                        }}
                        onPublished={handleTemplatePublished}
                    />
                ) : (
                    <>
                        <TemplateManagementDashboard
                            projectId={projectId}
                            templates={templates}
                            loading={loading}
                            error={error}
                            statusFilter={statusFilter}
                            onStatusFilterChange={setStatusFilter}
                            onRefresh={loadTemplates}
                            onOpenCreate={() => setShowCreateModal(true)}
                            onConfigureFields={handleOpenConfigureFields}
                            onCreateDraftVersion={handleCreateDraftVersion}
                            onPublished={handleTemplatePublished}
                        />
                        <CreateTemplateModal
                            isOpen={showCreateModal}
                            projectId={projectId}
                            onClose={() => setShowCreateModal(false)}
                            onCreated={handleTemplateCreated}
                        />
                    </>
                )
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
