import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "../hooks/useAuth";
import { useWorkspace } from "../hooks/useWorkspace";
import { AuthScreen } from "../features/authentication/components/AuthScreen";
import { SmartDocumentsPage } from "../pages/SmartDocumentsPage";
import { SmartDocumentCompletionPage } from "../pages/SmartDocumentCompletionPage";

function StudioShell({ children }) {
    const { user, logout } = useAuth();
    const {
        organizations,
        organizationId,
        setOrganizationId,
        projects,
        projectId,
        setProjectId,
    } = useWorkspace();

    return (
        <div className="min-h-screen flex flex-col bg-slate-50">
            <header className="flex items-center justify-between px-5 py-3 bg-white border-b border-slate-200">
                <div className="flex items-center gap-4">
                    <strong className="text-slate-900">
                        Document Completion Studio
                    </strong>
                    {organizations.length > 0 && (
                        <select
                            className="text-sm border border-slate-300 rounded px-2 py-1"
                            value={organizationId}
                            onChange={(e) => setOrganizationId(e.target.value)}
                        >
                            {organizations.map((o) => (
                                <option key={o.id} value={o.id}>
                                    {o.name}
                                </option>
                            ))}
                        </select>
                    )}
                    {projects.length > 0 && (
                        <select
                            className="text-sm border border-slate-300 rounded px-2 py-1"
                            value={projectId}
                            onChange={(e) => setProjectId(e.target.value)}
                        >
                            {projects.map((p) => (
                                <option key={p.id} value={p.id}>
                                    {p.name}
                                </option>
                            ))}
                        </select>
                    )}
                </div>
                <div className="flex items-center gap-3 text-sm">
                    <span className="text-slate-600">{user?.email}</span>
                    <button
                        type="button"
                        onClick={logout}
                        className="px-3 py-1 rounded border border-slate-300 hover:bg-slate-100"
                    >
                        Sign out
                    </button>
                </div>
            </header>
            <main className="flex-1 p-5">{children}</main>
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
                    path="/workspace/smart-documents/sessions/:sessionId"
                    element={<SmartDocumentCompletionPage />}
                />
                <Route
                    path="*"
                    element={<Navigate to="/workspace/smart-documents" replace />}
                />
            </Routes>
        </StudioShell>
    );
}
