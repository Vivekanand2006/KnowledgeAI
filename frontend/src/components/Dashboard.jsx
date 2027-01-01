import { useCallback, useEffect, useState } from "react"
import { del, forgetHistory, get } from "../api"
import { S } from "../styles"
import { Notice, iconFor } from "./common"

export default function Dashboard() {
  const [stats, setStats] = useState(null)
  const [error, setError] = useState("")
  const load = useCallback(async () => {
    try {
      setStats(await get("/stats"))
      setError("")
    } catch (err) {
      setError(err.message)
    }
  }, [])
  useEffect(() => {
    load()
    const timer = window.setInterval(() => { if (!document.hidden) load() }, 10000)
    return () => window.clearInterval(timer)
  }, [load])

  async function removeDocument(name) {
    if (!window.confirm(`Remove "${name}" from the index?`)) return
    try { await del(`/documents/${encodeURIComponent(name)}`); await load() } catch (err) { setError(err.message) }
  }
  async function clearHistory() {
    try { await forgetHistory(); await load() } catch (err) { setError(err.message) }
  }
  async function clearAll() {
    if (!window.confirm("Remove ALL indexed documents? This cannot be undone.")) return
    try { await del("/documents"); await load() } catch (err) { setError(err.message) }
  }

  if (!stats && !error) return <div className="ka-page-content" style={S.body}>Loading dashboard…</div>
  if (!stats) return <div className="ka-page-content" style={S.body}><Notice>{error}</Notice><button onClick={load} style={S.btn()}>Retry</button></div>

  const documents = stats.documents || []
  return <div className="ka-page-content" style={S.body}>
    <Notice>{error}</Notice>
    {stats.llm_configured === false && <Notice kind="warn">The server has no <code>GROQ_API_KEY</code>, so uploads work but AI answers, summaries and reports are unavailable.</Notice>}
    <div style={S.grid}>
      {[["📄", "Documents", documents.length], ["💬", "Questions", stats.questions_asked ?? 0], ["⚖️", "Comparisons", stats.comparisons_done ?? 0], ["📊", "Reports", stats.reports_generated ?? 0]].map(([icon, label, value]) => <div key={label} style={S.stat}>
        <div aria-hidden="true" style={{ fontSize: 26, marginBottom: 6 }}>{icon}</div><div style={{ fontSize: 28, fontWeight: 700 }}>{value}</div><div style={{ fontSize: 12, color: "#6b7280", marginTop: 2 }}>{label}</div>
      </div>)}
    </div>
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(250px,1fr))", gap: 16 }}>
      <div className="ka-card" style={S.card}>
        <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 12 }}>Uploaded documents</div>
        {!documents.length ? <div style={{ color: "#9ca3af", fontSize: 13 }}>No documents yet. Upload one in Chat, Compare, or Reports.</div> : documents.map(doc => <div key={doc.name} style={{ padding: "10px 0", borderBottom: "1px solid #f3f4f6" }}>
          <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
            <span aria-hidden="true" style={{ fontSize: 18 }}>{iconFor(doc.name)}</span>
            <div style={{ flex: 1, minWidth: 0 }}><div style={{ fontSize: 13, fontWeight: 500 }}>{doc.name}</div><div style={{ fontSize: 11, color: "#9ca3af" }}>{doc.pages} pages · {doc.chunks} chunks · {doc.uploaded_at}</div></div>
            <button onClick={() => removeDocument(doc.name)} aria-label={`Remove ${doc.name}`} style={{ ...S.btn("secondary"), padding: "4px 9px", fontSize: 11 }}>Remove</button>
          </div>
          {doc.summary && <div style={{ fontSize: 12, color: "#6b7280", lineHeight: 1.5, background: "#f9fafb", padding: "6px 10px", borderRadius: 6, margin: "6px 0 0 28px" }}>{doc.summary}</div>}
        </div>)}
        {documents.length > 0 && <button onClick={clearAll} style={{ ...S.btn("danger"), marginTop: 12, fontSize: 12 }}>Clear all</button>}
      </div>
      <div className="ka-card" style={S.card}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 12 }}>
          <div style={{ fontSize: 14, fontWeight: 600 }}>Recent questions</div>
          {stats.recent_questions?.length > 0 && <button onClick={clearHistory} style={{ ...S.btn("secondary"), padding: "3px 10px", fontSize: 11 }}>Clear history</button>}
        </div>
        {!stats.recent_questions?.length ? <div style={{ color: "#9ca3af", fontSize: 13 }}>No questions yet</div> : [...stats.recent_questions].reverse().map((question, index) => <div key={`${question}-${index}`} style={{ fontSize: 13, padding: "6px 0", borderBottom: "1px solid #f3f4f6", color: "#374151" }}>💬 {question}</div>)}
      </div>
    </div>
  </div>
}
