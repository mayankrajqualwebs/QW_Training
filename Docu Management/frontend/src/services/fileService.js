
import axios from "axios";
import { get, post, patch, remove } from "./request";

export function createFilesListLoader(fetcher, ttlMs = 5000) {
    const inFlight = new Map();
    const cache = new Map();
    const generations = new Map();
    let globalGeneration = 0;

    return {
        async list(projectId, { forceRefresh = false } = {}) {
            if (!projectId) return [];
            const key = String(projectId);

            if (!forceRefresh) {
                const cached = cache.get(key);
                if (cached && Date.now() - cached.timestamp < ttlMs) {
                    return cached.data;
                }
                if (inFlight.has(key)) {
                    return inFlight.get(key);
                }
            }

            const reqGlobalGen = globalGeneration;
            const reqKeyGen = generations.get(key) || 0;
            const promise = Promise.resolve(fetcher(projectId))
                .then((data) => {
                    if (
                        globalGeneration === reqGlobalGen &&
                        (generations.get(key) || 0) === reqKeyGen
                    ) {
                        cache.set(key, { data, timestamp: Date.now() });
                    }
                    return data;
                })
                .finally(() => {
                    if (inFlight.get(key) === promise) {
                        inFlight.delete(key);
                    }
                });

            inFlight.set(key, promise);
            return promise;
        },

        invalidate(projectId = null) {
            if (projectId) {
                const key = String(projectId);
                generations.set(key, (generations.get(key) || 0) + 1);
                cache.delete(key);
                inFlight.delete(key);
            } else {
                globalGeneration += 1;
                cache.clear();
                inFlight.clear();
            }
        },
    };
}

const filesListLoader = createFilesListLoader((projectId) =>
    get(`/projects/${projectId}/files`)
);

// File management services
export const fileService = {
    // Retrieve all files belonging to a project (deduplicated & short-TTL cached)
    list(projectId, options = {}) {
        return filesListLoader.list(projectId, options);
    },

    invalidateListCache(projectId = null) {
        filesListLoader.invalidate(projectId);
    },

    // Retrieve individual file metadata
    getById(fileId) {
        return get(`/files/${fileId}`);
    },

    // Initiate file upload and generate S3 presigned URL
    initiateUpload(projectId, file) {
        return post(`/projects/${projectId}/files`, {
            name: file.name,
            content_type: file.type || "application/octet-stream",
            size: file.size,
        });
    },

    // Upload file directly to AWS S3
    uploadToS3(uploadUrl, file, contentType) {
        return axios.put(uploadUrl, file, {
            headers: {
                "Content-Type": contentType,
            },
        });
    },

    // Verify that the file was uploaded successfully
    async verifyUpload(fileId) {
        const res = await post(`/files/${fileId}/verify`);
        filesListLoader.invalidate();
        return res;
    },

    // Generate a temporary S3 download URL
    getDownloadUrl(fileId) {
        return get(`/files/${fileId}/download`);
    },

    // Rename an uploaded file
    async rename(fileId, newName) {
        const res = await patch(`/files/${fileId}/rename`, {
            new_name: newName,
        });
        filesListLoader.invalidate();
        return res;
    },

    // Delete a file
    async delete(fileId) {
        const res = await remove(`/files/${fileId}`);
        filesListLoader.invalidate();
        return res;
    },

    // Get AI preprocessing status & progress
    getAiStatus(fileId) {
        return get(`/files/${fileId}/ai-status`);
    },

    // Retry failed AI preprocessing
    retryAiProcessing(fileId) {
        return post(`/files/${fileId}/retry-processing`);
    },

    // Fetch or generate full-document summary
    getSummary(fileId, forceRefresh = false) {
        return get(`/files/${fileId}/summary?force_refresh=${forceRefresh}`);
    },

    // Inspect PDF structure and optional font metadata
    inspectPdf(fileId, payload = {}) {
        return post(`/files/${fileId}/inspect`, payload);
    },

    // Replace text in an uploaded PDF and save as a new version
    async replacePdfText(fileId, payload) {
        const res = await post(`/files/${fileId}/edit/replace-text`, payload);
        filesListLoader.invalidate();
        return res;
    },
};
