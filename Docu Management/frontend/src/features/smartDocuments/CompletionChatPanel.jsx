import { useState } from "react";
import { Send, AlertCircle, CheckCircle2, HelpCircle } from "lucide-react";
import { Alert } from "../../components/Alert";

const MAX_CONTEXT_TURNS = 10;
const MAX_TOTAL_CONTEXT_CHARS = 4000;

function buildBoundedContext(turns) {
    const recent = turns.slice(-MAX_CONTEXT_TURNS);
    const bounded = [];
    let totalChars = 0;

    for (let i = recent.length - 1; i >= 0; i -= 1) {
        const turn = recent[i];
        const content = (turn.content || "").slice(0, 2000).trim();
        if (!content) continue;
        if (totalChars + content.length > MAX_TOTAL_CONTEXT_CHARS) {
            break;
        }
        bounded.unshift({ role: turn.role, content });
        totalChars += content.length;
    }
    return bounded;
}

export function CompletionChatPanel({
    isReadOnly,
    sending,
    error,
    onDismissError,
    defaultNextQuestion,
    onSendMessage,
}) {
    const [input, setInput] = useState("");
    const [turns, setTurns] = useState([]);

    const handleSubmit = async (e) => {
        e.preventDefault();
        const trimmed = input.trim();
        if (!trimmed || sending || isReadOnly) return;

        const context = buildBoundedContext(turns);
        setInput("");

        const userTurn = {
            id: `u-${Date.now()}`,
            role: "user",
            content: trimmed,
        };
        setTurns((prev) => [...prev, userTurn]);

        const response = await onSendMessage(trimmed, context);
        if (response) {
            const assistantText =
                response.messageSummary ||
                response.nextQuestion?.questionPrompt ||
                "Updated your completion session.";
            const assistantTurn = {
                id: `a-${Date.now()}`,
                role: "assistant",
                content: assistantText,
                appliedUpdates: response.appliedUpdates || [],
                rejectedCandidates: response.rejectedCandidates || [],
                ambiguousFields: response.ambiguousFields || [],
                nextQuestion: response.nextQuestion || null,
            };
            setTurns((prev) => [...prev, assistantTurn]);
        }
    };

    const latestNextQuestion =
        [...turns].reverse().find((t) => t.role === "assistant")?.nextQuestion ??
        defaultNextQuestion;

    return (
        <section className="panel flex flex-col gap-3">
            <div>
                <h3 className="font-semibold text-base">Conversational Assistant</h3>
                <p className="muted-text text-xs">
                    Answer in natural language or correct previously provided values.
                </p>
            </div>

            {latestNextQuestion && !isReadOnly && (
                <div className="border border-blue-200 bg-blue-50/40 rounded p-3 text-sm">
                    <div className="font-medium text-blue-900">
                        Next Question ({latestNextQuestion.label})
                    </div>
                    <div className="text-blue-800 mt-1">
                        {latestNextQuestion.questionPrompt}
                    </div>
                </div>
            )}

            <Alert type="error" message={error} onDismiss={onDismissError} />

            <div className="border rounded-md p-3 max-h-96 overflow-y-auto space-y-3 bg-gray-50/40">
                {turns.length === 0 ? (
                    <p className="text-sm text-gray-500">
                        No messages yet. Provide your information below to fill out the document.
                    </p>
                ) : (
                    turns.map((turn) => (
                        <div
                            key={turn.id}
                            className={`rounded-md p-3 text-sm ${
                                turn.role === "user"
                                    ? "bg-white border border-gray-200 ml-6"
                                    : "bg-slate-50 border border-slate-200 mr-6"
                            }`}
                        >
                            <div className="text-xs font-semibold uppercase text-gray-500 mb-1">
                                {turn.role === "user" ? "You" : "Assistant"}
                            </div>
                            <p className="text-gray-800">{turn.content}</p>

                            {turn.appliedUpdates?.length > 0 && (
                                <div className="mt-2 space-y-1">
                                    {turn.appliedUpdates.map((upd) => (
                                        <div
                                            key={`${turn.id}-${upd.fieldKey}`}
                                            className="flex items-center gap-1.5 text-xs text-green-700"
                                        >
                                            <CheckCircle2 size={13} />
                                            <span>
                                                <strong>{upd.fieldKey}</strong> ({upd.changeType}):{" "}
                                                {String(upd.value)}
                                            </span>
                                        </div>
                                    ))}
                                </div>
                            )}

                            {turn.rejectedCandidates?.length > 0 && (
                                <div className="mt-2 space-y-1">
                                    {turn.rejectedCandidates.map((rej) => (
                                        <div
                                            key={`${turn.id}-rej-${rej.fieldKey}`}
                                            className="flex items-center gap-1.5 text-xs text-red-700"
                                        >
                                            <AlertCircle size={13} />
                                            <span>
                                                <strong>{rej.fieldKey}</strong> rejected:{" "}
                                                {rej.reason}
                                            </span>
                                        </div>
                                    ))}
                                </div>
                            )}

                            {turn.ambiguousFields?.length > 0 && (
                                <div className="mt-2 space-y-1">
                                    {turn.ambiguousFields.map((amb) => (
                                        <div
                                            key={`${turn.id}-amb-${amb.fieldKey}`}
                                            className="flex items-center gap-1.5 text-xs text-amber-700"
                                        >
                                            <HelpCircle size={13} />
                                            <span>
                                                <strong>{amb.fieldKey}</strong> needs clarification:{" "}
                                                {amb.reason}
                                            </span>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>
                    ))
                )}
            </div>

            <form onSubmit={handleSubmit} className="flex gap-2">
                <input
                    type="text"
                    className="input flex-1"
                    placeholder={
                        isReadOnly
                            ? "Session is read-only"
                            : "Type your answer or correction..."
                    }
                    value={input}
                    disabled={isReadOnly || sending}
                    onChange={(e) => setInput(e.target.value)}
                />
                <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={isReadOnly || sending || !input.trim()}
                >
                    <Send size={15} />
                    {sending ? "Sending..." : "Send"}
                </button>
            </form>
        </section>
    );
}

export default CompletionChatPanel;
