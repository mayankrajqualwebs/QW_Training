
import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw, FileText, Download, Pencil } from "lucide-react";
import { useWorkspace } from "../hooks/useWorkspace";
import { fileService } from "../services";
import { errorMessage } from "../utils/error";
import { EmptyMessage } from "../components/EmptyMessage";
import { FileUpload } from "../features/files/components/FileUpload";
import { PDFEditModal } from "../features/files/components/PDFEditModal";
import { AIAssistantPanel } from "../components/AIAssistantModal";
import { DocumentPreviewer } from "../components/DocumentPreviewer";


export function FilesPage() {
    const { projectId, selectedProject } = useWorkspace();

    const [files, setFiles] = useState([]);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");

    const [renamingFile, setRenamingFile] = useState(null);
    const [newFileName, setNewFileName] = useState("");
    const [renameLoading, setRenameLoading] = useState(false);

    const [deletingFile, setDeletingFile] = useState(null);
    const [deleteLoading, setDeleteLoading] = useState(false);

    const [searchQuery, setSearchQuery] = useState("");

    const [statusFilter, setStatusFilter] = useState("ALL");

    const [preview, setPreview] = useState(null);
    const [editingPdfFile, setEditingPdfFile] = useState(null);
    const activeProjectRef = useRef(projectId);
    const listRequestIdRef = useRef(0);
    const isMountedRef = useRef(true);

    useEffect(() => {
        isMountedRef.current = true;
        activeProjectRef.current = projectId;
        listRequestIdRef.current += 1;
        return () => {
            isMountedRef.current = false;
        };
    }, [projectId]);

    const loadFiles = useCallback(
        async (forceRefresh = false) => {
            if (!projectId) {
                setFiles([]);
                return;
            }

            const reqProjectId = projectId;
            const reqId = ++listRequestIdRef.current;
            setLoading(true);
            setError("");

            try {
                const data = await fileService.list(reqProjectId, { forceRefresh });
                if (
                    !isMountedRef.current ||
                    activeProjectRef.current !== reqProjectId ||
                    listRequestIdRef.current !== reqId
                ) {
                    return;
                }
                setFiles(data);
            } catch (e) {
                if (
                    !isMountedRef.current ||
                    activeProjectRef.current !== reqProjectId ||
                    listRequestIdRef.current !== reqId
                ) {
                    return;
                }
                setError(errorMessage(e));
            } finally {
                if (
                    isMountedRef.current &&
                    activeProjectRef.current === reqProjectId &&
                    listRequestIdRef.current === reqId
                ) {
                    setLoading(false);
                }
            }
        },
        [projectId]
    );

    useEffect(() => {
        void loadFiles(false);
    }, [loadFiles]);

    const formatSize = (bytes) => {
        if (bytes < 1024) return `${bytes} B`;
        if (bytes < 1024 * 1024)
            return `${(bytes / 1024).toFixed(2)} KB`;
        return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
    };

    const filteredFiles = files.filter((file) => {
        const matchesSearch = file.name
            .toLowerCase()
            .includes(searchQuery.toLowerCase());

        const matchesStatus =
            statusFilter === "ALL" || file.status === statusFilter;

        return matchesSearch && matchesStatus;
    });

    const downloadFile = async (file) => {
        try {
            setError("");

            const data = await fileService.getDownloadUrl(file.id);

            window.open(
                data.download_url,
                "_blank",
                "noopener,noreferrer"
            );
        } catch (error) {
            setError(errorMessage(error));
        }
    };

    const handleRename = async () => {
        if (!renamingFile || !newFileName.trim()) return;

        try {
            setRenameLoading(true);
            setError("");

            await fileService.rename(
                renamingFile.id,
                newFileName.trim()
            );

            setRenamingFile(null);
            setNewFileName("");

            await loadFiles();
        } catch (error) {
            setError(errorMessage(error));
        } finally {
            setRenameLoading(false);
        }
    };

    const handleDelete = async () => {
        if (!deletingFile) return;

        try {
            setDeleteLoading(true);
            setError("");

            await fileService.delete(deletingFile.id);

            setDeletingFile(null);

            await loadFiles();
        } catch (error) {
            setError(errorMessage(error));
        } finally {
            setDeleteLoading(false);
        }
    };

    const handlePreview = async (file) => {
        setPreview({
            file,
            url: "",
            loading: true,
            error: "",
        });

        try {
            const data = await fileService.getDownloadUrl(file.id);

            setPreview({
                file,
                url: data.download_url,
                loading: false,
                error: "",
            });
        } catch (error) {
            setPreview({
                file,
                url: "",
                loading: false,
                error: errorMessage(error),
            });
        }
    };

    if (preview) {
        return (
            <div
                style={{
                    position: "fixed",
                    inset: 0,
                    zIndex: 100,
                    background: "#ffffff",
                    display: "flex",
                    flexDirection: "column",
                    padding: "16px",
                    boxSizing: "border-box",
                    overflow: "hidden",
                }}
            >
                <div className="document-preview-header" style={{ marginBottom: "12px" }}>
                    <div>
                        <h3>{preview.file.name}</h3>
                        <p className="text-muted">
                            Document Preview &amp; AI Assistant
                        </p>
                    </div>

                    <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                        {preview.file.contentType === "application/pdf" &&
                            preview.file.status === "UPLOADED" && (
                                <button
                                    className="primary-button compact"
                                    onClick={() => setEditingPdfFile(preview.file)}
                                >
                                    <Pencil size={14} />
                                    Edit PDF
                                </button>
                            )}
                        <button
                            className="secondary-button compact"
                            onClick={() => setPreview(null)}
                        >
                            Back to Documents
                        </button>
                    </div>
                </div>

                <div className="document-preview-split">
                    <div className="document-preview-ai-pane">
                        <AIAssistantPanel
                            projectId={projectId}
                            documentId={preview.file.id}
                            documentName={preview.file.name}
                            onDocumentUpdated={async () => {
                                await loadFiles(true);
                                await handlePreview(preview.file);
                            }}
                        />
                    </div>

                    <div className="document-preview-body">
                        {preview.loading ? (
                            <div className="document-preview-status">
                                <p>Preparing document preview...</p>
                            </div>
                        ) : preview.error ? (
                            <div className="document-preview-status">
                                <div className="alert alert-error">
                                    {preview.error}
                                </div>
                            </div>
                        ) : preview.url ? (
                            preview.file.contentType === "application/pdf" ||
                            preview.file.contentType ===
                                "application/vnd.openxmlformats-officedocument.wordprocessingml.document" ||
                            preview.file.name?.toLowerCase().endsWith(".pdf") ||
                            preview.file.name?.toLowerCase().endsWith(".docx") ? (
                                <DocumentPreviewer
                                    key={preview.url}
                                    url={preview.url}
                                    fileName={preview.file.name}
                                    contentType={preview.file.contentType}
                                    onDownload={() => downloadFile(preview.file)}
                                    height="100%"
                                    className="w-full h-full"
                                />
                            ) : preview.file.contentType?.startsWith("image/") ? (
                                <div className="document-preview-status">
                                    <img
                                        src={preview.url}
                                        alt={preview.file.name}
                                        className="document-preview-image"
                                    />
                                </div>
                            ) : (
                                <div className="document-preview-unsupported">
                                    <FileText size={36} />
                                    <h4>Preview not available</h4>
                                    <p>
                                        This file type cannot be previewed directly
                                        in the application.
                                    </p>
                                    <button
                                        className="primary-button"
                                        onClick={() => downloadFile(preview.file)}
                                    >
                                        <Download size={14} />
                                        Download File
                                    </button>
                                </div>
                            )
                        ) : null}
                    </div>
                </div>

                {editingPdfFile && (
                    <PDFEditModal
                        file={editingPdfFile}
                        onClose={() => setEditingPdfFile(null)}
                        onEditSuccess={async () => {
                            await loadFiles(true);
                            await handlePreview(preview.file);
                        }}
                    />
                )}
            </div>
        );
    }

    return (
        <section className="panel">
            <div className="panel-heading">
                {projectId && (
                    <FileUpload
                        projectId={projectId}
                        onUploadComplete={() => loadFiles(true)}
                    />
                )}
            </div>

            <div className="filter-bar">
                <input
                    type="text"
                    className="search-input"
                    placeholder="Search files by name..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                />

                <div className="filter-buttons">
                    {["ALL", "UPLOADED", "PENDING"].map((status) => (
                        <button
                            key={status}
                            className={
                                statusFilter === status
                                    ? "primary-button compact"
                                    : "secondary-button compact"
                            }
                            onClick={() => setStatusFilter(status)}
                        >
                            {status === "ALL" ? "All Files" : status}
                        </button>
                    ))}
                </div>
            </div>

            {renamingFile && (
                <div className="modal-overlay">
                    <div className="modal">
                        <h3>Rename File</h3>

                        <input
                            type="text"
                            value={newFileName}
                            onChange={(e) => setNewFileName(e.target.value)}
                            placeholder="Enter new file name"
                        />

                        <div className="modal-actions">
                            <button
                                className="secondary-button"
                                onClick={() => {
                                    setRenamingFile(null);
                                    setNewFileName("");
                                }}
                                disabled={renameLoading}
                            >
                                Cancel
                            </button>

                            <button
                                className="primary-button"
                                onClick={handleRename}
                                disabled={renameLoading || !newFileName.trim()}
                            >
                                {renameLoading ? "Renaming..." : "Save Changes"}
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {deletingFile && (
                <div className="modal-overlay">
                    <div className="modal">
                        <h3>Delete File</h3>

                        <p>
                            Are you sure you want to delete{" "}
                            <strong>{deletingFile.name}</strong>?
                        </p>

                        <p>
                            This action permanently removes the file from storage.
                        </p>

                        <div className="modal-actions">
                            <button
                                className="secondary-button"
                                onClick={() => setDeletingFile(null)}
                                disabled={deleteLoading}
                            >
                                Cancel
                            </button>

                            <button
                                className="primary-button"
                                onClick={handleDelete}
                                disabled={deleteLoading}
                            >
                                {deleteLoading ? "Deleting..." : "Delete File"}
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {!projectId ? (
                <EmptyMessage message="Select a project to manage its files." />
            ) : (
                <>
                    {error && (
                        <div className="alert alert-error">
                            {error}
                        </div>
                    )}

                    {loading ? (
                        <p>Loading files...</p>
                    ) : filteredFiles.length === 0 ? (
                        <EmptyMessage
                            message={
                                searchQuery
                                    ? "No files match your search."
                                    : "No files uploaded to this project yet."
                            }
                        />
                    ) : (
                        <div className="table-wrap">
                            <table>
                                <thead>
                                    <tr>
                                        <th>File Name</th>
                                        <th>Type</th>
                                        <th>Size</th>
                                        <th>Status</th>
                                        <th>Uploaded</th>
                                        <th>Actions</th>
                                    </tr>
                                </thead>

                                <tbody>
                                    {filteredFiles.map((file) => (
                                        <tr key={file.id}>
                                            <td>
                                                <strong>
                                                    <FileText
                                                        size={14}
                                                        style={{
                                                            verticalAlign: "middle",
                                                            marginRight: 6,
                                                        }}
                                                    />
                                                    {file.name}
                                                </strong>
                                            </td>

                                            <td>{file.contentType}</td>
                                            <td>{formatSize(Number(file.size))}</td>
                                            <td>
                                                <span className="badge badge-active">
                                                    {file.status}
                                                </span>
                                            </td>
                                            <td>
                                                {new Date(
                                                    file.createdAt
                                                ).toLocaleDateString()}
                                            </td>
                                            <td>
                                                <div className="action-buttons">
                                                    <button
                                                        className="secondary-button compact"
                                                        onClick={() => handlePreview(file)}
                                                        disabled={file.status !== "UPLOADED"}
                                                    >
                                                        Preview
                                                    </button>
                                                    <button
                                                        className="secondary-button compact"
                                                        onClick={() => downloadFile(file)}
                                                        disabled={file.status !== "UPLOADED"}
                                                    >
                                                        <Download size={8} />
                                                        Download
                                                    </button>

                                                    <button
                                                        className="secondary-button compact"
                                                        onClick={() => {
                                                            setRenamingFile(file);
                                                            setNewFileName(file.name);
                                                        }}
                                                        disabled={file.status !== "UPLOADED"}
                                                    >
                                                        Rename
                                                    </button>

                                                    <button
                                                        className="secondary-button compact"
                                                        onClick={() => setDeletingFile(file)}
                                                        disabled={file.status !== "UPLOADED"}
                                                    >
                                                        Delete
                                                    </button>
                                                </div>
                                            </td>

                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </>
            )}
        </section>
    );
}

export default FilesPage;
