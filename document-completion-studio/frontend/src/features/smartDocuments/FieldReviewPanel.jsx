import { useState } from "react";
import { CheckCircle2, AlertCircle, Clock, Save } from "lucide-react";

const STATUS_BADGE = {
    VALID: { label: "Valid", className: "text-green-700 bg-green-50 border-green-200", Icon: CheckCircle2 },
    MISSING: { label: "Missing", className: "text-amber-700 bg-amber-50 border-amber-200", Icon: Clock },
    INVALID: { label: "Invalid", className: "text-red-700 bg-red-50 border-red-200", Icon: AlertCircle },
};

const SOURCE_LABELS = {
    USER: "User",
    DEFAULT: "Default",
    AI_EXTRACTED: "AI Extracted",
    AI_INFERRED: "AI Inferred (Review)",
};

function formatInitialDraft(field) {
    if (field.value === null || field.value === undefined) return "";
    if (field.fieldType === "BOOLEAN") return field.value ? "true" : "false";
    return String(field.value);
}

function FieldEditorRow({
    field,
    options,
    isReadOnly,
    savingFieldKey,
    onSaveField,
}) {
    const [draft, setDraft] = useState(() => formatInitialDraft(field));
    const [editing, setEditing] = useState(false);

    const badge = STATUS_BADGE[field.status] || STATUS_BADGE.MISSING;
    const StatusIcon = badge.Icon;
    const isSaving = savingFieldKey === field.fieldKey;
    const sourceLabel = SOURCE_LABELS[field.source] || field.source;

    const handleSave = async (e) => {
        e.preventDefault();
        if (isReadOnly || isSaving) return;

        let payloadValue = draft;
        if (draft.trim() === "") {
            payloadValue = null;
        } else if (field.fieldType === "BOOLEAN") {
            payloadValue = draft === "true";
        }

        const ok = await onSaveField(field.fieldKey, payloadValue);
        if (ok) {
            setEditing(false);
        }
    };

    const startEditing = () => {
        setDraft(formatInitialDraft(field));
        setEditing(true);
    };

    return (
        <div className="border rounded-md p-3 space-y-2 bg-white">
            <div className="flex items-start justify-between gap-2">
                <div>
                    <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-medium text-sm">{field.label}</span>
                        <span className="text-xs text-gray-500">
                            ({field.required ? "Required" : "Optional"} &middot; {field.fieldType})
                        </span>
                        {field.value !== null && field.value !== undefined && (
                            <span className="text-xs px-1.5 py-0.5 rounded bg-gray-100 text-gray-700">
                                {sourceLabel}
                            </span>
                        )}
                    </div>
                    <div className="text-xs text-gray-500 mt-0.5">
                        {field.questionPrompt}
                    </div>
                </div>

                <span
                    className={`inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded border ${badge.className}`}
                >
                    <StatusIcon size={12} />
                    {badge.label}
                </span>
            </div>

            {field.validationError && (
                <p className="text-xs text-red-700">{field.validationError}</p>
            )}

            {editing && !isReadOnly ? (
                <form onSubmit={handleSave} className="flex items-center gap-2">
                    {field.fieldType === "SELECT" && options?.length > 0 ? (
                        <select
                            className="input flex-1"
                            value={draft}
                            disabled={isSaving}
                            onChange={(e) => setDraft(e.target.value)}
                        >
                            <option value="">-- Select --</option>
                            {options.map((opt) => (
                                <option key={opt} value={opt}>
                                    {opt}
                                </option>
                            ))}
                        </select>
                    ) : field.fieldType === "BOOLEAN" ? (
                        <select
                            className="input flex-1"
                            value={draft}
                            disabled={isSaving}
                            onChange={(e) => setDraft(e.target.value)}
                        >
                            <option value="">-- Select --</option>
                            <option value="true">Yes (true)</option>
                            <option value="false">No (false)</option>
                        </select>
                    ) : (
                        <input
                            type={
                                field.fieldType === "DATE"
                                    ? "date"
                                    : field.fieldType === "NUMBER"
                                    ? "number"
                                    : "text"
                            }
                            step={field.fieldType === "NUMBER" ? "any" : undefined}
                            className="input flex-1"
                            value={draft}
                            disabled={isSaving}
                            onChange={(e) => setDraft(e.target.value)}
                        />
                    )}
                    <button
                        type="submit"
                        className="btn btn-primary"
                        disabled={isSaving}
                    >
                        <Save size={14} />
                        {isSaving ? "Saving..." : "Save"}
                    </button>
                    <button
                        type="button"
                        className="btn btn-secondary"
                        disabled={isSaving}
                        onClick={() => setEditing(false)}
                    >
                        Cancel
                    </button>
                </form>
            ) : (
                <div className="flex items-center justify-between gap-2 text-sm">
                    <span className="text-gray-800">
                        {field.value === null || field.value === undefined
                            ? "—"
                            : field.fieldType === "BOOLEAN"
                            ? field.value
                                ? "Yes (true)"
                                : "No (false)"
                            : String(field.value)}
                    </span>
                    {!isReadOnly && (
                        <button
                            type="button"
                            className="btn btn-secondary text-xs"
                            onClick={startEditing}
                        >
                            Edit
                        </button>
                    )}
                </div>
            )}
        </div>
    );
}

export function FieldReviewPanel({
    fields,
    templateFields,
    isReadOnly,
    savingFieldKey,
    onSaveField,
}) {
    const optionsByKey = {};
    for (const tf of templateFields || []) {
        if (tf.validationRules?.options) {
            optionsByKey[tf.key] = tf.validationRules.options;
        }
    }

    return (
        <section className="panel space-y-3">
            <div>
                <h3 className="font-semibold text-base">Field Review</h3>
                <p className="muted-text text-xs">
                    Review extracted values or edit any field directly.
                </p>
            </div>

            <div className="space-y-2.5 max-h-[32rem] overflow-y-auto">
                {(fields || []).map((field) => (
                    <FieldEditorRow
                        key={`${field.fieldId}-${field.version ?? 1}-${String(field.value)}`}
                        field={field}
                        options={optionsByKey[field.fieldKey]}
                        isReadOnly={isReadOnly}
                        savingFieldKey={savingFieldKey}
                        onSaveField={onSaveField}
                    />
                ))}
            </div>
        </section>
    );
}

export default FieldReviewPanel;
