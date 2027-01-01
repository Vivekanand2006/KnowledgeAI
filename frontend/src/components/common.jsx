import { useState } from "react"
import { uploadDocument } from "../api"
import { S } from "../styles"

export const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.txt,.md,.csv"
export const ALLOWED = ACCEPT.split(",")

export function CopyBtn({ text }) {
  const [state, setState] = useState("")
  async function copy() {
    try {
      await navigator.clipboard.writeText(text || "")
      setState("✓ Copied")
    } catch {
      setState("Copy blocked")
    }
    window.setTimeout(() => setState(""), 1800)
  }
  return <button onClick={copy} style={{ fontSize: 11, padding: "3px 9px", borderRadius: 20, background: "#f3f4f6", border: "none", cursor: "pointer", color: "#374151" }}>{state || "Copy"}</button>
}

export function Notice({ kind = "error", children, onClose }) {
  if (!children) return null
  const palette = kind === "ok" ? { bg: "#f0fdf4", border: "#bbf7d0", color: "#15803d" } : kind === "warn" ? { bg: "#fffbeb", border: "#fde68a", color: "#92400e" } : { bg: "#fef2f2", border: "#fecaca", color: "#b91c1c" }
  return <div role={kind === "error" ? "alert" : "status"} style={{ ...S.error, background: palette.bg, borderColor: palette.border, color: palette.color, display: "flex", gap: 10, alignItems: "flex-start" }}>
    <div style={{ flex: 1 }}>{children}</div>
    {onClose && <button onClick={onClose} aria-label="Dismiss" style={{ border: "none", background: "transparent", cursor: "pointer", color: "inherit", fontSize: 16, lineHeight: 1 }}>×</button>}
  </div>
}

/** Uploads one or many files. Reports problems inline; one bad file does not stop the others. */

export function UploadBtn({ onDone, label = "+ Upload" }) {
  const [progress, setProgress] = useState(null)   // {name, label, percent}
  const [problems, setProblems] = useState([])

  async function handleChange(event) {
    const input = event.currentTarget
    const files = [...(input.files || [])]
    if (!files.length) return
    setProblems([])
    let succeeded = 0
    const failed = []
    for (const file of files) {
      setProgress({ name: file.name, label: "Uploading", percent: 0 })
      try {
        await uploadDocument(file, ({ label, percent }) => setProgress({ name: file.name, label, percent }))
        succeeded += 1
      } catch (err) {
        failed.push(`${file.name}: ${err.message}`)
      }
    }
    setProgress(null)
    setProblems(failed)
    input.value = ""
    if (succeeded && onDone) await onDone(succeeded)
  }

  return <div style={{ display: "inline-flex", flexDirection: "column", gap: 4, maxWidth: "100%" }}>
    <label style={{ position: "relative", ...S.btn("secondary"), cursor: progress ? "progress" : "pointer", padding: "7px 14px", fontSize: 12, display: "inline-flex", alignItems: "center", gap: 6, overflow: "hidden" }}>
      {progress ? progress.label : label}
      {progress && <div style={{ position: "absolute", bottom: 0, left: 0, height: 3, width: `${progress.percent}%`, background: "#2563eb", transition: "width 0.15s" }} />}
      <input type="file" multiple accept={ACCEPT} disabled={Boolean(progress)} style={{ display: "none" }} onChange={handleChange} />
    </label>
    {problems.map(problem => <span key={problem} role="alert" style={{ color: "#b91c1c", fontSize: 11 }}>{problem}</span>)}
  </div>
}

export const iconFor = name => name?.endsWith(".pdf") ? "📕" : name?.endsWith(".docx") ? "📘" : name?.endsWith(".pptx") ? "📙" : name?.endsWith(".xlsx") ? "📗" : "📄"
