import { get, patch, post } from "./request";

export const smartDocumentService = {
    listTemplates(projectId, status = null) {
        const config =
            status && status !== "ALL" ? { params: { status } } : {};
        return get(`/projects/${projectId}/templates`, config);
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
