import { NavLink, useNavigate } from "react-router-dom";
import { FileText, LayoutGrid, Clock, Settings, Plus, LogOut } from "lucide-react";
import { useAuth } from "../hooks/useAuth";

export function StudioSidebar() {
    const { user, logout } = useAuth();
    const navigate = useNavigate();

    const initials = (user?.email || "U").slice(0, 2).toUpperCase();

    const navItemClass = ({ isActive }) =>
        `flex items-center gap-2.5 px-2.5 py-1.5 rounded-[var(--radius-md)] text-[13px] transition-colors ${
            isActive
                ? "bg-[var(--surface-muted)] text-[var(--text-primary)] font-medium"
                : "text-[var(--text-secondary)] hover:bg-[var(--surface-muted)] hover:text-[var(--text-primary)]"
        }`;

    return (
        <aside className="w-[var(--sidebar-width)] shrink-0 bg-[var(--surface-sidebar)] border-r border-[var(--border-color)] flex flex-col min-h-screen select-none">
            {/* Brand mark */}
            <div className="px-3.5 pt-3.5 pb-3 flex items-center gap-2.5">
                <div className="w-7 h-7 rounded-[var(--radius-md)] bg-[var(--accent-primary)] text-white flex items-center justify-center shrink-0">
                    <FileText size={15} strokeWidth={1.75} />
                </div>
                <div className="min-w-0 leading-tight">
                    <div className="text-[13px] font-semibold text-[var(--text-primary)] truncate">
                        Document Studio
                    </div>
                    <div className="text-[11px] text-[var(--text-secondary)] truncate">
                        Completion Workspace
                    </div>
                </div>
            </div>

            {/* Primary CTA */}
            <div className="px-3 pb-3">
                <button
                    type="button"
                    onClick={() => navigate("/workspace/templates")}
                    className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-[var(--radius-md)] bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-white text-[13px] font-medium transition-colors"
                >
                    <Plus size={15} strokeWidth={1.75} />
                    <span>New artifact</span>
                </button>
            </div>

            {/* Navigation */}
            <nav className="px-2.5 space-y-0.5" aria-label="Workspace navigation">
                <NavLink to="/workspace/smart-documents" end className={navItemClass}>
                    <FileText size={15} strokeWidth={1.5} />
                    <span>Workspace</span>
                </NavLink>
                <NavLink to="/workspace/templates" className={navItemClass}>
                    <LayoutGrid size={15} strokeWidth={1.5} />
                    <span>Templates</span>
                </NavLink>
                <div
                    className="flex items-center gap-2.5 px-2.5 py-1.5 rounded-[var(--radius-md)] text-[13px] text-[var(--text-muted)] cursor-not-allowed"
                    title="Coming in a later phase"
                >
                    <Clock size={15} strokeWidth={1.5} />
                    <span>History</span>
                </div>
                <div
                    className="flex items-center gap-2.5 px-2.5 py-1.5 rounded-[var(--radius-md)] text-[13px] text-[var(--text-muted)] cursor-not-allowed"
                    title="Coming in a later phase"
                >
                    <Settings size={15} strokeWidth={1.5} />
                    <span>Settings</span>
                </div>
            </nav>

            {/* Recent documents */}
            <div className="mt-5 px-3.5 flex-1 overflow-y-auto">
                <div className="text-[11px] font-medium text-[var(--text-muted)] mb-2">
                    Recent documents
                </div>
                <div className="text-[12px] text-[var(--text-muted)]">
                    Open a document from Workspace to resume.
                </div>
            </div>

            {/* Bottom user profile */}
            <div className="p-3 border-t border-[var(--border-color)] flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                    <div className="w-7 h-7 rounded-full bg-[var(--surface-muted)] border border-[var(--border-color)] text-[11px] font-medium text-[var(--text-primary)] flex items-center justify-center shrink-0">
                        {initials}
                    </div>
                    <div className="min-w-0">
                        <div className="text-[12px] font-medium text-[var(--text-primary)] truncate">
                            {user?.email || "Studio User"}
                        </div>
                        <div className="text-[11px] text-[var(--text-secondary)] truncate">
                            {user?.platformRole || "USER"}
                        </div>
                    </div>
                </div>
                <button
                    type="button"
                    onClick={logout}
                    title="Sign out"
                    aria-label="Sign out"
                    className="p-1.5 rounded-[var(--radius-sm)] text-[var(--text-secondary)] hover:bg-[var(--surface-muted)] hover:text-[var(--text-primary)] transition-colors"
                >
                    <LogOut size={14} strokeWidth={1.5} />
                </button>
            </div>
        </aside>
    );
}
