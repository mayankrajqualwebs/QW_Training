import { get, patch, post, remove } from "./request";

export function sanitizeConversationHistory(messages = []) {
    if (!Array.isArray(messages)) return [];
    const normalized = [];
    for (const msg of messages) {
        if (!msg || typeof msg !== "object") continue;
        const role = msg.role;
        if (role !== "user" && role !== "assistant") continue;
        const rawText = typeof msg.content === "string" ? msg.content : msg.text;
        if (typeof rawText !== "string") continue;
        const content = rawText.trim().slice(0, 2000);
        if (!content) continue;
        normalized.push({ role, content });
    }
    return normalized.slice(-20);
}

export const aiService = {
    ask(
        projectId,
        {
            question,
            documentId = null,
            topK = 5,
            searchMode = "hybrid",
            rerank = true,
            history = [],
            pendingPlanId = null,
        }
    ) {
        const payload = {
            question,
            document_id: documentId,
            top_k: topK,
            search_mode: searchMode,
            rerank,
            stream: false,
            history: sanitizeConversationHistory(history),
        };
        if (pendingPlanId) {
            payload.pending_plan_id = pendingPlanId;
        }
        return post(`/projects/${projectId}/ai/ask`, payload);
    },

    confirmEdit(projectId, planId) {
        return post(`/projects/${projectId}/ai/edit/confirm`, {
            plan_id: planId,
        });
    },

    cancelEdit(projectId, planId) {
        return post(`/projects/${projectId}/ai/edit/cancel`, {
            plan_id: planId,
        });
    },

    listConversations(projectId, { limit = 30, offset = 0 } = {}) {
        return get(`/projects/${projectId}/ai/conversations`, {
            params: { limit, offset },
        });
    },

    createConversation(projectId, { title = null, activeDocumentId = null } = {}) {
        return post(`/projects/${projectId}/ai/conversations`, {
            title,
            active_document_id: activeDocumentId,
        });
    },

    getConversation(projectId, conversationId, { limit = 50, offset = 0 } = {}) {
        return get(`/projects/${projectId}/ai/conversations/${conversationId}`, {
            params: { limit, offset },
        });
    },

    updateConversation(projectId, conversationId, { title, activeDocumentId } = {}) {
        const payload = {};
        if (title !== undefined) payload.title = title;
        if (activeDocumentId !== undefined) payload.active_document_id = activeDocumentId;
        return patch(`/projects/${projectId}/ai/conversations/${conversationId}`, payload);
    },

    deleteConversation(projectId, conversationId) {
        return remove(`/projects/${projectId}/ai/conversations/${conversationId}`);
    },

    sendConversationMessage(
        projectId,
        conversationId,
        {
            question,
            documentId = null,
            topK = 5,
            searchMode = "hybrid",
            rerank = true,
            pendingPlanId = null,
        }
    ) {
        const payload = {
            question,
            document_id: documentId,
            top_k: topK,
            search_mode: searchMode,
            rerank,
        };
        if (pendingPlanId) {
            payload.pending_plan_id = pendingPlanId;
        }
        return post(`/projects/${projectId}/ai/conversations/${conversationId}/messages`, payload);
    },
};
