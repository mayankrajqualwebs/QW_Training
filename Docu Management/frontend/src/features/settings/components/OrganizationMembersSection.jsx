import { useCallback, useEffect, useRef, useState } from "react";
import { Crown, RefreshCw, Trash2, UserPlus, Users } from "lucide-react";
import { Alert } from "../../../components/Alert";
import { EmptyMessage } from "../../../components/EmptyMessage";
import { Modal } from "../../../components/Modal";
import { useAuth } from "../../../hooks/useAuth";
import { useWorkspace } from "../../../hooks/useWorkspace";
import { organizationService, errorMessage } from "../../../services";

export function OrganizationMembersSection() {
    const { user } = useAuth();
    const { selectedOrganization, refreshWorkspace } = useWorkspace();

    const orgId = selectedOrganization?.id || "";
    const callerRole = selectedOrganization?.role || "";
    const isOwner = callerRole === "OWNER";
    const isAdmin = callerRole === "ADMIN";
    const canManage = isOwner || isAdmin;

    const [members, setMembers] = useState([]);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");
    const [success, setSuccess] = useState("");

    const [addEmail, setAddEmail] = useState("");
    const [addRole, setAddRole] = useState("DEVELOPER");
    const [adding, setAdding] = useState(false);

    const [pendingRoleChange, setPendingRoleChange] = useState(null); // { member, newRole }
    const [updatingUserId, setUpdatingUserId] = useState(null);

    const [pendingRemove, setPendingRemove] = useState(null);
    const [removing, setRemoving] = useState(false);

    const [pendingTransfer, setPendingTransfer] = useState(null);
    const [transferring, setTransferring] = useState(false);

    const activeOrgRef = useRef(orgId);
    const reqSeqRef = useRef(0);
    const isMountedRef = useRef(true);

    useEffect(() => {
        isMountedRef.current = true;
        return () => {
            isMountedRef.current = false;
        };
    }, []);

    const loadMembers = useCallback(async () => {
        if (!orgId || !canManage) {
            setMembers([]);
            return;
        }

        const reqOrgId = orgId;
        const seq = ++reqSeqRef.current;
        setLoading(true);
        setError("");

        try {
            const list = await organizationService.listMembers(reqOrgId);
            if (
                !isMountedRef.current ||
                activeOrgRef.current !== reqOrgId ||
                reqSeqRef.current !== seq
            ) {
                return;
            }
            setMembers(Array.isArray(list) ? list : []);
        } catch (err) {
            if (
                !isMountedRef.current ||
                activeOrgRef.current !== reqOrgId ||
                reqSeqRef.current !== seq
            ) {
                return;
            }
            setError(errorMessage(err, "Failed to load organization members"));
        } finally {
            if (
                isMountedRef.current &&
                activeOrgRef.current === reqOrgId &&
                reqSeqRef.current === seq
            ) {
                setLoading(false);
            }
        }
    }, [orgId, canManage]);

    useEffect(() => {
        activeOrgRef.current = orgId;
        reqSeqRef.current += 1;
        setAddEmail("");
        setAddRole("DEVELOPER");
        setPendingRoleChange(null);
        setPendingRemove(null);
        setPendingTransfer(null);
        setError("");
        setSuccess("");
        loadMembers();
    }, [orgId, canManage, loadMembers]);

    if (!orgId || !canManage) {
        return null;
    }

    const addableRoles = isOwner
        ? ["ADMIN", "DEVELOPER", "VIEWER"]
        : ["DEVELOPER", "VIEWER"];

    const editableRoles = isOwner
        ? ["ADMIN", "DEVELOPER", "VIEWER"]
        : ["DEVELOPER", "VIEWER"];

    const handleAddMember = async (e) => {
        e.preventDefault();
        const trimmed = addEmail.trim();
        if (!trimmed || adding) return;

        setAdding(true);
        setError("");
        setSuccess("");
        try {
            const created = await organizationService.addMember(orgId, {
                email: trimmed,
                role: addRole,
            });
            setAddEmail("");
            setSuccess(`Added ${created.email} as ${created.role}.`);
            await loadMembers();
        } catch (err) {
            setError(errorMessage(err, "Failed to add member"));
        } finally {
            if (isMountedRef.current) setAdding(false);
        }
    };

    const executeRoleChange = async (member, newRole) => {
        if (!member || updatingUserId) return;
        setUpdatingUserId(member.userId);
        setError("");
        setSuccess("");
        try {
            const updated = await organizationService.updateMemberRole(
                orgId,
                member.userId,
                { role: newRole }
            );
            setPendingRoleChange(null);
            setSuccess(`Updated ${updated.email} to ${updated.role}.`);
            await loadMembers();
        } catch (err) {
            setPendingRoleChange(null);
            setError(errorMessage(err, "Failed to update member role"));
        } finally {
            if (isMountedRef.current) setUpdatingUserId(null);
        }
    };

    const handleRoleSelect = (member, newRole) => {
        if (newRole === member.role || updatingUserId) return;
        if (newRole === "ADMIN" || member.role === "ADMIN") {
            setPendingRoleChange({ member, newRole });
        } else {
            void executeRoleChange(member, newRole);
        }
    };

    const handleConfirmRemove = async () => {
        if (!pendingRemove || removing) return;
        setRemoving(true);
        setError("");
        setSuccess("");
        try {
            await organizationService.removeMember(orgId, pendingRemove.userId);
            const removedEmail = pendingRemove.email;
            setPendingRemove(null);
            setSuccess(`Removed ${removedEmail} from the organization.`);
            await loadMembers();
        } catch (err) {
            setPendingRemove(null);
            setError(errorMessage(err, "Failed to remove member"));
        } finally {
            if (isMountedRef.current) setRemoving(false);
        }
    };

    const handleConfirmTransfer = async () => {
        if (!pendingTransfer || transferring) return;
        setTransferring(true);
        setError("");
        setSuccess("");
        try {
            const newOwner = await organizationService.transferOwnership(
                orgId,
                pendingTransfer.userId
            );
            setPendingTransfer(null);
            setSuccess(
                `Ownership transferred to ${newOwner.email}. Your role is now ADMIN.`
            );
            await Promise.all([refreshWorkspace(), loadMembers()]);
        } catch (err) {
            setPendingTransfer(null);
            setError(errorMessage(err, "Failed to transfer ownership"));
        } finally {
            if (isMountedRef.current) setTransferring(false);
        }
    };

    return (
        <section className="settings-card" style={{ gridColumn: "1 / -1" }}>
            <div className="flex items-center justify-between flex-wrap gap-2 mb-3">
                <h3 style={{ margin: 0 }}>
                    <Users size={18} /> Organization Members
                </h3>
                <button
                    type="button"
                    className="secondary-button"
                    disabled={loading}
                    onClick={loadMembers}
                >
                    <RefreshCw size={14} /> Refresh
                </button>
            </div>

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

            <form
                onSubmit={handleAddMember}
                className="flex items-center gap-2 flex-wrap my-3"
            >
                <input
                    type="email"
                    className="input flex-1 min-w-[220px]"
                    placeholder="Registered user email..."
                    value={addEmail}
                    disabled={adding}
                    onChange={(e) => setAddEmail(e.target.value)}
                    required
                />
                <select
                    className="input"
                    value={addRole}
                    disabled={adding}
                    onChange={(e) => setAddRole(e.target.value)}
                >
                    {addableRoles.map((r) => (
                        <option key={r} value={r}>
                            {r}
                        </option>
                    ))}
                </select>
                <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={adding || !addEmail.trim()}
                >
                    <UserPlus size={14} />
                    {adding ? "Adding..." : "Add Member"}
                </button>
            </form>

            {loading ? (
                <p className="muted-text">Loading organization members...</p>
            ) : members.length === 0 ? (
                <EmptyMessage message="No members found in this organization." />
            ) : (
                <div className="space-y-2">
                    {members.map((member) => {
                        const isSelf = member.userId === user?.id;
                        const targetIsProtectedForAdmin =
                            isAdmin &&
                            (member.role === "OWNER" || member.role === "ADMIN");
                        const canEditMember =
                            !isSelf &&
                            member.role !== "OWNER" &&
                            !targetIsProtectedForAdmin;
                        const isUpdating = updatingUserId === member.userId;

                        return (
                            <div
                                key={member.userId}
                                className="border rounded p-3 flex flex-col md:flex-row md:items-center justify-between gap-2 bg-white"
                            >
                                <div>
                                    <div className="flex items-center gap-2 flex-wrap">
                                        <strong className="text-sm">
                                            {member.email}
                                        </strong>
                                        <span className="badge">{member.role}</span>
                                        {isSelf && (
                                            <span className="text-xs text-gray-500">
                                                (You)
                                            </span>
                                        )}
                                    </div>
                                    <div className="text-xs text-gray-500 mt-0.5">
                                        Joined{" "}
                                        {member.createdAt
                                            ? new Date(
                                                  member.createdAt
                                              ).toLocaleDateString()
                                            : "—"}
                                    </div>
                                </div>

                                <div className="flex items-center gap-2 flex-wrap">
                                    {canEditMember && (
                                        <>
                                            <select
                                                className="input text-xs"
                                                value={member.role}
                                                disabled={isUpdating || removing || transferring}
                                                onChange={(e) =>
                                                    handleRoleSelect(
                                                        member,
                                                        e.target.value
                                                    )
                                                }
                                            >
                                                {editableRoles.map((r) => (
                                                    <option key={r} value={r}>
                                                        {r}
                                                    </option>
                                                ))}
                                            </select>

                                            {isOwner && (
                                                <button
                                                    type="button"
                                                    className="btn btn-secondary text-xs"
                                                    disabled={
                                                        isUpdating ||
                                                        removing ||
                                                        transferring
                                                    }
                                                    onClick={() =>
                                                        setPendingTransfer(member)
                                                    }
                                                >
                                                    <Crown size={13} />
                                                    Transfer Ownership
                                                </button>
                                            )}

                                            <button
                                                type="button"
                                                className="btn btn-secondary text-xs text-red-700"
                                                disabled={
                                                    isUpdating ||
                                                    removing ||
                                                    transferring
                                                }
                                                onClick={() =>
                                                    setPendingRemove(member)
                                                }
                                            >
                                                <Trash2 size={13} />
                                                Remove
                                            </button>
                                        </>
                                    )}
                                </div>
                            </div>
                        );
                    })}
                </div>
            )}

            {pendingRoleChange && (
                <Modal
                    title="Confirm Role Change"
                    onClose={() =>
                        updatingUserId ? null : setPendingRoleChange(null)
                    }
                >
                    <div className="space-y-4">
                        <p className="text-sm text-gray-700">
                            Change <strong>{pendingRoleChange.member.email}</strong>{" "}
                            from <strong>{pendingRoleChange.member.role}</strong> to{" "}
                            <strong>{pendingRoleChange.newRole}</strong>?
                        </p>
                        <div className="flex items-center justify-end gap-2">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={Boolean(updatingUserId)}
                                onClick={() => setPendingRoleChange(null)}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={Boolean(updatingUserId)}
                                onClick={() =>
                                    executeRoleChange(
                                        pendingRoleChange.member,
                                        pendingRoleChange.newRole
                                    )
                                }
                            >
                                {updatingUserId ? "Updating..." : "Confirm"}
                            </button>
                        </div>
                    </div>
                </Modal>
            )}

            {pendingRemove && (
                <Modal
                    title="Remove Organization Member"
                    onClose={() => (removing ? null : setPendingRemove(null))}
                >
                    <div className="space-y-4">
                        <p className="text-sm text-gray-700">
                            Remove <strong>{pendingRemove.email}</strong> from{" "}
                            <strong>{selectedOrganization?.name}</strong>? They will
                            immediately lose access to this organization&apos;s projects
                            and documents.
                        </p>
                        <div className="flex items-center justify-end gap-2">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={removing}
                                onClick={() => setPendingRemove(null)}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={removing}
                                onClick={handleConfirmRemove}
                            >
                                {removing ? "Removing..." : "Confirm Remove"}
                            </button>
                        </div>
                    </div>
                </Modal>
            )}

            {pendingTransfer && (
                <Modal
                    title="Confirm Ownership Transfer"
                    onClose={() =>
                        transferring ? null : setPendingTransfer(null)
                    }
                >
                    <div className="space-y-4">
                        <p className="text-sm text-gray-700">
                            Transfer organization ownership to{" "}
                            <strong>{pendingTransfer.email}</strong>?
                        </p>
                        <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded p-2.5">
                            Warning: <strong>{pendingTransfer.email}</strong> will
                            become the <strong>OWNER</strong> and your role will be
                            demoted to <strong>ADMIN</strong>. You will no longer be
                            able to manage admins or transfer ownership.
                        </p>
                        <div className="flex items-center justify-end gap-2">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={transferring}
                                onClick={() => setPendingTransfer(null)}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={transferring}
                                onClick={handleConfirmTransfer}
                            >
                                {transferring
                                    ? "Transferring..."
                                    : "Confirm Transfer"}
                            </button>
                        </div>
                    </div>
                </Modal>
            )}
        </section>
    );
}

export default OrganizationMembersSection;
