import { useEffect, useMemo, useState } from "react";
import {
    AlertTriangle,
    ArrowDown,
    ArrowLeft,
    ArrowUp,
    CheckCircle2,
    Edit3,
    Plus,
    Rocket,
    Trash2,
} from "lucide-react";
import { Alert } from "../../components/Alert";
import { EmptyMessage } from "../../components/EmptyMessage";
import { Modal } from "../../components/Modal";
import { smartDocumentService, errorMessage } from "../../services";
import { PdfCoordinatePanel } from "./PdfCoordinatePanel";

const FIELD_TYPES = [
    "TEXT",
    "NUMBER",
    "DATE",
    "BOOLEAN",
    "SELECT",
    "EMAIL",
    "PHONE",
];

function sanitizeFieldKey(raw) {
    let cleaned = String(raw || "")
        .replace(/^\{\{\s*|\s*\}\}$/g, "")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9_]+/g, "_")
        .replace(/^_+|_+$/g, "");
    if (!cleaned) return "";
    if (!/^[a-z]/.test(cleaned)) {
        cleaned = `field_${cleaned}`;
    }
    return cleaned.slice(0, 64);
}

function toHumanLabel(raw) {
    const cleaned = String(raw || "")
        .replace(/^\{\{\s*|\s*\}\}$/g, "")
        .replace(/[_.-]+/g, " ")
        .trim();
    if (!cleaned) return "";
    return cleaned.replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function formatDocxPlaceholder(raw) {
    const trimmed = String(raw || "").trim();
    if (!trimmed) return "";
    const inner = trimmed.replace(/^\{\{\s*|\s*\}\}$/g, "").trim();
    return inner ? `{{${inner}}}` : "";
}

function getMappingValue(field, format) {
    if (!field?.documentMapping) return "";
    const dm = field.documentMapping;
    if (format === "DOCX") {
        if (dm.mappingType === "docx_table_cell") {
            return `Table ${(dm.tableIndex ?? 0) + 1}, Row ${(dm.rowIndex ?? 0) + 1}, Cell ${(dm.cellIndex ?? 0) + 1} (${dm.labelText || ""})`;
        }
        if (dm.mappingType === "docx_blank_line") {
            return `Paragraph ${(dm.paragraphIndex ?? 0) + 1} (${dm.anchorText || ""})`;
        }
        return dm.placeholder || "";
    }
    if (dm.mappingType === "pdf_bbox") {
        return `Page ${dm.page ?? 1} (${dm.x0}, ${dm.y0} → ${dm.x1}, ${dm.y1})`;
    }
    return dm.pdfFieldName || "";
}

function getMappingIdentity(mapping, format) {
    if (!mapping) return "";
    if (format === "DOCX") {
        if (mapping.mappingType === "docx_table_cell") {
            return `cell:${mapping.container || "body"}:${mapping.sectionIndex ?? 0}:${mapping.tableIndex ?? 0}:${JSON.stringify(mapping.nestedPath || [])}:${mapping.rowIndex ?? 0}:${mapping.cellIndex ?? 0}`;
        }
        if (mapping.mappingType === "docx_blank_line") {
            return `blank:${mapping.container || "body"}:${mapping.sectionIndex ?? 0}:${mapping.paragraphIndex ?? 0}`;
        }
        return `ph:${formatDocxPlaceholder(mapping.placeholder || "")}`;
    }
    if (mapping.mappingType === "pdf_bbox") {
        return `bbox:${mapping.page ?? 1}:${mapping.x0}:${mapping.y0}:${mapping.x1}:${mapping.y1}`;
    }
    return `pdf:${String(mapping.pdfFieldName || "").trim()}`;
}

function buildCleanStructuralMapping(loc) {
    if (!loc) return null;
    if (loc.mappingType === "docx_table_cell") {
        return {
            mappingType: "docx_table_cell",
            container: loc.container || "body",
            sectionIndex: loc.sectionIndex ?? 0,
            tableIndex: loc.tableIndex ?? 0,
            nestedPath: Array.isArray(loc.nestedPath) ? loc.nestedPath : [],
            rowIndex: loc.rowIndex ?? 0,
            cellIndex: loc.cellIndex ?? 0,
            labelCellIndex:
                loc.labelCellIndex !== undefined ? loc.labelCellIndex : null,
            labelText: loc.labelText || "",
        };
    }
    if (loc.mappingType === "docx_blank_line") {
        return {
            mappingType: "docx_blank_line",
            container: loc.container || "body",
            sectionIndex: loc.sectionIndex ?? 0,
            paragraphIndex: loc.paragraphIndex ?? 0,
            anchorText: loc.anchorText || "",
        };
    }
    if (loc.mappingType === "pdf_bbox") {
        const clean = {
            mappingType: "pdf_bbox",
            page: Number(loc.page ?? 1),
            x0: Number(loc.x0 ?? 0),
            y0: Number(loc.y0 ?? 0),
            x1: Number(loc.x1 ?? 0),
            y1: Number(loc.y1 ?? 0),
            labelText: loc.labelText || "",
        };
        if (loc.fontSize !== undefined && loc.fontSize !== null && loc.fontSize !== "") {
            clean.fontSize = Number(loc.fontSize);
        }
        if (loc.alignment) {
            clean.alignment = loc.alignment;
        }
        return clean;
    }
    return null;
}

const EMPTY_FORM = {
    key: "",
    label: "",
    fieldType: "TEXT",
    required: true,
    questionPrompt: "",
    defaultValue: "",
    mappingValue: "",
    minLength: "",
    maxLength: "",
    pattern: "",
    minValue: "",
    maxValue: "",
    optionsText: "",
};

export function TemplateFieldBuilder({
    projectId,
    template,
    version,
    detectedFields: initialDetectedFields = [],
    onBack,
    onTemplateUpdated,
    onPublished,
}) {
    const [currentVersion, setCurrentVersion] = useState(version);
    const [loadingVersion, setLoadingVersion] = useState(false);

    const [detectedFields, setDetectedFields] = useState(
        initialDetectedFields
    );
    const [detectedDetails, setDetectedDetails] = useState([]);
    const [dismissedIds, setDismissedIds] = useState([]);
    const [selectedStructuralMapping, setSelectedStructuralMapping] =
        useState(null);
    const [selectedSuggestionId, setSelectedSuggestionId] = useState(null);
    const [sourcePdfUrl, setSourcePdfUrl] = useState("");
    const [loadingDetected, setLoadingDetected] = useState(false);
    const [detectedLoaded, setDetectedLoaded] = useState(
        () => (template?.format || "DOCX") !== "DOCX" && initialDetectedFields.length > 0
    );

    const [form, setForm] = useState(EMPTY_FORM);
    const [editingFieldId, setEditingFieldId] = useState(null);
    const [savingField, setSavingField] = useState(false);
    const [reordering, setReordering] = useState(false);

    const [deletingField, setDeletingField] = useState(null);
    const [deleting, setDeleting] = useState(false);

    const [showPublishConfirm, setShowPublishConfirm] = useState(false);
    const [publishing, setPublishing] = useState(false);

    const [error, setError] = useState("");
    const [success, setSuccess] = useState("");

    const format = template?.format || "DOCX";
    const isReadOnly =
        template?.status === "ARCHIVED" ||
        currentVersion?.status !== "DRAFT";

    useEffect(() => {
        if (!projectId || !template?.id || !currentVersion?.id) {
            return;
        }

        let cancelled = false;
        setLoadingDetected(true);
        smartDocumentService
            .getVersionDetectedFields(
                projectId,
                template.id,
                currentVersion.id
            )
            .then((res) => {
                if (cancelled) return;
                setDetectedFields(
                    Array.isArray(res?.detectedFields) ? res.detectedFields : []
                );
                setDetectedDetails(
                    Array.isArray(res?.detectedFieldDetails)
                        ? res.detectedFieldDetails
                        : []
                );
                setDetectedLoaded(true);
            })
            .catch((err) => {
                if (cancelled) return;
                setError(
                    errorMessage(
                        err,
                        "Failed to inspect source document placeholders"
                    )
                );
            })
            .finally(() => {
                if (!cancelled) {
                    setLoadingDetected(false);
                }
            });

        return () => {
            cancelled = true;
        };
    }, [projectId, template?.id, currentVersion?.id, format, initialDetectedFields.length]);

    useEffect(() => {
        if (format !== "FILLABLE_PDF" || !projectId || !template?.id || !currentVersion?.id) {
            return;
        }
        let cancelled = false;
        smartDocumentService
            .getVersionSourceUrl(projectId, template.id, currentVersion.id)
            .then((res) => {
                if (cancelled) return;
                setSourcePdfUrl(res?.downloadUrl || "");
            })
            .catch(() => {
                if (!cancelled) setSourcePdfUrl("");
            });
        return () => {
            cancelled = true;
        };
    }, [format, projectId, template?.id, currentVersion?.id]);

    const sortedFields = useMemo(() => {
        const list = Array.isArray(currentVersion?.fields)
            ? [...currentVersion.fields]
            : [];
        return list.sort((a, b) => (a.orderIndex ?? 0) - (b.orderIndex ?? 0));
    }, [currentVersion]);

    const mappedIdentitySet = useMemo(() => {
        const set = new Set();
        sortedFields.forEach((f) => {
            const id = getMappingIdentity(f.documentMapping, format);
            if (id) set.add(id);
        });
        return set;
    }, [sortedFields, format]);

    const detectedIdentitySet = useMemo(() => {
        const set = new Set();
        detectedFields.forEach((raw) => {
            const normalized =
                format === "DOCX"
                    ? `ph:${formatDocxPlaceholder(raw)}`
                    : `pdf:${String(raw || "").trim()}`;
            if (normalized) set.add(normalized);
        });
        detectedDetails.forEach((s) => {
            const id = getMappingIdentity(s.location, format);
            if (id) set.add(id);
        });
        return set;
    }, [detectedFields, detectedDetails, format]);

    const invalidMappingCount = useMemo(() => {
        if (!detectedLoaded) return 0;
        return sortedFields.filter((f) => {
            const id = getMappingIdentity(f.documentMapping, format);
            return !id || !detectedIdentitySet.has(id);
        }).length;
    }, [detectedLoaded, sortedFields, format, detectedIdentitySet]);

    const visibleSuggestions = useMemo(() => {
        const dismissed = new Set(dismissedIds);
        return detectedDetails.filter((s) => !dismissed.has(s.detectionId));
    }, [detectedDetails, dismissedIds]);

    const handleUseSuggestion = (suggestion) => {
        if (isReadOnly || !suggestion) return;
        const cleanStructural = buildCleanStructuralMapping(suggestion.location);
        setEditingFieldId(null);
        setError("");
        setSelectedSuggestionId(suggestion.detectionId || null);
        setSelectedStructuralMapping(cleanStructural);
        setForm({
            ...EMPTY_FORM,
            key: suggestion.suggestedKey || "",
            label: suggestion.label || "",
            fieldType: suggestion.suggestedFieldType || "TEXT",
            questionPrompt: suggestion.label
                ? `Please provide ${suggestion.label}.`
                : "",
            mappingValue: cleanStructural
                ? getMappingValue({ documentMapping: cleanStructural }, format)
                : suggestion.location?.placeholder ||
                  suggestion.location?.pdfFieldName ||
                  "",
            optionsText: Array.isArray(suggestion.location?.options)
                ? suggestion.location.options.join(", ")
                : "",
        });
    };

    const refreshVersionFromServer = async () => {
        setLoadingVersion(true);
        try {
            const freshTemplate = await smartDocumentService.getTemplate(
                projectId,
                template.id
            );
            const matchedVer = (freshTemplate.versions || []).find(
                (v) => v.id === currentVersion.id
            );
            if (matchedVer) {
                setCurrentVersion(matchedVer);
            }
            if (onTemplateUpdated) {
                onTemplateUpdated(freshTemplate);
            }
        } catch (err) {
            setError(errorMessage(err, "Failed to refresh template version"));
        } finally {
            setLoadingVersion(false);
        }
    };

    const handleUseDetectedField = (rawDetected) => {
        if (isReadOnly) return;
        const label = toHumanLabel(rawDetected);
        const key = sanitizeFieldKey(rawDetected);
        const mappingValue =
            format === "DOCX"
                ? formatDocxPlaceholder(rawDetected)
                : String(rawDetected || "").trim();

        setEditingFieldId(null);
        setSelectedStructuralMapping(null);
        setError("");
        setForm({
            ...EMPTY_FORM,
            key,
            label,
            questionPrompt: label ? `Please provide ${label}.` : "",
            mappingValue,
        });
    };

    const handleStartEdit = (field) => {
        const rules = field.validationRules || {};
        setEditingFieldId(field.id);
        setSelectedStructuralMapping(
            buildCleanStructuralMapping(field.documentMapping)
        );
        setError("");
        setSuccess("");
        setForm({
            key: field.key || "",
            label: field.label || "",
            fieldType: field.fieldType || "TEXT",
            required: Boolean(field.required),
            questionPrompt: field.questionPrompt || "",
            defaultValue: field.defaultValue || "",
            mappingValue: getMappingValue(field, format),
            minLength:
                rules.minLength !== undefined && rules.minLength !== null
                    ? String(rules.minLength)
                    : "",
            maxLength:
                rules.maxLength !== undefined && rules.maxLength !== null
                    ? String(rules.maxLength)
                    : "",
            pattern: rules.pattern || "",
            minValue:
                rules.minValue !== undefined && rules.minValue !== null
                    ? String(rules.minValue)
                    : "",
            maxValue:
                rules.maxValue !== undefined && rules.maxValue !== null
                    ? String(rules.maxValue)
                    : "",
            optionsText: Array.isArray(rules.options)
                ? rules.options.join(", ")
                : "",
        });
    };

    const handleCancelEdit = () => {
        setEditingFieldId(null);
        setForm(EMPTY_FORM);
        setError("");
    };

    const buildValidationRules = () => {
        const rules = {};

        if (
            form.fieldType === "TEXT" ||
            form.fieldType === "EMAIL" ||
            form.fieldType === "PHONE"
        ) {
            if (form.minLength.trim() !== "") {
                rules.minLength = Number(form.minLength);
            }
            if (form.maxLength.trim() !== "") {
                rules.maxLength = Number(form.maxLength);
            }
            if (form.pattern.trim() !== "") {
                rules.pattern = form.pattern.trim();
            }
        }

        if (form.fieldType === "NUMBER") {
            if (form.minValue.trim() !== "") {
                rules.minValue = Number(form.minValue);
            }
            if (form.maxValue.trim() !== "") {
                rules.maxValue = Number(form.maxValue);
            }
        }

        if (form.fieldType === "SELECT") {
            const options = form.optionsText
                .split(/[\n,]/)
                .map((item) => item.trim())
                .filter(Boolean);
            if (options.length === 0) {
                throw new Error(
                    "SELECT fields require at least one option (comma or newline separated)."
                );
            }
            rules.options = options;
        }

        return Object.keys(rules).length > 0 ? rules : null;
    };

    const handleSaveField = async (e) => {
        e.preventDefault();
        if (savingField || isReadOnly) return;

        const key = form.key.trim();
        const label = form.label.trim();
        const questionPrompt = form.questionPrompt.trim();
        const rawMapping = form.mappingValue.trim();

        if (!/^[a-z][a-z0-9_]*$/.test(key)) {
            setError(
                "Field key must start with a lowercase letter and contain only lowercase letters, digits, and underscores."
            );
            return;
        }
        if (!label) {
            setError("Field label is required.");
            return;
        }
        if (!questionPrompt) {
            setError("Question prompt is required.");
            return;
        }
        if (!selectedStructuralMapping && !rawMapping) {
            setError(
                format === "DOCX"
                    ? "DOCX placeholder or structural mapping is required."
                    : "PDF AcroForm field name is required."
            );
            return;
        }

        let validationRules = null;
        try {
            validationRules = buildValidationRules();
        } catch (validationErr) {
            setError(validationErr.message);
            return;
        }

        const documentMapping =
            format === "DOCX"
                ? selectedStructuralMapping || {
                      placeholder: formatDocxPlaceholder(rawMapping),
                  }
                : selectedStructuralMapping?.mappingType === "pdf_bbox"
                ? buildCleanStructuralMapping(selectedStructuralMapping)
                : { pdfFieldName: rawMapping };

        const payload = {
            key,
            label,
            fieldType: form.fieldType,
            required: form.required,
            questionPrompt,
            defaultValue: form.defaultValue.trim() || null,
            validationRules,
            documentMapping,
        };

        setSavingField(true);
        setError("");
        setSuccess("");

        try {
            if (editingFieldId) {
                await smartDocumentService.updateTemplateField(
                    projectId,
                    template.id,
                    currentVersion.id,
                    editingFieldId,
                    payload
                );
                setSuccess(`Field "${label}" updated.`);
            } else {
                await smartDocumentService.addTemplateField(
                    projectId,
                    template.id,
                    currentVersion.id,
                    {
                        ...payload,
                        orderIndex: sortedFields.length,
                    }
                );
                setSuccess(`Field "${label}" added.`);
            }

            setEditingFieldId(null);
            setSelectedStructuralMapping(null);
            setForm(EMPTY_FORM);
            await refreshVersionFromServer();
        } catch (err) {
            setError(errorMessage(err, "Failed to save field configuration"));
        } finally {
            setSavingField(false);
        }
    };

    const handleConfirmDelete = async () => {
        if (!deletingField || deleting || isReadOnly) return;
        setDeleting(true);
        setError("");
        setSuccess("");

        try {
            await smartDocumentService.deleteTemplateField(
                projectId,
                template.id,
                currentVersion.id,
                deletingField.id
            );
            if (editingFieldId === deletingField.id) {
                setEditingFieldId(null);
                setForm(EMPTY_FORM);
            }
            setSuccess(`Field "${deletingField.label}" deleted.`);
            setDeletingField(null);
            await refreshVersionFromServer();
        } catch (err) {
            setError(errorMessage(err, "Failed to delete field"));
        } finally {
            setDeleting(false);
        }
    };

    const handleMoveField = async (index, direction) => {
        if (reordering || isReadOnly) return;
        const targetIndex = index + direction;
        if (targetIndex < 0 || targetIndex >= sortedFields.length) return;

        const nextOrder = [...sortedFields];
        const [moved] = nextOrder.splice(index, 1);
        nextOrder.splice(targetIndex, 0, moved);

        setReordering(true);
        setError("");
        try {
            await smartDocumentService.reorderTemplateFields(
                projectId,
                template.id,
                currentVersion.id,
                nextOrder.map((f) => f.id)
            );
            await refreshVersionFromServer();
        } catch (err) {
            setError(errorMessage(err, "Failed to reorder fields"));
        } finally {
            setReordering(false);
        }
    };

    const handleConfirmPublish = async () => {
        if (publishing || isReadOnly) return;
        setPublishing(true);
        setError("");
        setSuccess("");

        try {
            const publishedTemplate =
                await smartDocumentService.publishTemplateVersion(
                    projectId,
                    template.id,
                    currentVersion.id
                );
            setShowPublishConfirm(false);
            if (onPublished) {
                onPublished(publishedTemplate);
            }
        } catch (err) {
            setShowPublishConfirm(false);
            setError(
                errorMessage(
                    err,
                    "Publish validation failed. Verify all field mappings match the source document."
                )
            );
        } finally {
            setPublishing(false);
        }
    };

    return (
        <div className="space-y-4">
            <section className="panel space-y-3">
                <div className="panel-head">
                    <div className="space-y-1">
                        <div className="flex items-center gap-2 flex-wrap">
                            <button
                                type="button"
                                className="btn btn-secondary text-xs"
                                onClick={onBack}
                            >
                                <ArrowLeft size={14} />
                                Back to Templates
                            </button>
                            <h2 className="text-lg font-semibold">
                                {template.name}
                            </h2>
                            <span className="badge">{format}</span>
                            <span className="badge">
                                v{currentVersion?.versionNumber} (
                                {currentVersion?.status})
                            </span>
                        </div>
                        <p className="muted-text text-xs">
                            Configure structured fields and{" "}
                            {format === "DOCX"
                                ? "DOCX {{placeholder}} mappings"
                                : "PDF AcroForm field mappings"}
                            , then publish to make this version available for
                            completion sessions.
                        </p>
                    </div>

                    {!isReadOnly && (
                        <button
                            type="button"
                            className="btn btn-primary"
                            disabled={
                                publishing ||
                                loadingVersion ||
                                sortedFields.length === 0
                            }
                            onClick={() => {
                                setError("");
                                setShowPublishConfirm(true);
                            }}
                        >
                            <Rocket size={14} />
                            Publish Version
                        </button>
                    )}
                </div>

                {sortedFields.length === 0 && !isReadOnly && (
                    <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded px-3 py-2">
                        Add at least one configured field before publishing this
                        draft version.
                    </p>
                )}

                {invalidMappingCount > 0 && !isReadOnly && (
                    <p className="text-xs text-red-700 bg-red-50 border border-red-200 rounded px-3 py-2 flex items-center gap-1.5">
                        <AlertTriangle size={14} />
                        {invalidMappingCount} configured{" "}
                        {invalidMappingCount === 1 ? "field has" : "fields have"}{" "}
                        a mapping not found in the source document. Publishing
                        will fail until fixed.
                    </p>
                )}

                <Alert
                    type="success"
                    message={success}
                    onDismiss={() => setSuccess("")}
                />
                <Alert
                    type="error"
                    message={error}
                    onDismiss={() => setError("")}
                />
            </section>

            {!isReadOnly && (loadingDetected || detectedLoaded) && (
                <section className="panel space-y-3">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                        <h3 className="text-sm font-semibold">
                            Discovered Source Fields (
                            {visibleSuggestions.length || detectedFields.length})
                        </h3>
                        {detectedLoaded && (
                            <span className="text-xs text-gray-500">
                                Mapped: {mappedIdentitySet.size}
                            </span>
                        )}
                    </div>
                    {loadingDetected ? (
                        <p className="text-xs text-gray-500">
                            Inspecting source document fields...
                        </p>
                    ) : visibleSuggestions.length > 0 ? (
                        <div className="space-y-3">
                            {[
                                {
                                    title: "Explicit Placeholders",
                                    items: visibleSuggestions.filter(
                                        (s) =>
                                            s.detectionMethod === "PLACEHOLDER" &&
                                            !(s.warnings || []).length
                                    ),
                                },
                                {
                                    title: "Detected PDF AcroForm Fields",
                                    items: visibleSuggestions.filter(
                                        (s) =>
                                            s.detectionMethod === "PDF_ACROFORM" &&
                                            !(s.warnings || []).length
                                    ),
                                },
                                {
                                    title: "Detected PDF Text-Layout Fields",
                                    items: visibleSuggestions.filter(
                                        (s) =>
                                            s.detectionMethod === "PDF_TEXT_LAYOUT" &&
                                            !(s.warnings || []).length
                                    ),
                                },
                                {
                                    title: "Automatically Detected Table Fields",
                                    items: visibleSuggestions.filter(
                                        (s) =>
                                            s.detectionMethod === "DOCX_TABLE_CELL" &&
                                            !(s.warnings || []).length
                                    ),
                                },
                                {
                                    title: "Blank-Line Fields",
                                    items: visibleSuggestions.filter(
                                        (s) =>
                                            (s.detectionMethod === "DOCX_BLANK_LINE" ||
                                                s.detectionMethod ===
                                                    "DOCX_EMPTY_PARAGRAPH") &&
                                            !(s.warnings || []).length
                                    ),
                                },
                                {
                                    title: "Ambiguous or Duplicate Fields",
                                    items: visibleSuggestions.filter(
                                        (s) => (s.warnings || []).length > 0
                                    ),
                                },
                            ]
                                .filter((g) => g.items.length > 0)
                                .map((group) => (
                                    <div key={group.title} className="space-y-1.5">
                                        <p className="text-xs font-semibold text-gray-600">
                                            {group.title} ({group.items.length})
                                        </p>
                                        <div className="flex flex-wrap gap-2">
                                            {group.items.map((s) => {
                                                const id = getMappingIdentity(
                                                    s.location,
                                                    format
                                                );
                                                const isMapped =
                                                    mappedIdentitySet.has(id);
                                                return (
                                                    <div
                                                        key={s.detectionId}
                                                        className={`text-xs px-2.5 py-1.5 rounded border flex items-center gap-2 ${
                                                            isMapped
                                                                ? "bg-green-50 border-green-200 text-green-800"
                                                                : (s.warnings || []).length > 0
                                                                ? "bg-amber-50 border-amber-200 text-amber-900"
                                                                : "bg-white border-gray-300 text-gray-800"
                                                        }`}
                                                    >
                                                        {isMapped && (
                                                            <CheckCircle2 size={12} />
                                                        )}
                                                        <span className="font-medium">
                                                            {s.label}
                                                        </span>
                                                        <code className="text-[10px] opacity-80">
                                                            {s.suggestedKey}
                                                        </code>
                                                        <span className="text-[10px] opacity-70">
                                                            {s.suggestedFieldType} ·{" "}
                                                            {Math.round(
                                                                (s.confidence ?? 0) * 100
                                                            )}
                                                            %
                                                        </span>
                                                        {(s.warnings || []).length > 0 && (
                                                            <span className="text-[10px] text-amber-800">
                                                                ({s.warnings.join(", ")})
                                                            </span>
                                                        )}
                                                        {!isMapped && (
                                                            <>
                                                                <button
                                                                    type="button"
                                                                    className="text-[11px] font-semibold underline"
                                                                    onClick={() =>
                                                                        handleUseSuggestion(
                                                                            s
                                                                        )
                                                                    }
                                                                >
                                                                    Use
                                                                </button>
                                                                <button
                                                                    type="button"
                                                                    className="text-[11px] text-gray-500 hover:text-gray-800"
                                                                    onClick={() =>
                                                                        setDismissedIds(
                                                                            (prev) => [
                                                                                ...prev,
                                                                                s.detectionId,
                                                                            ]
                                                                        )
                                                                    }
                                                                >
                                                                    Dismiss
                                                                </button>
                                                            </>
                                                        )}
                                                    </div>
                                                );
                                            })}
                                        </div>
                                    </div>
                                ))}
                        </div>
                    ) : detectedFields.length === 0 ? (
                        <p className="text-xs text-gray-500">
                            No fields were detected in the source document.
                        </p>
                    ) : (
                        <div className="flex flex-wrap gap-2">
                            {detectedFields.map((raw) => {
                                const normalized =
                                    format === "DOCX"
                                        ? formatDocxPlaceholder(raw)
                                        : String(raw).trim();
                                const id =
                                    format === "DOCX"
                                        ? `ph:${normalized}`
                                        : `pdf:${normalized}`;
                                const isMapped = mappedIdentitySet.has(id);
                                return (
                                    <button
                                        key={raw}
                                        type="button"
                                        disabled={isMapped}
                                        onClick={() =>
                                            handleUseDetectedField(raw)
                                        }
                                        className={`text-xs px-2.5 py-1 rounded border flex items-center gap-1 ${
                                            isMapped
                                                ? "bg-green-50 border-green-200 text-green-700 cursor-default"
                                                : "bg-white border-gray-300 hover:bg-gray-50 text-gray-800"
                                        }`}
                                    >
                                        {isMapped && <CheckCircle2 size={12} />}
                                        <code>{normalized || raw}</code>
                                        <span className="text-[10px] opacity-75">
                                            {isMapped
                                                ? "(Mapped)"
                                                : "(Unmapped)"}
                                        </span>
                                    </button>
                                );
                            })}
                        </div>
                    )}
                </section>
            )}

            {!isReadOnly && format === "FILLABLE_PDF" && (
                <PdfCoordinatePanel
                    pdfUrl={sourcePdfUrl}
                    suggestions={visibleSuggestions}
                    configuredFields={sortedFields}
                    selectedId={selectedSuggestionId}
                    onSelectSuggestion={(s) => handleUseSuggestion(s)}
                    onManualRectCreated={(rect) => {
                        setEditingFieldId(null);
                        setSelectedSuggestionId(null);
                        setSelectedStructuralMapping(rect);
                        setForm({
                            ...EMPTY_FORM,
                            label: rect.labelText || "Manual Field",
                            key: "manual_field",
                            questionPrompt: "Please provide Manual Field.",
                            mappingValue: getMappingValue(
                                { documentMapping: rect },
                                format
                            ),
                        });
                    }}
                />
            )}

            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
                <section className="panel lg:col-span-7 space-y-3">
                    <div className="flex items-center justify-between">
                        <h3 className="text-sm font-semibold">
                            Configured Fields ({sortedFields.length})
                        </h3>
                        {loadingVersion && (
                            <span className="text-xs text-gray-500">
                                Refreshing...
                            </span>
                        )}
                    </div>

                    {sortedFields.length === 0 ? (
                        <EmptyMessage message="No fields configured yet. Use the form to add your first field." />
                    ) : (
                        <div className="space-y-2">
                            {sortedFields.map((field, idx) => {
                                const mapping = getMappingValue(field, format);
                                const opts = field.validationRules?.options;
                                return (
                                    <div
                                        key={field.id}
                                        className="border rounded p-3 bg-white flex flex-col gap-2"
                                    >
                                        <div className="flex items-start justify-between gap-2">
                                            <div className="space-y-1">
                                                <div className="flex items-center gap-2 flex-wrap">
                                                    <span className="text-xs text-gray-400 font-mono">
                                                        #{idx + 1}
                                                    </span>
                                                    <span className="font-medium text-sm">
                                                        {field.label}
                                                    </span>
                                                    <code className="text-xs bg-gray-100 px-1.5 py-0.5 rounded">
                                                        {field.key}
                                                    </code>
                                                    <span className="badge text-xs">
                                                        {field.fieldType}
                                                    </span>
                                                    {field.required && (
                                                        <span className="badge text-xs">
                                                            Required
                                                        </span>
                                                    )}
                                                    {detectedLoaded &&
                                                        !detectedIdentitySet.has(
                                                            getMappingIdentity(
                                                                field.documentMapping,
                                                                format
                                                            )
                                                        ) && (
                                                            <span className="text-[11px] px-1.5 py-0.5 rounded bg-red-50 border border-red-200 text-red-700 flex items-center gap-1">
                                                                <AlertTriangle
                                                                    size={11}
                                                                />
                                                                Invalid mapping
                                                                (not in source)
                                                            </span>
                                                        )}
                                                </div>
                                                <p className="text-xs text-gray-600">
                                                    Prompt:{" "}
                                                    {field.questionPrompt}
                                                </p>
                                                <p className="text-xs text-gray-500">
                                                    Mapping:{" "}
                                                    <code>{mapping}</code>
                                                    {Array.isArray(opts) &&
                                                        opts.length > 0 && (
                                                            <span>
                                                                {" "}
                                                                · Options:{" "}
                                                                {opts.join(
                                                                    ", "
                                                                )}
                                                            </span>
                                                        )}
                                                </p>
                                            </div>

                                            {!isReadOnly && (
                                                <div className="flex items-center gap-1 shrink-0">
                                                    <button
                                                        type="button"
                                                        className="btn btn-secondary text-xs p-1.5"
                                                        title="Move up"
                                                        disabled={
                                                            idx === 0 ||
                                                            reordering
                                                        }
                                                        onClick={() =>
                                                            handleMoveField(
                                                                idx,
                                                                -1
                                                            )
                                                        }
                                                    >
                                                        <ArrowUp size={13} />
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="btn btn-secondary text-xs p-1.5"
                                                        title="Move down"
                                                        disabled={
                                                            idx ===
                                                                sortedFields.length -
                                                                    1 ||
                                                            reordering
                                                        }
                                                        onClick={() =>
                                                            handleMoveField(
                                                                idx,
                                                                1
                                                            )
                                                        }
                                                    >
                                                        <ArrowDown size={13} />
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="btn btn-secondary text-xs p-1.5"
                                                        title="Edit field"
                                                        onClick={() =>
                                                            handleStartEdit(
                                                                field
                                                            )
                                                        }
                                                    >
                                                        <Edit3 size={13} />
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="btn btn-secondary text-xs p-1.5 text-red-700"
                                                        title="Delete field"
                                                        onClick={() =>
                                                            setDeletingField(
                                                                field
                                                            )
                                                        }
                                                    >
                                                        <Trash2 size={13} />
                                                    </button>
                                                </div>
                                            )}
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </section>

                {!isReadOnly && (
                    <section className="panel lg:col-span-5 space-y-3">
                        <h3 className="text-sm font-semibold">
                            {editingFieldId ? "Edit Field" : "Add Field"}
                        </h3>
                        <form onSubmit={handleSaveField} className="space-y-3">
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                                <div>
                                    <label className="block text-xs text-gray-600 mb-1">
                                        Field Key *
                                    </label>
                                    <input
                                        type="text"
                                        className="input w-full"
                                        placeholder="employee_name"
                                        value={form.key}
                                        disabled={savingField}
                                        onChange={(e) =>
                                            setForm((prev) => ({
                                                ...prev,
                                                key: e.target.value,
                                            }))
                                        }
                                    />
                                </div>
                                <div>
                                    <label className="block text-xs text-gray-600 mb-1">
                                        Label *
                                    </label>
                                    <input
                                        type="text"
                                        className="input w-full"
                                        placeholder="Employee Name"
                                        value={form.label}
                                        disabled={savingField}
                                        onChange={(e) =>
                                            setForm((prev) => ({
                                                ...prev,
                                                label: e.target.value,
                                            }))
                                        }
                                    />
                                </div>
                            </div>

                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
                                <div>
                                    <label className="block text-xs text-gray-600 mb-1">
                                        Field Type *
                                    </label>
                                    <select
                                        className="input w-full"
                                        value={form.fieldType}
                                        disabled={savingField}
                                        onChange={(e) =>
                                            setForm((prev) => ({
                                                ...prev,
                                                fieldType: e.target.value,
                                            }))
                                        }
                                    >
                                        {FIELD_TYPES.map((ft) => (
                                            <option key={ft} value={ft}>
                                                {ft}
                                            </option>
                                        ))}
                                    </select>
                                </div>
                                <label className="flex items-center gap-2 text-sm pt-4 cursor-pointer">
                                    <input
                                        type="checkbox"
                                        checked={form.required}
                                        disabled={savingField}
                                        onChange={(e) =>
                                            setForm((prev) => ({
                                                ...prev,
                                                required: e.target.checked,
                                            }))
                                        }
                                    />
                                    Required field
                                </label>
                            </div>

                            <div>
                                <label className="block text-xs text-gray-600 mb-1">
                                    {format === "DOCX"
                                        ? "DOCX Placeholder *"
                                        : "PDF AcroForm Field Name *"}
                                </label>
                                <input
                                    type="text"
                                    className="input w-full font-mono text-sm"
                                    placeholder={
                                        format === "DOCX"
                                            ? "{{employee_name}}"
                                            : "employee_name"
                                    }
                                    value={form.mappingValue}
                                    disabled={savingField}
                                    onChange={(e) =>
                                        setForm((prev) => ({
                                            ...prev,
                                            mappingValue: e.target.value,
                                        }))
                                    }
                                />
                                <p className="text-xs text-gray-500 mt-1">
                                    {format === "DOCX"
                                        ? "Must match a {{placeholder}} in the uploaded DOCX."
                                        : "Must match an exact AcroForm field name in the uploaded PDF."}
                                </p>
                            </div>

                            <div>
                                <label className="block text-xs text-gray-600 mb-1">
                                    Question Prompt *
                                </label>
                                <textarea
                                    className="input w-full"
                                    rows={2}
                                    placeholder="What is the employee's full legal name?"
                                    value={form.questionPrompt}
                                    disabled={savingField}
                                    onChange={(e) =>
                                        setForm((prev) => ({
                                            ...prev,
                                            questionPrompt: e.target.value,
                                        }))
                                    }
                                />
                            </div>

                            <div>
                                <label className="block text-xs text-gray-600 mb-1">
                                    Default Value (optional)
                                </label>
                                <input
                                    type="text"
                                    className="input w-full"
                                    value={form.defaultValue}
                                    disabled={savingField}
                                    onChange={(e) =>
                                        setForm((prev) => ({
                                            ...prev,
                                            defaultValue: e.target.value,
                                        }))
                                    }
                                />
                            </div>

                            {form.fieldType === "SELECT" && (
                                <div>
                                    <label className="block text-xs text-gray-600 mb-1">
                                        Select Options * (comma or newline
                                        separated)
                                    </label>
                                    <textarea
                                        className="input w-full"
                                        rows={2}
                                        placeholder="Full-Time, Part-Time, Contractor"
                                        value={form.optionsText}
                                        disabled={savingField}
                                        onChange={(e) =>
                                            setForm((prev) => ({
                                                ...prev,
                                                optionsText: e.target.value,
                                            }))
                                        }
                                    />
                                </div>
                            )}

                            {(form.fieldType === "TEXT" ||
                                form.fieldType === "EMAIL" ||
                                form.fieldType === "PHONE") && (
                                <div className="space-y-2 border-t pt-2">
                                    <p className="text-xs font-medium text-gray-600">
                                        Optional Validation Rules
                                    </p>
                                    <div className="grid grid-cols-2 gap-2">
                                        <input
                                            type="number"
                                            min={0}
                                            className="input w-full"
                                            placeholder="Min length"
                                            value={form.minLength}
                                            disabled={savingField}
                                            onChange={(e) =>
                                                setForm((prev) => ({
                                                    ...prev,
                                                    minLength: e.target.value,
                                                }))
                                            }
                                        />
                                        <input
                                            type="number"
                                            min={1}
                                            className="input w-full"
                                            placeholder="Max length"
                                            value={form.maxLength}
                                            disabled={savingField}
                                            onChange={(e) =>
                                                setForm((prev) => ({
                                                    ...prev,
                                                    maxLength: e.target.value,
                                                }))
                                            }
                                        />
                                    </div>
                                    <input
                                        type="text"
                                        className="input w-full font-mono text-xs"
                                        placeholder="Regex pattern (optional)"
                                        value={form.pattern}
                                        disabled={savingField}
                                        onChange={(e) =>
                                            setForm((prev) => ({
                                                ...prev,
                                                pattern: e.target.value,
                                            }))
                                        }
                                    />
                                </div>
                            )}

                            {form.fieldType === "NUMBER" && (
                                <div className="space-y-2 border-t pt-2">
                                    <p className="text-xs font-medium text-gray-600">
                                        Optional Numeric Bounds
                                    </p>
                                    <div className="grid grid-cols-2 gap-2">
                                        <input
                                            type="number"
                                            step="any"
                                            className="input w-full"
                                            placeholder="Min value"
                                            value={form.minValue}
                                            disabled={savingField}
                                            onChange={(e) =>
                                                setForm((prev) => ({
                                                    ...prev,
                                                    minValue: e.target.value,
                                                }))
                                            }
                                        />
                                        <input
                                            type="number"
                                            step="any"
                                            className="input w-full"
                                            placeholder="Max value"
                                            value={form.maxValue}
                                            disabled={savingField}
                                            onChange={(e) =>
                                                setForm((prev) => ({
                                                    ...prev,
                                                    maxValue: e.target.value,
                                                }))
                                            }
                                        />
                                    </div>
                                </div>
                            )}

                            <div className="flex items-center justify-end gap-2 pt-2">
                                {editingFieldId && (
                                    <button
                                        type="button"
                                        className="btn btn-secondary"
                                        disabled={savingField}
                                        onClick={handleCancelEdit}
                                    >
                                        Cancel Edit
                                    </button>
                                )}
                                <button
                                    type="submit"
                                    className="btn btn-primary"
                                    disabled={savingField}
                                >
                                    <Plus size={14} />
                                    {savingField
                                        ? "Saving..."
                                        : editingFieldId
                                        ? "Update Field"
                                        : "Add Field"}
                                </button>
                            </div>
                        </form>
                    </section>
                )}
            </div>

            {deletingField && (
                <Modal
                    title="Delete Field"
                    onClose={() => (deleting ? null : setDeletingField(null))}
                >
                    <div className="space-y-4">
                        <p className="text-sm text-gray-700">
                            Delete field <strong>{deletingField.label}</strong>{" "}
                            (<code>{deletingField.key}</code>) from draft v
                            {currentVersion?.versionNumber}?
                        </p>
                        <div className="flex items-center justify-end gap-2">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={deleting}
                                onClick={() => setDeletingField(null)}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={deleting}
                                onClick={handleConfirmDelete}
                            >
                                {deleting ? "Deleting..." : "Confirm Delete"}
                            </button>
                        </div>
                    </div>
                </Modal>
            )}

            {showPublishConfirm && (
                <Modal
                    title="Publish Template Version"
                    onClose={() =>
                        publishing ? null : setShowPublishConfirm(false)
                    }
                >
                    <div className="space-y-4">
                        <p className="text-sm text-gray-700">
                            Publish <strong>{template.name}</strong> v
                            {currentVersion?.versionNumber} with{" "}
                            <strong>{sortedFields.length}</strong>{" "}
                            {sortedFields.length === 1 ? "field" : "fields"}?
                        </p>
                        <p className="text-xs text-gray-600">
                            The backend will verify that every configured
                            mapping exists in the uploaded {format} source file.
                            Once published, v{currentVersion?.versionNumber} is
                            immutable and becomes the active version for new
                            completion sessions.
                        </p>
                        <div className="flex items-center justify-end gap-2">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={publishing}
                                onClick={() => setShowPublishConfirm(false)}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={publishing}
                                onClick={handleConfirmPublish}
                            >
                                {publishing
                                    ? "Publishing..."
                                    : "Confirm Publish"}
                            </button>
                        </div>
                    </div>
                </Modal>
            )}
        </div>
    );
}

export default TemplateFieldBuilder;
