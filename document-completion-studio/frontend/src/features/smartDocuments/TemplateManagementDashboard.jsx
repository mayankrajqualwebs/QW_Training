import { useState } from "react";
import {
    Archive,
    Edit3,
    FilePlus2,
    Plus,
    Rocket,
    Settings2,
} from "lucide-react";
import { Alert } from "../../components/Alert";
import { EmptyMessage } from "../../components/EmptyMessage";
import { Modal } from "../../components/Modal";
import { smartDocumentService, errorMessage } from "../../services";

const STATUS_FILTERS = ["ALL", "DRAFT", "PUBLISHED", "ARCHIVED"];

export function TemplateManagementDashboard({
    projectId,
    templates,
    loading,
    error,
    statusFilter,
    onStatusFilterChange,
    onRefresh,
    onOpenCreate,
    onConfigureFields,
    onCreateDraftVersion,
    onPublished,
}) {
    const [editingTemplate, setEditingTemplate] = useState(null);
    const [editName, setEditName] = useState("");
    const [editDescription, setEditDescription] = useState("");
    const [savingEdit, setSavingEdit] = useState(false);

    const [archivingTemplate, setArchivingTemplate] = useState(null);
    const [archiving, setArchiving] = useState(false);

    const [publishingTarget, setPublishingTarget] = useState(null);
    const [publishing, setPublishing] = useState(false);
    const [creatingDraftId, setCreatingDraftId] = useState(null);

    const [actionError, setActionError] = useState("");

    const openEditModal = (tpl) => {
        setEditingTemplate(tpl);
        setEditName(tpl.name || "");
        setEditDescription(tpl.description || "");
        setActionError("");
    };

    const handleSaveMetadata = async (e) => {
        e.preventDefault();
        if (!editingTemplate || savingEdit) return;
        const trimmedName = editName.trim();
        if (trimmedName.length < 2) {
            setActionError("Template name must be at least 2 characters.");
            return;
        }

        setSavingEdit(true);
        setActionError("");
        try {
            await smartDocumentService.updateTemplate(projectId, editingTemplate.id, {
                name: trimmedName,
                description: editDescription.trim() || null,
            });
            setEditingTemplate(null);
            onRefresh();
        } catch (err) {
            setActionError(errorMessage(err, "Failed to update template metadata"));
        } finally {
            setSavingEdit(false);
        }
    };

    const handleConfirmArchive = async () => {
        if (!archivingTemplate || archiving) return;
        setArchiving(true);
        setActionError("");
        try {
            await smartDocumentService.archiveTemplate(projectId, archivingTemplate.id);
            setArchivingTemplate(null);
            onRefresh();
        } catch (err) {
            setActionError(errorMessage(err, "Failed to archive template"));
        } finally {
            setArchiving(false);
        }
    };

    const handleConfirmPublish = async () => {
        if (!publishingTarget || publishing) return;
        setPublishing(true);
        setActionError("");
        try {
            const published = await smartDocumentService.publishTemplateVersion(
                projectId,
                publishingTarget.template.id,
                publishingTarget.version.id
            );
            setPublishingTarget(null);
            if (onPublished) {
                onPublished(published);
            } else {
                onRefresh();
            }
        } catch (err) {
            setPublishingTarget(null);
            setActionError(
                errorMessage(
                    err,
                    "Publish validation failed. Ensure all fields and document mappings are valid."
                )
            );
        } finally {
            setPublishing(false);
        }
    };

    const handleCreateDraft = async (tpl) => {
        if (!onCreateDraftVersion || creatingDraftId) return;
        setCreatingDraftId(tpl.id);
        setActionError("");
        try {
            await onCreateDraftVersion(tpl);
        } catch (err) {
            setActionError(errorMessage(err, "Failed to create draft version"));
        } finally {
            setCreatingDraftId(null);
        }
    };

    return (
        <section className="sd-panel" style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
            <div className="sd-header">
                <div>
                    <h2 className="sd-section-title">Template Management</h2>
                    <p className="sd-subtitle">
                        Upload DOCX or fillable PDF templates, manage metadata, configure fields, and publish versions.
                    </p>
                </div>
                <div className="sd-actions">
                    <button
                        type="button"
                        className="sd-btn sd-btn-primary"
                        onClick={onOpenCreate}
                    >
                        <Plus size={14} />
                        Create Template
                    </button>
                </div>
            </div>

            <div className="sd-filters">
                {STATUS_FILTERS.map((st) => (
                    <button
                        key={st}
                        type="button"
                        className={`sd-filter-pill ${
                            statusFilter === st ? "sd-filter-pill-active" : ""
                        }`}
                        onClick={() => onStatusFilterChange(st)}
                    >
                        {st === "ALL" ? "All" : st.charAt(0) + st.slice(1).toLowerCase()}
                    </button>
                ))}
            </div>

            <Alert
                type="error"
                message={error || actionError}
                onDismiss={() => setActionError("")}
            />

            {loading ? (
                <p className="sd-loading">Loading templates...</p>
            ) : templates.length === 0 ? (
                <EmptyMessage message="No templates found for the selected filter." />
            ) : (
                <div className="sd-template-list">
                    {templates.map((tpl) => {
                        const versions = tpl.versions || [];
                        const latestVer = versions[versions.length - 1];
                        const draftVer = versions.find((v) => v.status === "DRAFT");
                        const isArchived = tpl.status === "ARCHIVED";
                        const statusClass =
                            tpl.status === "PUBLISHED"
                                ? "sd-badge-published"
                                : tpl.status === "DRAFT"
                                ? "sd-badge-draft"
                                : "sd-badge-archived";

                        return (
                            <div key={tpl.id} className="sd-template-card">
                                <div className="sd-template-info">
                                    <div className="sd-template-heading">
                                        <span className="sd-template-name">
                                            {tpl.name}
                                        </span>
                                        <span className="sd-badge sd-badge-format">
                                            {tpl.format}
                                        </span>
                                        <span className={`sd-badge ${statusClass}`}>
                                            {tpl.status}
                                        </span>
                                    </div>
                                    {tpl.description && (
                                        <p className="sd-template-desc">
                                            {tpl.description}
                                        </p>
                                    )}
                                    <p className="sd-template-meta">
                                        {versions.length}{" "}
                                        {versions.length === 1 ? "version" : "versions"}
                                        {latestVer
                                            ? ` · Latest v${latestVer.versionNumber} (${latestVer.status}, ${latestVer.fields?.length ?? 0} fields)`
                                            : ""}
                                        {tpl.publishedVersion
                                            ? ` · Published v${tpl.publishedVersion.versionNumber}`
                                            : ""}
                                    </p>
                                </div>

                                {!isArchived && (
                                    <div className="sd-actions">
                                        <button
                                            type="button"
                                            className="sd-btn sd-btn-secondary sd-btn-sm"
                                            onClick={() => openEditModal(tpl)}
                                        >
                                            <Edit3 size={13} />
                                            Edit Metadata
                                        </button>
                                        {draftVer && onConfigureFields && (
                                            <button
                                                type="button"
                                                className="sd-btn sd-btn-secondary sd-btn-sm"
                                                onClick={() => onConfigureFields(tpl, draftVer)}
                                            >
                                                <Settings2 size={13} />
                                                Configure Fields
                                            </button>
                                        )}
                                        {draftVer && (
                                            <button
                                                type="button"
                                                className="sd-btn sd-btn-primary sd-btn-sm"
                                                disabled={(draftVer.fields?.length ?? 0) === 0}
                                                title={
                                                    (draftVer.fields?.length ?? 0) === 0
                                                        ? "Configure at least one field before publishing"
                                                        : "Publish this draft version"
                                                }
                                                onClick={() => {
                                                    setActionError("");
                                                    setPublishingTarget({
                                                        template: tpl,
                                                        version: draftVer,
                                                    });
                                                }}
                                            >
                                                <Rocket size={13} />
                                                Publish
                                            </button>
                                        )}
                                        {!draftVer && tpl.publishedVersion && onCreateDraftVersion && (
                                            <button
                                                type="button"
                                                className="sd-btn sd-btn-secondary sd-btn-sm"
                                                disabled={creatingDraftId === tpl.id}
                                                onClick={() => handleCreateDraft(tpl)}
                                            >
                                                <FilePlus2 size={13} />
                                                {creatingDraftId === tpl.id
                                                    ? "Creating Draft..."
                                                    : "New Draft Version"}
                                            </button>
                                        )}
                                        <button
                                            type="button"
                                            className="sd-btn sd-btn-danger sd-btn-sm"
                                            onClick={() => {
                                                setActionError("");
                                                setArchivingTemplate(tpl);
                                            }}
                                        >
                                            <Archive size={13} />
                                            Archive
                                        </button>
                                    </div>
                                )}
                            </div>
                        );
                    })}
                </div>
            )}

            {editingTemplate && (
                <Modal
                    title="Edit Template Metadata"
                    onClose={() => (savingEdit ? null : setEditingTemplate(null))}
                >
                    <form onSubmit={handleSaveMetadata} className="space-y-3">
                        <Alert
                            type="error"
                            message={actionError}
                            onDismiss={() => setActionError("")}
                        />
                        <div>
                            <label className="block text-xs text-gray-600 mb-1">
                                Template Name *
                            </label>
                            <input
                                type="text"
                                className="input w-full"
                                value={editName}
                                disabled={savingEdit}
                                onChange={(e) => setEditName(e.target.value)}
                            />
                        </div>
                        <div>
                            <label className="block text-xs text-gray-600 mb-1">
                                Description
                            </label>
                            <textarea
                                className="input w-full"
                                rows={2}
                                value={editDescription}
                                disabled={savingEdit}
                                onChange={(e) => setEditDescription(e.target.value)}
                            />
                        </div>
                        <div className="flex items-center justify-end gap-2 pt-2">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={savingEdit}
                                onClick={() => setEditingTemplate(null)}
                            >
                                Cancel
                            </button>
                            <button
                                type="submit"
                                className="btn btn-primary"
                                disabled={savingEdit}
                            >
                                {savingEdit ? "Saving..." : "Save Changes"}
                            </button>
                        </div>
                    </form>
                </Modal>
            )}

            {archivingTemplate && (
                <Modal
                    title="Archive Template"
                    onClose={() => (archiving ? null : setArchivingTemplate(null))}
                >
                    <div className="space-y-4">
                        <Alert
                            type="error"
                            message={actionError}
                            onDismiss={() => setActionError("")}
                        />
                        <p className="text-sm text-gray-700">
                            Archive <strong>{archivingTemplate.name}</strong>? Archived
                            templates cannot be used to start new completion sessions,
                            while existing sessions remain intact.
                        </p>
                        <div className="flex items-center justify-end gap-2">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={archiving}
                                onClick={() => setArchivingTemplate(null)}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={archiving}
                                onClick={handleConfirmArchive}
                            >
                                {archiving ? "Archiving..." : "Confirm Archive"}
                            </button>
                        </div>
                    </div>
                </Modal>
            )}

            {publishingTarget && (
                <Modal
                    title="Publish Template Version"
                    onClose={() => (publishing ? null : setPublishingTarget(null))}
                >
                    <div className="space-y-4">
                        <p className="text-sm text-gray-700">
                            Publish <strong>{publishingTarget.template.name}</strong> v
                            {publishingTarget.version.versionNumber} with{" "}
                            <strong>{publishingTarget.version.fields?.length ?? 0}</strong>{" "}
                            configured fields?
                        </p>
                        <p className="text-xs text-gray-600">
                            Once published, this version becomes immutable and active for
                            completion sessions.
                        </p>
                        <div className="flex items-center justify-end gap-2">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={publishing}
                                onClick={() => setPublishingTarget(null)}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={publishing}
                                onClick={handleConfirmPublish}
                            >
                                {publishing ? "Publishing..." : "Confirm Publish"}
                            </button>
                        </div>
                    </div>
                </Modal>
            )}
        </section>
    );
}

export default TemplateManagementDashboard;
