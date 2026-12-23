import { useLocation, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { useWorkspace } from "../hooks/useWorkspace";
import { EmptyMessage } from "../components/EmptyMessage";
import { CompletionWorkspace } from "../features/smartDocuments/CompletionWorkspace";
import "../styles/smartDocuments.css";

export function SmartDocumentCompletionPage() {
    const { sessionId } = useParams();
    const location = useLocation();
    const navigate = useNavigate();
    const { projectId } = useWorkspace();

    const initialSession = location.state?.initialSession || null;
    const template = location.state?.template || null;

    if (!projectId) {
        return (
            <div className="sd-scope" style={{ maxWidth: "960px", margin: "2rem auto", padding: "0 1rem" }}>
                <section className="sd-panel">
                    <EmptyMessage message="Loading workspace..." />
                </section>
            </div>
        );
    }

    return (
        <div
            className="sd-scope"
            style={{
                maxWidth: "1080px",
                margin: "0 auto",
                padding: "1.5rem 1.25rem 3rem",
                minHeight: "100vh",
            }}
        >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "1rem" }}>
                <button
                    type="button"
                    className="sd-btn sd-btn-secondary sd-btn-sm"
                    onClick={() => navigate("/workspace/smart-documents")}
                >
                    <ArrowLeft size={14} />
                    Back to Templates
                </button>
            </div>

            <CompletionWorkspace
                projectId={projectId}
                sessionId={sessionId}
                initialSession={initialSession}
                template={template}
                onBackToTemplates={() => navigate("/workspace/smart-documents")}
            />
        </div>
    );
}

export default SmartDocumentCompletionPage;
