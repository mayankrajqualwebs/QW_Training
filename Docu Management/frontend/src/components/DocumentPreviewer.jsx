import { useEffect, useRef, useState } from "react";
import { renderAsync } from "docx-preview";
import { AlertTriangle, Download, FileText, RefreshCw } from "lucide-react";
import "./DocumentPreviewer.css";

const DOCX_MIME =
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const DEFAULT_MAX_DOCX_BYTES = 25 * 1024 * 1024; // 25 MB

function detectFormat(contentType, fileName) {
    const mime = String(contentType || "").toLowerCase();
    const name = String(fileName || "").toLowerCase();

    if (mime.includes("pdf") || name.endsWith(".pdf")) {
        return "pdf";
    }
    if (
        mime === DOCX_MIME ||
        mime.includes("wordprocessingml") ||
        name.endsWith(".docx")
    ) {
        return "docx";
    }
    return "unsupported";
}

export function DocumentPreviewer({
    url,
    fileName = "document",
    contentType = "",
    downloadUrl,
    onDownload,
    height = 560,
    className = "",
    maxDocxBytes = DEFAULT_MAX_DOCX_BYTES,
}) {
    const containerRef = useRef(null);
    const renderSeqRef = useRef(0);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");

    const format = detectFormat(contentType, fileName);
    const effectiveDownloadUrl = downloadUrl || url;

    useEffect(() => {
        if (format !== "docx") {
            return;
        }

        const container = containerRef.current;
        if (!container) {
            return;
        }

        container.innerHTML = "";

        if (!url) {
            setError("Preview URL is unavailable.");
            setLoading(false);
            return;
        }

        const controller = new AbortController();
        const currentSeq = ++renderSeqRef.current;
        let cancelled = false;

        async function loadAndRenderDocx() {
            setLoading(true);
            setError("");

            try {
                const response = await fetch(url, {
                    method: "GET",
                    signal: controller.signal,
                });

                if (!response.ok) {
                    throw new Error(
                        `Unable to fetch document (${response.status}). The link may have expired or access was denied.`
                    );
                }

                const contentLength = Number(
                    response.headers.get("content-length") || 0
                );
                if (contentLength > maxDocxBytes) {
                    throw new Error(
                        "This DOCX file is too large for in-browser preview. Please download it to view."
                    );
                }

                const arrayBuffer = await response.arrayBuffer();
                if (cancelled || renderSeqRef.current !== currentSeq) return;

                if (arrayBuffer.byteLength > maxDocxBytes) {
                    throw new Error(
                        "This DOCX file is too large for in-browser preview. Please download it to view."
                    );
                }

                const detachedTarget = document.createElement("div");
                await renderAsync(arrayBuffer, detachedTarget, undefined, {
                    inWrapper: true,
                    ignoreWidth: false,
                    ignoreHeight: false,
                    ignoreFonts: false,
                    breakPages: true,
                    renderHeaders: true,
                    renderFooters: true,
                    renderFootnotes: true,
                    renderEndnotes: true,
                });

                if (
                    cancelled ||
                    renderSeqRef.current !== currentSeq ||
                    !containerRef.current
                ) {
                    return;
                }

                containerRef.current.innerHTML = "";
                containerRef.current.appendChild(detachedTarget);
            } catch (err) {
                if (
                    cancelled ||
                    renderSeqRef.current !== currentSeq ||
                    err?.name === "AbortError"
                ) {
                    return;
                }
                if (containerRef.current) {
                    containerRef.current.innerHTML = "";
                }
                setError(
                    err?.message ||
                        "Failed to render DOCX preview. Please download the file to view it externally."
                );
            } finally {
                if (!cancelled && renderSeqRef.current === currentSeq) {
                    setLoading(false);
                }
            }
        }

        loadAndRenderDocx();

        return () => {
            cancelled = true;
            controller.abort();
            container.innerHTML = "";
        };
    }, [url, format, maxDocxBytes]);

    const renderDownloadButton = () => {
        if (onDownload) {
            return (
                <button
                    type="button"
                    className="inline-flex items-center gap-1.5 rounded-md border border-gray-300 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50"
                    onClick={onDownload}
                >
                    <Download size={13} />
                    Download
                </button>
            );
        }
        if (effectiveDownloadUrl) {
            return (
                <a
                    href={effectiveDownloadUrl}
                    download={fileName}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-md border border-gray-300 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50"
                >
                    <Download size={13} />
                    Download
                </a>
            );
        }
        return null;
    };

    const heightStyle =
        typeof height === "number" ? `${height}px` : height || "560px";
    const fillHeight = heightStyle === "100%";

    return (
        <div
            className={`flex flex-col w-full overflow-hidden rounded-lg border border-gray-200 bg-white ${className}`}
            style={fillHeight ? { height: "100%", minHeight: 0 } : undefined}
        >
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-gray-200 bg-gray-50 px-3 py-2 text-xs text-gray-700">
                <div className="flex items-center gap-2 min-w-0">
                    <FileText size={14} className="shrink-0 text-gray-500" />
                    <span className="truncate font-medium">{fileName}</span>
                    <span className="rounded bg-gray-200 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-gray-600">
                        {format === "unsupported" ? "FILE" : format}
                    </span>
                </div>
                {renderDownloadButton()}
            </div>

            {format === "pdf" && url ? (
                <iframe
                    src={url}
                    title={fileName}
                    className="w-full flex-1 border-0 bg-white"
                    style={
                        fillHeight
                            ? { minHeight: 0, height: "100%" }
                            : { height: heightStyle }
                    }
                />
            ) : format === "docx" ? (
                <div
                    className="doc-preview-viewport flex-1"
                    style={
                        fillHeight
                            ? { minHeight: 0, height: "100%" }
                            : { height: heightStyle }
                    }
                >
                    {loading && (
                        <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 bg-gray-100/90 text-sm text-gray-600">
                            <RefreshCw size={20} className="spin" />
                            <span>Loading document preview...</span>
                        </div>
                    )}

                    {error && !loading && (
                        <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
                            <AlertTriangle
                                size={24}
                                className="text-amber-600"
                            />
                            <div className="max-w-md space-y-1">
                                <p className="text-sm font-medium text-gray-800">
                                    Preview Unavailable
                                </p>
                                <p className="text-xs text-gray-600">{error}</p>
                            </div>
                            {renderDownloadButton()}
                        </div>
                    )}

                    <div
                        ref={containerRef}
                        className="docx-preview-container min-h-full p-4"
                        style={{ display: error ? "none" : "block" }}
                    />
                </div>
            ) : (
                <div
                    className="flex flex-col items-center justify-center gap-3 p-6 text-center text-sm text-gray-600"
                    style={{ height: "220px" }}
                >
                    <FileText size={24} className="text-gray-400" />
                    <p>
                        In-app preview is not available for this file type.
                        Please download the file to view it.
                    </p>
                    {renderDownloadButton()}
                </div>
            )}
        </div>
    );
}

export default DocumentPreviewer;
