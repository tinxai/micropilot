import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";

class Boundary extends React.Component<{ children: React.ReactNode }, { err: Error | null }> {
  state = { err: null as Error | null };
  static getDerivedStateFromError(err: Error) { return { err }; }
  render() {
    if (!this.state.err) return this.props.children;
    return (
      <div style={{ padding: 32, color: "#e6edf3", fontFamily: "sans-serif" }}>
        <h2>Something went wrong in the interface</h2>
        <p style={{ color: "#8b98a8" }}>The experiment keeps running on the server; nothing was lost. Reload to reconnect.</p>
        <pre style={{ color: "#f87171", whiteSpace: "pre-wrap" }}>{String(this.state.err.message)}</pre>
        <button onClick={() => location.reload()} style={{ padding: "8px 16px", marginTop: 12, cursor: "pointer" }}>Reload</button>
      </div>
    );
  }
}
ReactDOM.createRoot(document.getElementById("root")!).render(<React.StrictMode><Boundary><App /></Boundary></React.StrictMode>);
