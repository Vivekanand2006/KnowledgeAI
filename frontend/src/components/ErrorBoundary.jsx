import { Component } from "react"

/** Stops one broken screen from blanking the whole app. */
export default class ErrorBoundary extends Component {
  state = { error: null }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error("UI error:", error, info?.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children
    return <div role="alert" style={{ margin: 24, padding: 20, background: "#fef2f2", border: "1px solid #fecaca", borderRadius: 12, color: "#991b1b", fontFamily: "system-ui, sans-serif" }}>
      <div style={{ fontWeight: 600, marginBottom: 6 }}>Something went wrong{this.props.label ? ` in ${this.props.label}` : ""}.</div>
      <div style={{ fontSize: 13, marginBottom: 12, color: "#b91c1c" }}>{String(this.state.error?.message || this.state.error)}</div>
      <button onClick={() => this.setState({ error: null })} style={{ marginRight: 8, padding: "6px 14px", borderRadius: 8, border: "1px solid #fca5a5", background: "#fff", cursor: "pointer" }}>Try again</button>
      <button onClick={() => window.location.reload()} style={{ padding: "6px 14px", borderRadius: 8, border: "none", background: "#dc2626", color: "#fff", cursor: "pointer" }}>Reload the page</button>
    </div>
  }
}
