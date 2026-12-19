
import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

export function Topbar({
    section = "Platform",
    page,
    onRefresh,
    refreshing = false,
    refreshMessage = "",
    refreshError = "",
}) {
    const [showFeedback, setShowFeedback] = useState(false);

    useEffect(() => {
        if (!showFeedback) return;
        const timer = window.setTimeout(() => {
            setShowFeedback(false);
        }, 2000);
        return () => window.clearTimeout(timer);
    }, [showFeedback, refreshMessage, refreshError]);

    const handleGlobalRefresh = () => {
        setShowFeedback(true);
        if (onRefresh) {
            onRefresh();
        }
        window.dispatchEvent(new CustomEvent("app:refresh"));
    };

    const feedbackText = showFeedback ? refreshError || refreshMessage : "";
    const isError = Boolean(showFeedback && refreshError);

    return (
        <header className="topbar">
            <div className="breadcrumb">
                {section} <span>/</span> <strong>{page}</strong>
            </div>

            <div className="topbar-right">
                {feedbackText && (
                    <span
                        role="status"
                        aria-live="polite"
                        style={{
                            fontSize: "0.8rem",
                            fontWeight: 500,
                            color: isError ? "#dc2626" : "#16a34a",
                            marginRight: "0.5rem",
                            whiteSpace: "nowrap",
                        }}
                    >
                        {feedbackText}
                    </span>
                )}
                <button
                    type="button"
                    className="icon-button"
                    title="Refresh data"
                    aria-label="Refresh data"
                    onClick={handleGlobalRefresh}
                    disabled={refreshing}
                >
                    <RefreshCw
                        size={17}
                        className={refreshing ? "spin" : ""}
                    />
                </button>
            </div>
        </header>
    );
}

export default Topbar;
