import { useCallback, useEffect, useState } from "react";
import { WorkspaceContext } from "./WorkspaceContext";
import { useAuth } from "../hooks/useAuth";
import { organizationService, projectService } from "../services";
import { errorMessage } from "../utils/error";

export function WorkspaceProvider({ children }) {
    const { user } = useAuth();
    const [organizations, setOrganizations] = useState([]);
    const [organizationId, setOrganizationId] = useState("");
    const [projects, setProjects] = useState([]);
    const [projectId, setProjectId] = useState("");
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");

    const refreshWorkspace = useCallback(async () => {
        if (!user?.id) {
            setOrganizations([]);
            setProjects([]);
            setOrganizationId("");
            setProjectId("");
            return;
        }
        setLoading(true);
        setError("");
        try {
            let orgs = await organizationService.list();
            if (!orgs || orgs.length === 0) {
                const bootstrapped = await organizationService.bootstrap();
                if (bootstrapped?.id) {
                    orgs = [bootstrapped];
                }
            }
            setOrganizations(orgs || []);
            setOrganizationId((current) =>
                (orgs || []).some((o) => o.id === current)
                    ? current
                    : orgs?.[0]?.id ?? ""
            );
        } catch (err) {
            setError(errorMessage(err));
        } finally {
            setLoading(false);
        }
    }, [user?.id]);

    useEffect(() => {
        void refreshWorkspace();
    }, [refreshWorkspace]);

    useEffect(() => {
        if (!organizationId) {
            setProjects([]);
            setProjectId("");
            return;
        }
        let cancelled = false;
        projectService
            .list(organizationId)
            .then((items) => {
                if (cancelled) return;
                setProjects(items);
                setProjectId((current) =>
                    items.some((p) => p.id === current) ? current : items[0]?.id ?? ""
                );
            })
            .catch((err) => {
                if (!cancelled) setError(errorMessage(err));
            });
        return () => {
            cancelled = true;
        };
    }, [organizationId]);

    const selectedOrganization =
        organizations.find((o) => o.id === organizationId) || null;
    const selectedProject = projects.find((p) => p.id === projectId) || null;

    return (
        <WorkspaceContext.Provider
            value={{
                organizations,
                organizationId,
                setOrganizationId,
                selectedOrganization,
                projects,
                projectId,
                setProjectId,
                selectedProject,
                loading,
                error,
                refreshWorkspace,
            }}
        >
            {children}
        </WorkspaceContext.Provider>
    );
}
