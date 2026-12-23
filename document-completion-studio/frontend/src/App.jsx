import { BrowserRouter } from "react-router-dom";
import { AuthProvider } from "./context/AuthProvider";
import { WorkspaceProvider } from "./context/WorkspaceProvider";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { AppRoutes } from "./routes/AppRoutes";

export default function App() {
    return (
        <ErrorBoundary>
            <BrowserRouter>
                <AuthProvider>
                    <WorkspaceProvider>
                        <AppRoutes />
                    </WorkspaceProvider>
                </AuthProvider>
            </BrowserRouter>
        </ErrorBoundary>
    );
}
