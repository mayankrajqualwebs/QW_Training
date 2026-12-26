import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "../hooks/useAuth";
import { AuthScreen } from "../features/authentication/components/AuthScreen";
import { SmartDocumentsPage } from "../pages/SmartDocumentsPage";
import { SmartDocumentCompletionPage } from "../pages/SmartDocumentCompletionPage";
import { TemplateLibraryPage } from "../pages/TemplateLibraryPage";
import { TemplateEditorPage } from "../pages/TemplateEditorPage";
import { ChangeReviewPage } from "../pages/ChangeReviewPage";
import { FinalizationExportPage } from "../pages/FinalizationExportPage";
import { StudioSidebar } from "../components/StudioSidebar";

function getBreadcrumb(pathname) {
    if (pathname.startsWith("/workspace/templates/") && pathname.endsWith("/edit")) {
        return "Templates / Template Editor";
    }
    if (pathname.startsWith("/workspace/templates")) {
        return "Workspace / Templates";
    }
    if (pathname.startsWith("/workspace/smart-documents/sessions/")) {
        return "Workspace / Artifact Workspace";
    }
    return "Workspace";
}

function StudioShell({ children }) {
    const { pathname } = useLocation();
    const breadcrumb = getBreadcrumb(pathname);

    return (
        <div className="min-h-screen flex bg-[var(--surface-page)] text-[var(--text-primary)]">
            <StudioSidebar />
            <div className="flex-1 min-w-0 flex flex-col min-h-screen">
                <header className="h-[var(--topbar-height)] shrink-0 flex items-center justify-between px-6 bg-[var(--surface-sidebar)] border-b border-[var(--border-color)]">
                    <div className="text-[12px] text-[var(--text-secondary)] truncate">
                        {breadcrumb}
                    </div>
                    <div className="text-[12px] text-[var(--text-secondary)]">
                        Document Completion Studio
                    </div>
                </header>
                <main className="flex-1 min-w-0 overflow-y-auto p-6">
                    {children}
                </main>
            </div>
        </div>
    );
}

export function AppRoutes() {
    const { user, loading } = useAuth();

    if (loading) {
        return <div className="p-8 text-slate-600">Loading studio...</div>;
    }

    if (!user) {
        return <AuthScreen />;
    }

    return (
        <StudioShell>
            <Routes>
                <Route
                    path="/"
                    element={<Navigate to="/workspace/smart-documents" replace />}
                />
                <Route
                    path="/workspace/smart-documents"
                    element={<SmartDocumentsPage />}
                />
                <Route
                    path="/workspace/templates"
                    element={<TemplateLibraryPage />}
                />
                <Route
                    path="/workspace/templates/:templateId/edit"
                    element={<TemplateEditorPage />}
                />
                <Route
                    path="/workspace/smart-documents/sessions/:sessionId"
                    element={<SmartDocumentCompletionPage />}
                />
                <Route
                    path="/workspace/smart-documents/sessions/:sessionId/review"
                    element={<ChangeReviewPage />}
                />
                <Route
                    path="/workspace/smart-documents/sessions/:sessionId/finalize"
                    element={<FinalizationExportPage />}
                />
                <Route
                    path="*"
                    element={<Navigate to="/workspace/smart-documents" replace />}
                />
            </Routes>
        </StudioShell>
    );
}
