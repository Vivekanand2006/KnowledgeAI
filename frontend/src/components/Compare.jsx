import { useState } from "react"
import { post } from "../api"
import { useDocuments } from "../hooks"
import Markdown from "../Markdown"
import { S } from "../styles"
import { CopyBtn, Notice, UploadBtn } from "./common"

export default function Compare({ active }) {
  const { docs, reload, error: docsError } = useDocuments(active)
  const [first, setFirst] = useState("")
  const [second, setSecond] = useState("")
  const [result, setResult] = useState(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const invalid = !first || !second || first === second

  async function runComparison() {
    if (invalid) return
    setBusy(true); setError(""); setResult(null)
    try { setResult(await post("/compare", { doc1_name: first, doc2_name: second })) }
    catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  return <div className="ka-page-content" style={S.body}>
    <div className="ka-card" style={S.card}>
      <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 14 }}>Select two documents to compare</div>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 14 }}><UploadBtn onDone={reload} label="📎 Upload new file" />{docs.length > 0 && <span style={{ fontSize: 12, color: "#9ca3af" }}>{docs.length} file(s) available</span>}</div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(220px,1fr))", gap: 12, marginBottom: 14 }}>
        {[["Document 1", first, setFirst], ["Document 2", second, setSecond]].map(([label, value, setValue]) => <div key={label}><label style={S.lbl} htmlFor={label}>{label}</label><select id={label} value={value} onChange={event => setValue(event.target.value)} style={{ ...S.inp, background: "#fff" }}><option value="">— choose —</option>{docs.map(doc => <option key={doc.name} value={doc.name}>{doc.name}</option>)}</select></div>)}
      </div>
      {first && first === second && <div style={{ fontSize: 12, color: "#b45309", marginBottom: 10 }}>Choose two different documents.</div>}
      <button onClick={runComparison} disabled={busy || invalid} style={{ ...S.btn(), opacity: busy || invalid ? 0.6 : 1 }}>{busy ? "Comparing…" : "Compare documents"}</button>
      {docs.length < 2 && <div style={{ marginTop: 10, fontSize: 12, color: "#9ca3af" }}>Upload at least two files to compare them.</div>}
    </div>
    <Notice>{error || docsError}</Notice>
    {result?.comparison && <div className="ka-card" style={S.card}>
      <div style={{ display: "flex", gap: 10, marginBottom: 14, flexWrap: "wrap" }}><span style={S.tag()}>📄 {result.doc1}</span><span style={{ color: "#9ca3af", alignSelf: "center" }}>vs</span><span style={S.tag()}>📄 {result.doc2}</span></div>
      <div style={{ fontSize: 13, lineHeight: 1.7, color: "#374151" }}><Markdown text={result.comparison} /></div>
      <div style={{ marginTop: 12 }}><CopyBtn text={result.comparison} /></div>
    </div>}
  </div>
}
