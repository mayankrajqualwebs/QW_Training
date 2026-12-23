import { get, patch, post, remove } from "./request";

// Organization & membership services
export const organizationService = {
    list() {
        return get("/organizations");
    },

    bootstrap() {
        return post("/organizations/bootstrap", {});
    },

    create(data) {
        return post("/organizations", data);
    },

    listMembers(orgId) {
        return get(`/organizations/${orgId}/members`);
    },

    addMember(orgId, data) {
        return post(`/organizations/${orgId}/members`, data);
    },

    updateMemberRole(orgId, userId, data) {
        return patch(`/organizations/${orgId}/members/${userId}`, data);
    },

    removeMember(orgId, userId) {
        return remove(`/organizations/${orgId}/members/${userId}`);
    },

    transferOwnership(orgId, targetUserId) {
        return post(`/organizations/${orgId}/transfer-ownership`, {
            targetUserId,
        });
    },
};
