import { get, patch, post, put, remove } from "./request";

export const smartDocumentService = {
    listStudioTemplates() {
        return get("/templates");
    },

    listStudioSessions() {
        return get("/completion-sessions");
    },

    duplicateStudioTemplate(templateId) {
        return post(`/templates/${templateId}/duplicate`, {});
    },

    archiveStudioTemplate(templateId) {
        return post(`/templates/${templateId}/archive`, {});
    },

    getStudioTemplate(templateId) {
        return get(`/templates/${templateId}`);
    },

    listStudioTemplateVersions(templateId) {
        return get(`/templates/${templateId}/versions`);
    },

    createStudioField(templateId, versionId, payload) {
        return post(`/templates/${templateId}/versions/${versionId}/fields`, payload);
    },

    updateStudioField(templateId, versionId, fieldId, payload) {
        return patch(`/templates/${templateId}/versions/${versionId}/fields/${fieldId}`, payload);
    },

    deleteStudioField(templateId, versionId, fieldId) {
        return remove(`/templates/${templateId}/versions/${versionId}/fields/${fieldId}`);
    },

    publishStudioVersion(templateId, versionId) {
        return post(`/templates/${templateId}/versions/${versionId}/publish`, {});
    },

    getStudioVersionSourceUrl(templateId, versionId) {
        return get(`/templates/${templateId}/versions/${versionId}/source-url`);
    },

    uploadStudioTemplateSource(format, name, description, file) {
        const formData = new FormData();
        formData.append("format", format);
        formData.append("name", name);
        formData.append("description", description || "");
        formData.append("file", file);
        return post("/templates/upload-source", formData);
    },

    getStudioSession(sessionId) {
        return get(`/completion-sessions/${sessionId}`);
    },

    listStudioSessionChanges(sessionId) {
        return get(`/completion-sessions/${sessionId}/changes`);
    },

    acceptStudioChange(sessionId, changeId) {
        return post(`/completion-sessions/${sessionId}/changes/${changeId}/accept`, {});
    },

    rejectStudioChange(sessionId, changeId) {
        return post(`/completion-sessions/${sessionId}/changes/${changeId}/reject`, {});
    },

    bulkAcceptStudioChanges(sessionId) {
        return post(`/completion-sessions/${sessionId}/changes/bulk-accept`, {});
    },

    listTemplates(projectId, status = null) {
        const config =
            status && status !== "ALL" ? { params: { status } } : {};
        return get(`/projects/${projectId}/templates`, config);
    },

    getTemplate(projectId, templateId) {
        return get(`/projects/${projectId}/templates/${templateId}`);
    },

    getVersionDetectedFields(projectId, templateId, versionId) {
        return get(
            `/projects/${projectId}/templates/${templateId}/versions/${versionId}/detected-fields`
        );
    },

    getVersionSourceUrl(projectId, templateId, versionId) {
        return get(
            `/projects/${projectId}/templates/${templateId}/versions/${versionId}/source-url`
        );
    },

    uploadTemplateSource(projectId, format, file) {
        const formData = new FormData();
        formData.append("format", format);
        formData.append("file", file);
        return post(`/projects/${projectId}/templates/upload-source`, formData);
    },

    createTemplate(projectId, payload) {
        return post(`/projects/${projectId}/templates`, payload);
    },

    updateTemplate(projectId, templateId, payload) {
        return patch(`/projects/${projectId}/templates/${templateId}`, payload);
    },

    archiveTemplate(projectId, templateId) {
        return post(`/projects/${projectId}/templates/${templateId}/archive`, {});
    },

    createTemplateVersion(projectId, templateId, payload = {}) {
        return post(
            `/projects/${projectId}/templates/${templateId}/versions`,
            payload
        );
    },

    publishTemplateVersion(projectId, templateId, versionId) {
        return post(
            `/projects/${projectId}/templates/${templateId}/versions/${versionId}/publish`,
            {}
        );
    },

    addTemplateField(projectId, templateId, versionId, payload) {
        return post(
            `/projects/${projectId}/templates/${templateId}/versions/${versionId}/fields`,
            payload
        );
    },

    updateTemplateField(projectId, templateId, versionId, fieldId, payload) {
        return patch(
            `/projects/${projectId}/templates/${templateId}/versions/${versionId}/fields/${fieldId}`,
            payload
        );
    },

    deleteTemplateField(projectId, templateId, versionId, fieldId) {
        return remove(
            `/projects/${projectId}/templates/${templateId}/versions/${versionId}/fields/${fieldId}`
        );
    },

    reorderTemplateFields(projectId, templateId, versionId, fieldIds) {
        return put(
            `/projects/${projectId}/templates/${templateId}/versions/${versionId}/fields/reorder`,
            { fieldIds }
        );
    },

    startCompletionSession(projectId, templateId) {
        return post(`/projects/${projectId}/completion-sessions`, {
            templateId,
        });
    },

    getCompletionSession(projectId, sessionId) {
        return get(`/projects/${projectId}/completion-sessions/${sessionId}`);
    },

    getValidation(projectId, sessionId) {
        return get(
            `/projects/${projectId}/completion-sessions/${sessionId}/validation`
        );
    },

    submitAnswers(projectId, sessionId, answers) {
        return patch(
            `/projects/${projectId}/completion-sessions/${sessionId}/answers`,
            { answers }
        );
    },

    sendMessage(projectId, sessionId, message, conversationContext = []) {
        return post(
            `/projects/${projectId}/completion-sessions/${sessionId}/messages`,
            { message, conversationContext }
        );
    },

    renderDocument(projectId, sessionId) {
        return post(
            `/projects/${projectId}/completion-sessions/${sessionId}/render`,
            {}
        );
    },

    getGeneratedDocument(projectId, sessionId) {
        return get(
            `/projects/${projectId}/completion-sessions/${sessionId}/document`
        );
    },

    finalizeDocument(projectId, sessionId) {
        return post(
            `/projects/${projectId}/completion-sessions/${sessionId}/finalize`,
            {}
        );
    },
};

export default smartDocumentService;
