import { useCallback, useEffect, useState } from "react";
import { AuthContext } from "./AuthContext";
import { authService, getAccessToken, setAccessToken } from "../services";
import { errorMessage } from "../utils/error";

export function AuthProvider({ children }) {
    const [user, setUser] = useState(null);
    const [authMode, setAuthMode] = useState("login");
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    const restoreSession = useCallback(async () => {
        if (!getAccessToken()) {
            setUser(null);
            setLoading(false);
            return;
        }
        try {
            const me = await authService.me();
            setUser(me);
        } catch {
            setAccessToken(null);
            setUser(null);
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        void restoreSession();
    }, [restoreSession]);

    const login = useCallback(async (email, password) => {
        setError("");
        try {
            const res = await authService.login(email, password);
            if (res?.accessToken || res?.access_token) {
                setAccessToken(res.accessToken || res.access_token);
            }
            const me = await authService.me();
            setUser(me);
            return me;
        } catch (err) {
            const msg = errorMessage(err);
            setError(msg);
            throw err;
        }
    }, []);

    const register = useCallback(async (email, password) => {
        setError("");
        try {
            await authService.register(email, password);
            await authService.login(email, password);
            const me = await authService.me();
            setUser(me);
            return me;
        } catch (err) {
            const msg = errorMessage(err);
            setError(msg);
            throw err;
        }
    }, []);

    const logout = useCallback(async () => {
        try {
            await authService.logout();
        } catch {
            // ignore logout network errors
        } finally {
            setAccessToken(null);
            setUser(null);
        }
    }, []);

    return (
        <AuthContext.Provider
            value={{
                user,
                authMode,
                setAuthMode,
                loading,
                error,
                setError,
                login,
                register,
                logout,
                refreshUser: restoreSession,
            }}
        >
            {children}
        </AuthContext.Provider>
    );
}
