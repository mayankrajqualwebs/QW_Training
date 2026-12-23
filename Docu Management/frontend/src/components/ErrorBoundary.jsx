import { Component } from "react";

export class ErrorBoundary extends Component {
    constructor(props) {
        super(props);
        this.state = { hasError: false, errorMessage: "" };
    }

    static getDerivedStateFromError(error) {
        return {
            hasError: true,
            errorMessage: error?.message || "An unexpected error occurred.",
        };
    }

    componentDidCatch(error, info) {
        console.error("[ErrorBoundary]", error, info);
    }

    handleReset = () => {
        this.setState({ hasError: false, errorMessage: "" });
    };

    render() {
        if (this.state.hasError) {
            return (
                <div
                    style={{
                        minHeight: "60vh",
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "center",
                        padding: "24px",
                    }}
                >
                    <div
                        style={{
                            maxWidth: "460px",
                            width: "100%",
                            background: "#ffffff",
                            border: "1px solid #e5e9f0",
                            borderRadius: "12px",
                            padding: "24px",
                            textAlign: "center",
                            boxShadow: "0 2px 8px rgba(16,24,40,0.06)",
                        }}
                    >
                        <h2 style={{ margin: "0 0 8px", fontSize: "1.1rem" }}>
                            Something went wrong
                        </h2>
                        <p
                            style={{
                                margin: "0 0 16px",
                                fontSize: "0.875rem",
                                color: "#667085",
                            }}
                        >
                            {this.state.errorMessage}
                        </p>
                        <div
                            style={{
                                display: "flex",
                                gap: "8px",
                                justifyContent: "center",
                            }}
                        >
                            <button
                                type="button"
                                className="secondary-button"
                                onClick={this.handleReset}
                            >
                                Try Again
                            </button>
                            <button
                                type="button"
                                className="primary-button"
                                onClick={() => window.location.reload()}
                            >
                                Reload Page
                            </button>
                        </div>
                    </div>
                </div>
            );
        }

        return this.props.children;
    }
}

export default ErrorBoundary;
