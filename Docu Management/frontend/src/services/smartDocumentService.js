import { get, patch, post } from "./request";

export const smartDocumentService = {
    listTemplates(projectId) {
        return get(`/projects/${projectId}/templates`);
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
