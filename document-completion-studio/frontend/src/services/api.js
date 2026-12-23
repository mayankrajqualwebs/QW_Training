import axios from "axios";

const ACCESS_TOKEN_KEY = "dcs_access_token";
const REFRESH_TOKEN_KEY = "dcs_refresh_token";

export const API_BASE_URL =
    import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

export const authApi = axios.create({
    baseURL: API_BASE_URL,
});

export const api = axios.create({
    baseURL: API_BASE_URL,
    withCredentials: true,
});

export function getAccessToken() {
    return localStorage.getItem(ACCESS_TOKEN_KEY);
}

export function getRefreshToken() {
    return localStorage.getItem(REFRESH_TOKEN_KEY);
}

export function setAccessToken(token) {
    if (token) {
        localStorage.setItem(ACCESS_TOKEN_KEY, token);
    } else {
        localStorage.removeItem(ACCESS_TOKEN_KEY);
    }
}

export function saveTokens(accessToken, refreshToken) {
    if (accessToken) {
        localStorage.setItem(ACCESS_TOKEN_KEY, accessToken);
    }
    if (refreshToken) {
        localStorage.setItem(REFRESH_TOKEN_KEY, refreshToken);
    }
}

export function clearTokens() {
    localStorage.removeItem(ACCESS_TOKEN_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
}

api.interceptors.request.use((config) => {
    const token = getAccessToken();
    if (token) {
        config.headers = config.headers || {};
        config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
});

api.interceptors.response.use(
    (response) => response,
    async (error) => {
        const originalRequest = error.config;
        if (
            error.response?.status === 401 &&
            originalRequest &&
            !originalRequest._retry &&
            getRefreshToken()
        ) {
            originalRequest._retry = true;
            try {
                const res = await authApi.post("/auth/refresh", {
                    refresh_token: getRefreshToken(),
                });
                saveTokens(res.data.access_token, res.data.refresh_token);
                originalRequest.headers = originalRequest.headers || {};
                originalRequest.headers.Authorization = `Bearer ${res.data.access_token}`;
                return api(originalRequest);
            } catch (refreshError) {
                clearTokens();
                return Promise.reject(refreshError);
            }
        }
        return Promise.reject(error);
    }
);
