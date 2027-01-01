import { useState } from "react"
import { downloadReport, post } from "../api"
import { useDocuments } from "../hooks"
import Markdown from "../Markdown"
import { S } from "../styles"
import { CopyBtn, Notice, UploadBtn } from "./common"

export default function Reports({ active }) {
  const { docs, reload, error: docsError } = useDocuments(active)
  const [docName, setDocName] = useState("")
  const [reportType, setReportType] = useState("summary")
  const [result, setResult] = useState(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [downloadError, setDownloadError] = useState("")

  async function download() {
    setDownloadError("")
    try { await downloadReport(result.pdf_filename) } catch (err) { setDownloadError(err.message) }
  }

  async function generate() {
    setBusy(true); setResult(null); setError(""); setDownloadError("")
    try { setResult(await post("/report", { doc_name: docName || null, report_type: reportType })) }
    catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  return <div className="ka-page-content" style={S.body}>
    <div className="ka-card" style={S.card}>
      <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 14 }}>Generate AI report</div>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 14 }}><UploadBtn onDone={reload} label="📎 Upload new file" /></div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(220px,1fr))", gap: 12, marginBottom: 14 }}>
        <div><label style={S.lbl} htmlFor="report-source">Source (blank = all documents)</label><select id="report-source" value={docName} onChange={event => setDocName(event.target.value)} style={{ ...S.inp, background: "#fff" }}><option value="">All uploaded documents</option>{docs.map(doc => <option key={doc.name} value={doc.name}>{doc.name}</option>)}</select></div>
        <div><label style={S.lbl} htmlFor="report-type">Report type</label><select id="report-type" value={reportType} onChange={event => setReportType(event.target.value)} style={{ ...S.inp, background: "#fff" }}><option value="summary">Document summary</option><option value="executive">Executive summary</option><option value="meeting_minutes">Meeting minutes</option></select></div>
      </div>
      <button onClick={generate} disabled={busy || !docs.length} style={{ ...S.btn(), opacity: busy || !docs.length ? 0.6 : 1 }}>{busy ? "Generating…" : "Generate report"}</button>
      {!docs.length && <div style={{ marginTop: 10, fontSize: 12, color: "#9ca3af" }}>Upload a document first.</div>}
    </div>
    <Notice>{error || docsError}</Notice>
    {result?.report && <div className="ka-card" style={S.card}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14, flexWrap: "wrap", gap: 8 }}>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}><span style={S.tag()}>📊 {(result.type || reportType).replaceAll("_", " ")}</span><span style={S.tag("#f0fdf4", "#15803d")}>📄 {result.source}</span></div>
        <div style={{ display: "flex", gap: 8 }}><CopyBtn text={result.report} />{result.pdf_filename && <button onClick={download} style={{ ...S.btn(), fontSize: 12 }}>⬇ Download PDF</button>}</div>
      </div>
      {!result.pdf_filename && <Notice kind="warn">The PDF could not be created, but the report text is below.</Notice>}
      <Notice>{downloadError}</Notice>
      <div style={{ fontSize: 13, lineHeight: 1.8, color: "#374151" }}><Markdown text={result.report} /></div>
    </div>}
  </div>
}
