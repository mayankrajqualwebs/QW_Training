import { useEffect, useRef, useState } from "react";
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
    templateName = "Document",
    isReadOnly,
    sending,
    error,
    onDismissError,
    defaultNextQuestion,
    onSendMessage,
}) {
    const [input, setInput] = useState("");
    const [turns, setTurns] = useState([]);
    const messagesEndRef = useRef(null);
    const submittingRef = useRef(false);

    const openingMessage = defaultNextQuestion?.questionPrompt
        ? `Hello! I'll help you complete your ${templateName}. I'll ask you a few questions, one at a time, and you can answer naturally. If anything needs correcting, we'll review it together before generating your document.\n\n${defaultNextQuestion.questionPrompt}`
        : `Hello! I'll help you complete your ${templateName}. All required fields are already filled in — you can review them or ask me to update anything before generating your document.`;

    const displayTurns =
        turns.length > 0
            ? turns
            : [
                  {
                      id: "assistant-opening",
                      role: "assistant",
                      content: openingMessage,
                  },
              ];

    useEffect(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }, [displayTurns.length, sending]);

    const handleSubmit = async (e) => {
        e.preventDefault();
        const trimmed = input.trim();
        if (!trimmed || sending || isReadOnly || submittingRef.current) return;
        submittingRef.current = true;

        const context = buildBoundedContext(displayTurns);
        setInput("");

        const userTurn = {
            id: `u-${Date.now()}`,
            role: "user",
            content: trimmed,
        };
        setTurns((prev) =>
            prev.length === 0
                ? [
                      {
                          id: "assistant-opening",
                          role: "assistant",
                          content: openingMessage,
                      },
                      userTurn,
                  ]
                : [...prev, userTurn]
        );

        try {
            const response = await onSendMessage(trimmed, context);
            if (response) {
                const parts = [];
                if (response.assistantReply) {
                    parts.push(response.assistantReply);
                } else {
                    if (response.messageSummary) {
                        parts.push(response.messageSummary);
                    }
                    if (response.nextQuestion?.questionPrompt) {
                        parts.push(response.nextQuestion.questionPrompt);
                    } else if (!response.messageSummary) {
                        parts.push(
                            "Got it — all required information is ready for your review."
                        );
                    }
                }
                const assistantTurn = {
                    id: `a-${Date.now()}`,
                    role: "assistant",
                    content: parts.join("\n\n"),
                    appliedUpdates: response.appliedUpdates || [],
                    rejectedCandidates: response.rejectedCandidates || [],
                    ambiguousFields: response.ambiguousFields || [],
                    nextQuestion: response.nextQuestion || null,
                };
                setTurns((prev) => [...prev, assistantTurn]);
            }
        } finally {
            submittingRef.current = false;
        }
    };

    return (
        <section className="sd-panel" style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <div>
                <h3 className="sd-section-title">Conversational Assistant</h3>
                <p className="sd-subtitle">
                    Answer naturally or ask to update any field.
                </p>
            </div>

            <Alert type="error" message={error} onDismiss={onDismissError} />

            <div className="border rounded-lg p-4 min-h-[340px] max-h-[520px] overflow-y-auto space-y-3 bg-gray-50/40">
                {displayTurns.map((turn) => (
                        <div
                            key={turn.id}
                            className={`rounded-lg p-3.5 text-sm max-w-[85%] ${
                                turn.role === "user"
                                    ? "bg-blue-600 text-white ml-auto"
                                    : "bg-white border border-gray-200 mr-auto"
                            }`}
                        >
                            <div
                                className={`text-[11px] font-semibold uppercase mb-1 ${
                                    turn.role === "user"
                                        ? "text-blue-100"
                                        : "text-gray-500"
                                }`}
                            >
                                {turn.role === "user" ? "You" : "Assistant"}
                            </div>
                            <p
                                className={`whitespace-pre-line ${
                                    turn.role === "user"
                                        ? "text-white"
                                        : "text-gray-800"
                                }`}
                            >
                                {turn.content}
                            </p>
                        </div>
                    ))
                }
                {sending && (
                    <div className="rounded-lg p-3 text-sm bg-white border border-gray-200 mr-auto max-w-[85%] text-gray-500 italic">
                        Assistant is typing...
                    </div>
                )}
                <div ref={messagesEndRef} />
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
