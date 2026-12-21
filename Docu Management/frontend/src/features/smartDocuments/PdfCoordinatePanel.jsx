import { useEffect, useMemo, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut } from "lucide-react";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorker;

/**
 * Interactive PDF page coordinate overlay for reviewing PDF_TEXT_LAYOUT
 * detections, configured pdf_bbox mappings, and drawing new manual rectangles.
 * All persisted coordinates are in PDF points (top-left origin, 1-based page).
 */
export function PdfCoordinatePanel({
    pdfUrl = "",
    suggestions = [],
    configuredFields = [],
    selectedId = null,
    onSelectSuggestion,
    onManualRectCreated,
}) {
    const [pageNum, setPageNum] = useState(1);
    const [zoom, setZoom] = useState(1);
    const [drawing, setDrawing] = useState(null);
    const [pdfDoc, setPdfDoc] = useState(null);
    const [pdfPageCount, setPdfPageCount] = useState(0);
    const [pdfError, setPdfError] = useState("");
    const [pdfLoading, setPdfLoading] = useState(false);
    const stageRef = useRef(null);
    const canvasRef = useRef(null);

    useEffect(() => {
        const cleanUrl = typeof pdfUrl === "string" ? pdfUrl.trim() : "";
        if (!cleanUrl) {
            setPdfDoc(null);
            setPdfPageCount(0);
            setPdfError("");
            return;
        }
        let cancelled = false;
        let loadedDoc = null;
        setPdfLoading(true);
        setPdfError("");
        const task = pdfjsLib.getDocument({ url: cleanUrl });
        task.promise
            .then((doc) => {
                if (cancelled) {
                    void doc.destroy();
                    return;
                }
                loadedDoc = doc;
                setPdfDoc(doc);
                setPdfPageCount(doc.numPages || 0);
            })
            .catch((err) => {
                if (cancelled) return;
                setPdfError(err?.message || "Failed to load source PDF preview.");
            })
            .finally(() => {
                if (!cancelled) setPdfLoading(false);
            });

        return () => {
            cancelled = true;
            if (loadedDoc) {
                loadedDoc.destroy().catch(() => {});
            } else {
                task.destroy().catch(() => {});
            }
        };
    }, [pdfUrl]);

    const pagesInfo = useMemo(() => {
        const map = new Map();
        const register = (loc) => {
            if (!loc) return;
            const p = Number(loc.page || 1);
            if (!map.has(p)) {
                map.set(p, {
                    width: Number(loc.pageWidth || 612),
                    height: Number(loc.pageHeight || 792),
                });
            }
        };
        suggestions.forEach((s) => register(s.location));
        configuredFields.forEach((f) => register(f.documentMapping));
        if (map.size === 0) {
            map.set(1, { width: 612, height: 792 });
        }
        return map;
    }, [suggestions, configuredFields]);

    const totalPages = Math.max(
        pdfPageCount || 0,
        ...Array.from(pagesInfo.keys()),
        1
    );
    const safePage = Math.min(Math.max(pageNum, 1), totalPages);
    const dims = pagesInfo.get(safePage) || { width: 612, height: 792 };

    const scale = zoom * 0.85;
    const displayW = Math.round(dims.width * scale);
    const displayH = Math.round(dims.height * scale);

    useEffect(() => {
        if (!pdfDoc || !canvasRef.current) return;
        let cancelled = false;
        let renderTask = null;

        pdfDoc
            .getPage(safePage)
            .then((page) => {
                if (cancelled || !canvasRef.current) return;
                const viewport = page.getViewport({ scale });
                const canvas = canvasRef.current;
                canvas.width = Math.round(viewport.width);
                canvas.height = Math.round(viewport.height);
                const ctx = canvas.getContext("2d");
                renderTask = page.render({ canvasContext: ctx, viewport });
                return renderTask.promise;
            })
            .catch((err) => {
                if (cancelled || err?.name === "RenderingCancelledException") {
                    return;
                }
                setPdfError(err?.message || "Failed to render PDF page.");
            });

        return () => {
            cancelled = true;
            if (renderTask) {
                renderTask.cancel();
            }
        };
    }, [pdfDoc, safePage, scale]);

    const pageSuggestions = suggestions.filter(
        (s) =>
            s.detectionMethod === "PDF_TEXT_LAYOUT" &&
            Number(s.location?.page || 1) === safePage
    );

    const pageConfigured = configuredFields.filter(
        (f) =>
            f.documentMapping?.mappingType === "pdf_bbox" &&
            Number(f.documentMapping?.page || 1) === safePage
    );

    const toPdfPoint = (clientX, clientY) => {
        const rect = stageRef.current?.getBoundingClientRect();
        if (!rect) return { x: 0, y: 0 };
        const x = Math.max(0, Math.min(dims.width, (clientX - rect.left) / scale));
        const y = Math.max(0, Math.min(dims.height, (clientY - rect.top) / scale));
        return { x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) };
    };

    const handleMouseDown = (e) => {
        if (!onManualRectCreated || e.target !== stageRef.current) return;
        const pt = toPdfPoint(e.clientX, e.clientY);
        setDrawing({ x0: pt.x, y0: pt.y, x1: pt.x, y1: pt.y });
    };

    const handleMouseMove = (e) => {
        if (!drawing) return;
        const pt = toPdfPoint(e.clientX, e.clientY);
        setDrawing((prev) => ({ ...prev, x1: pt.x, y1: pt.y }));
    };

    const handleMouseUp = () => {
        if (!drawing) return;
        const x0 = Math.min(drawing.x0, drawing.x1);
        const y0 = Math.min(drawing.y0, drawing.y1);
        const x1 = Math.max(drawing.x0, drawing.x1);
        const y1 = Math.max(drawing.y0, drawing.y1);
        setDrawing(null);
        if (x1 - x0 >= 12 && y1 - y0 >= 8 && onManualRectCreated) {
            onManualRectCreated({
                mappingType: "pdf_bbox",
                page: safePage,
                x0: Number(x0.toFixed(2)),
                y0: Number(y0.toFixed(2)),
                x1: Number(x1.toFixed(2)),
                y1: Number(y1.toFixed(2)),
                labelText: "Manual Field",
            });
        }
    };

    return (
        <section className="panel space-y-3">
            <div className="flex items-center justify-between flex-wrap gap-2">
                <div>
                    <h3 className="text-sm font-semibold">
                        PDF Coordinate Map — Page {safePage} of {totalPages}
                    </h3>
                    <p className="text-xs text-gray-500">
                        {dims.width} × {dims.height} pt · Click a box to select
                        or drag on blank canvas to draw a manual field region.
                    </p>
                </div>
                <div className="flex items-center gap-1.5">
                    <button
                        type="button"
                        className="btn btn-secondary text-xs p-1.5"
                        disabled={safePage <= 1}
                        onClick={() => setPageNum((p) => Math.max(1, p - 1))}
                    >
                        <ChevronLeft size={14} />
                    </button>
                    <button
                        type="button"
                        className="btn btn-secondary text-xs p-1.5"
                        disabled={safePage >= totalPages}
                        onClick={() =>
                            setPageNum((p) => Math.min(totalPages, p + 1))
                        }
                    >
                        <ChevronRight size={14} />
                    </button>
                    <button
                        type="button"
                        className="btn btn-secondary text-xs p-1.5"
                        disabled={zoom <= 0.5}
                        onClick={() =>
                            setZoom((z) => Math.max(0.5, Number((z - 0.25).toFixed(2))))
                        }
                    >
                        <ZoomOut size={14} />
                    </button>
                    <span className="text-xs text-gray-600 w-10 text-center">
                        {Math.round(zoom * 100)}%
                    </span>
                    <button
                        type="button"
                        className="btn btn-secondary text-xs p-1.5"
                        disabled={zoom >= 2}
                        onClick={() =>
                            setZoom((z) => Math.min(2, Number((z + 0.25).toFixed(2))))
                        }
                    >
                        <ZoomIn size={14} />
                    </button>
                </div>
            </div>

            {pdfError && (
                <p className="text-xs text-red-700 bg-red-50 border border-red-200 rounded px-3 py-2">
                    {pdfError}
                </p>
            )}
            {pdfLoading && (
                <p className="text-xs text-gray-500">Loading source PDF...</p>
            )}

            <div className="overflow-auto border rounded bg-gray-100 p-4 flex justify-center">
                <div
                    ref={stageRef}
                    onMouseDown={handleMouseDown}
                    onMouseMove={handleMouseMove}
                    onMouseUp={handleMouseUp}
                    onMouseLeave={handleMouseUp}
                    style={{
                        position: "relative",
                        width: `${displayW}px`,
                        height: `${displayH}px`,
                        background: "#ffffff",
                        boxShadow: "0 1px 4px rgba(16,24,40,0.12)",
                        cursor: onManualRectCreated ? "crosshair" : "default",
                        userSelect: "none",
                        flexShrink: 0,
                    }}
                >
                    {pdfDoc && (
                        <canvas
                            ref={canvasRef}
                            style={{
                                position: "absolute",
                                inset: 0,
                                width: "100%",
                                height: "100%",
                                pointerEvents: "none",
                            }}
                        />
                    )}
                    {pageSuggestions.map((s) => {
                        const loc = s.location;
                        const isSelected = selectedId === s.detectionId;
                        return (
                            <button
                                key={s.detectionId}
                                type="button"
                                title={`${s.label} (${s.suggestedFieldType}, ${Math.round((s.confidence ?? 0) * 100)}%)`}
                                onClick={(e) => {
                                    e.stopPropagation();
                                    onSelectSuggestion?.(s);
                                }}
                                style={{
                                    position: "absolute",
                                    left: `${loc.x0 * scale}px`,
                                    top: `${loc.y0 * scale}px`,
                                    width: `${Math.max(2, (loc.x1 - loc.x0) * scale)}px`,
                                    height: `${Math.max(2, (loc.y1 - loc.y0) * scale)}px`,
                                    border: isSelected
                                        ? "2px solid #2563eb"
                                        : "1.5px dashed #d97706",
                                    background: isSelected
                                        ? "rgba(37,99,235,0.18)"
                                        : "rgba(217,119,6,0.12)",
                                    fontSize: "10px",
                                    color: "#1e293b",
                                    overflow: "hidden",
                                    padding: "0 2px",
                                    textAlign: "left",
                                }}
                            >
                                {s.label}
                            </button>
                        );
                    })}

                    {pageConfigured.map((f) => {
                        const dm = f.documentMapping;
                        return (
                            <div
                                key={f.id}
                                title={`Configured: ${f.label} (${f.key})`}
                                style={{
                                    position: "absolute",
                                    left: `${dm.x0 * scale}px`,
                                    top: `${dm.y0 * scale}px`,
                                    width: `${Math.max(2, (dm.x1 - dm.x0) * scale)}px`,
                                    height: `${Math.max(2, (dm.y1 - dm.y0) * scale)}px`,
                                    border: "2px solid #16a34a",
                                    background: "rgba(22,163,74,0.15)",
                                    pointerEvents: "none",
                                    fontSize: "10px",
                                    color: "#14532d",
                                    padding: "0 2px",
                                    overflow: "hidden",
                                }}
                            >
                                {f.label}
                            </div>
                        );
                    })}

                    {drawing && (
                        <div
                            style={{
                                position: "absolute",
                                left: `${Math.min(drawing.x0, drawing.x1) * scale}px`,
                                top: `${Math.min(drawing.y0, drawing.y1) * scale}px`,
                                width: `${Math.abs(drawing.x1 - drawing.x0) * scale}px`,
                                height: `${Math.abs(drawing.y1 - drawing.y0) * scale}px`,
                                border: "2px solid #2563eb",
                                background: "rgba(37,99,235,0.12)",
                                pointerEvents: "none",
                            }}
                        />
                    )}
                </div>
            </div>
        </section>
    );
}

export default PdfCoordinatePanel;
