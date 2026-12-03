import { useState } from "react";
import { aiService } from "../services/aiService";

export function AIAssistantPanel({ projectId, documentId = null, documentName = null, onClose = null }) {
    const [question, setQuestion] = useState("");
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState(null);
    const [result, setResult] = useState(null);

    const handleAsk = async (queryText) => {
        const q = (queryText ?? question).trim();
        if (!q || loading) return;

        setLoading(true);
        setError(null);
        try {
            const res = await aiService.ask(projectId, {
                question: q,
                documentId,
            });
            setResult(res);
        } catch (err) {
            setError(err?.response?.data?.detail || err?.message || "Failed to get AI response.");
        } finally {
            setLoading(false);
        }
    };

    return (
        <div className="flex h-full flex-col">
            <div className="mb-3 flex items-center justify-between border-b pb-2">
                <div>
                    <h3 className="text-base font-semibold text-gray-900">AI Document Assistant</h3>
                    {documentName && (
                        <p className="text-xs text-gray-500">Scoped to: {documentName}</p>
                    )}
                </div>
                {onClose && (
                    <button
                        type="button"
                        onClick={onClose}
                        className="rounded px-2 py-1 text-sm text-gray-500 hover:bg-gray-100"
                    >
                        Close
                    </button>
                )}
            </div>

            {documentId && (
                <div className="mb-3 flex flex-wrap gap-2">
                    <button
                        type="button"
                        disabled={loading}
                        onClick={() => {
                            const q = "Summarize this document";
                            setQuestion(q);
                            handleAsk(q);
                        }}
                        className="rounded bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
                    >
                        Summarize this document
                    </button>
                </div>
            )}

            <form
                onSubmit={(e) => {
                    e.preventDefault();
                    handleAsk();
                }}
                className="mb-4 flex gap-2"
            >
                <input
                    type="text"
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    placeholder="Ask a question or request a full summary..."
                    className="flex-1 rounded border border-gray-300 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
                />
                <button
                    type="submit"
                    disabled={loading || !question.trim()}
                    className="rounded bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                    {loading ? "Thinking..." : "Ask"}
                </button>
            </form>

            {error && (
                <div className="mb-4 rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
                    {error}
                </div>
            )}

            {result && (
                <div className="flex-1 overflow-y-auto rounded border border-gray-200 bg-gray-50 p-4">
                    <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
                        <span className="rounded bg-gray-200 px-2 py-0.5 font-medium text-gray-700">
                            {result.intent === "document_summary" ? "Full Summary" : "RAG Answer"}
                        </span>
                        {result.cached && (
                            <span className="rounded bg-green-100 px-2 py-0.5 font-medium text-green-800">
                                Cached Summary
                            </span>
                        )}
                        {result.model && (
                            <span className="text-gray-500">Model: {result.model}</span>
                        )}
                    </div>

                    <div className="whitespace-pre-wrap text-sm text-gray-800">
                        {result.summary || result.answer}
                    </div>

                    {result.sources && result.sources.length > 0 && (
                        <div className="mt-4 border-t pt-2">
                            <p className="mb-1 text-xs font-semibold text-gray-600">Sources:</p>
                            <ul className="space-y-1 text-xs text-gray-600">
                                {result.sources.map((src) => (
                                    <li key={src.source_id}>
                                        <span className="font-semibold">[{src.source_id}]</span>{" "}
                                        {src.document_name} (Chunk {src.chunk_index}, Pages:{" "}
                                        {(src.page_numbers || []).join(", ") || "N/A"})
                                    </li>
                                ))}
                            </ul>
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

export function AIAssistantModal({ isOpen, onClose, projectId, documentId = null, documentName = null }) {
    if (!isOpen) return null;

    return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
            <div className="w-full max-w-2xl rounded-lg bg-white p-6 shadow-xl">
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
