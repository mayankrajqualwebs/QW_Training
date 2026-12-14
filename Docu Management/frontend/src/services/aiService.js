import { post } from "./request";

export const aiService = {
    ask(projectId, { question, documentId = null, topK = 5, searchMode = "hybrid", rerank = true }) {
        return post(`/projects/${projectId}/ai/ask`, {
            question,
            document_id: documentId,
            top_k: topK,
            search_mode: searchMode,
            rerank,
            stream: false,
        });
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
};
