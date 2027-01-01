import { useEffect, useRef, useState } from "react"
import { streamAsk, uploadDocument } from "../api"
import { useDocuments } from "../hooks"
import Markdown from "../Markdown"
import { CITATION_STYLES, S } from "../styles"
import { ALLOWED, CopyBtn, Notice, UploadBtn } from "./common"

function CitationTag({ citation, selected, onToggle, disabled = false }) {
  const style = CITATION_STYLES[citation.status] || CITATION_STYLES.unverified
  const tooltip = [
    `${(citation.status || "unverified").toUpperCase()} (${citation.confidence ?? "?"}% sure)`,
    citation.cited === false ? "Retrieved, but not cited in the answer" : "",
    disabled ? "" : "Click to read the source passage",
  ].filter(Boolean).join("\n")
  return <button type="button" onClick={onToggle} disabled={disabled} aria-expanded={selected} title={tooltip}
    style={{ ...S.tag(style.bg, style.color), cursor: disabled ? "default" : "pointer", border: selected ? `1px solid ${style.color}` : "1px solid transparent", font: "inherit", fontSize: 11, opacity: citation.cited === false ? 0.65 : 1 }}>
    <span aria-hidden="true">{style.icon}</span><span>{citation.doc || "Source"} · p.{citation.page ?? "?"}</span>
    {citation.confidence != null && <span style={{ opacity: 0.7 }}>· {citation.confidence}%</span>}
  </button>
}

/** Shows the evidence behind a citation: the passage itself, with the verified quote highlighted. */
function SourcePanel({ citation, onClose }) {
  const passage = citation.passage || ""
  const quote = citation.exact_quote || ""
  const at = quote ? passage.toLowerCase().indexOf(quote.toLowerCase()) : -1
  const style = CITATION_STYLES[citation.status] || CITATION_STYLES.unverified
  return <div role="region" aria-label={`Source: ${citation.doc}, page ${citation.page}`} style={{ marginTop: 6, maxWidth: "min(85%, 800px)", width: "100%", background: "#fff", border: "1px solid #e5e7eb", borderLeft: `4px solid ${style.color}`, borderRadius: 8, padding: "10px 12px", fontSize: 12, lineHeight: 1.6 }}>
    <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6, flexWrap: "wrap" }}>
      <strong>{citation.doc} · page {citation.page}</strong>
      <span style={S.tag(style.bg, style.color)}>{style.icon} {citation.status || "unverified"}</span>
      <button type="button" onClick={onClose} aria-label="Close source" style={{ marginLeft: "auto", border: "none", background: "transparent", cursor: "pointer", fontSize: 16, color: "#6b7280" }}>×</button>
    </div>
    {citation.reason && <div style={{ color: "#6b7280", marginBottom: 6 }}>{citation.reason}</div>}
    {passage
      ? <blockquote style={{ margin: 0, whiteSpace: "pre-wrap", color: "#374151", maxHeight: 220, overflowY: "auto" }}>
          {at >= 0 ? <>{passage.slice(0, at)}<mark style={{ background: "#fef08a" }}>{passage.slice(at, at + quote.length)}</mark>{passage.slice(at + quote.length)}</> : passage}
        </blockquote>
      : <div style={{ color: "#9ca3af" }}>{quote ? `“${quote}”` : "The source text is not available for this answer."}</div>}
  </div>
}

function matchTag(confidence) {
  const level = confidence >= 70 ? ["#eff6ff", "#1d4ed8", "✓"] : confidence >= 40 ? ["#fefce8", "#854d0e", "~"] : ["#fef2f2", "#b91c1c", "?"]
  return { bg: level[0], color: level[1], icon: level[2] }
}

function ChatBubble({ message, streaming = false, onRetry }) {
  const [openSource, setOpenSource] = useState(null)
  const isAssistant = message.role === "assistant"
  const verifying = streaming && message.content && !message.citations?.length
  const tag = message.confidence !== undefined ? matchTag(message.confidence) : null
  return <div style={{ display: "flex", flexDirection: "column", alignItems: isAssistant ? "flex-start" : "flex-end", width: "100%" }}>
    <div className={`ka-chat-bubble-content ${isAssistant ? "" : "ka-bubble-user"}`} style={{ maxWidth: "min(85%, 800px)", padding: "10px 14px", borderRadius: 12, fontSize: 13, lineHeight: 1.7, overflowWrap: "anywhere", whiteSpace: isAssistant ? "normal" : "pre-wrap", background: isAssistant ? "#fff" : "#2563eb", color: isAssistant ? "#111827" : "#fff", border: isAssistant ? "1px solid #e5e7eb" : "none" }}>
      {isAssistant ? <Markdown text={message.content} /> : message.content}
      {streaming && <span aria-hidden="true" style={{ animation: "blink 0.8s step-end infinite", marginLeft: 2 }}>▌</span>}
      {message.error && <div role="alert" style={{ marginTop: message.content ? 8 : 0, color: "#b91c1c" }}>⚠️ {message.error}{onRetry && <> <button onClick={onRetry} style={{ ...S.btn("secondary"), padding: "2px 10px", fontSize: 11, marginLeft: 6 }}>Retry</button></>}</div>}
    </div>
    {isAssistant && <div style={{ display: "flex", gap: 6, marginTop: 5, flexWrap: "wrap", alignItems: "center" }}>
      {(message.citations || []).map((citation, index) => <CitationTag key={`${citation.doc}-${citation.page}-${index}`} citation={citation} selected={openSource === index} disabled={streaming} onToggle={() => setOpenSource(openSource === index ? null : index)} />)}
      {verifying && <span style={{ fontSize: 11, color: "#9ca3af" }}><span aria-hidden="true" style={{ display: "inline-block", animation: "spin 1s linear infinite" }}>⟳</span> Verifying citations…</span>}
      {tag && <span title="How closely the best passage matches your question. It is not a guarantee the answer is correct." style={S.tag(tag.bg, tag.color)}>{tag.icon} {message.confidence}% match</span>}
      {message.from_cache && <span style={S.tag("#f5f3ff", "#6d28d9")}>⚡ from cache</span>}
      {message.stopped && <span style={S.tag("#f3f4f6", "#6b7280")}>■ stopped</span>}
      {message.content && !streaming && <CopyBtn text={message.content} />}
    </div>}
    {isAssistant && openSource !== null && message.citations?.[openSource] && <SourcePanel citation={message.citations[openSource]} onClose={() => setOpenSource(null)} />}
  </div>
}

export default function Chat({ active, messages, setMessages }) {
  const [streamingMessage, setStreamingMessage] = useState(null)
  const [input, setInput] = useState("")
  const [busy, setBusy] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [scope, setScope] = useState("")
  const [status, setStatus] = useState(null)
  const { docs, reload: reloadDocs } = useDocuments(active)
  const bottomRef = useRef(null)
  const abortRef = useRef(null)

  useEffect(() => { if (active) bottomRef.current?.scrollIntoView({ behavior: "smooth" }) }, [messages, streamingMessage, active])
  useEffect(() => { if (scope && !docs.some(doc => doc.name === scope)) setScope("") }, [docs, scope])
  useEffect(() => () => abortRef.current?.abort(), [])

  async function uploadMany(files) {
    const accepted = files.filter(file => ALLOWED.some(ext => file.name.toLowerCase().endsWith(ext)))
    if (!accepted.length) return setStatus({ kind: "error", text: `Unsupported file type. Use ${ALLOWED.join(", ")}.` })
    let ok = 0
    const failures = []
    for (const file of accepted) {
      try { await uploadDocument(file, ({ label }) => setStatus({ kind: "warn", text: `${file.name}: ${label}` })); ok += 1 } catch (err) { failures.push(`${file.name}: ${err.message}`) }
    }
    await reloadDocs()
    setStatus(failures.length ? { kind: "error", text: failures.join(" · ") } : { kind: "ok", text: `Uploaded ${ok} file${ok === 1 ? "" : "s"}.` })
  }

  function handleDrop(event) {
    event.preventDefault()
    setDragging(false)
    uploadMany([...event.dataTransfer.files])
  }

  function exportChat() {
    const date = new Date().toISOString().slice(0, 10)
    const lines = messages.map(message => {
      const role = message.role === "user" ? "You" : "KnowledgeAI"
      const sources = (message.citations || []).map(citation => `${citation.doc} p.${citation.page} [${citation.status || ""}]`).join(", ")
      return `[${role}]\n${message.content}${message.error ? `\n(Error: ${message.error})` : ""}${sources ? `\nSources: ${sources}` : ""}`
    }).join(`\n\n${"─".repeat(40)}\n\n`)
    const blobUrl = URL.createObjectURL(new Blob([`KnowledgeAI Chat — ${date}\n${"═".repeat(40)}\n\n${lines}`], { type: "text/plain;charset=utf-8" }))
    const link = document.createElement("a")
    link.href = blobUrl
    link.download = `knowledgeai_chat_${date}.txt`
    link.click()
    URL.revokeObjectURL(blobUrl)
  }

  function stop() { abortRef.current?.abort() }

  async function send(retryQuestion) {
    const question = (retryQuestion ?? input).trim()
    if (!question || busy) return
    const base = retryQuestion != null ? messages.slice(0, -2) : messages   // a retry replaces the failed exchange
    const history = base.filter(m => !m.error && m.content).map(({ role, content }) => ({ role, content })).slice(-8)
    setInput("")
    setStatus(null)
    setMessages([...base, { role: "user", content: question }])
    setBusy(true)
    setStreamingMessage({ role: "assistant", content: "", citations: [] })

    const controller = new AbortController()
    abortRef.current = controller
    const reply = { role: "assistant", content: "", citations: [], confidence: undefined, from_cache: false, error: "", stopped: false }
    const publish = () => setStreamingMessage({ ...reply })

    try {
      await streamAsk({
        question, history, docName: scope, signal: controller.signal,
        onEvent: event => {
          if (event.type === "confidence") { reply.confidence = event.confidence; reply.from_cache = Boolean(event.from_cache) }
          else if (event.type === "text") reply.content += event.content || ""
          else if (event.type === "citations") reply.citations = Array.isArray(event.citations) ? event.citations : []
          else if (event.type === "error") reply.error = event.content || "The AI service failed to respond."
          publish()
        },
      })
      if (!reply.content.trim() && !reply.error) reply.error = "No answer was received. Please try again."
    } catch (err) {
      if (err.name === "AbortError") reply.stopped = true
      else reply.error = err.message || "Connection error. Please try again."
    } finally {
      abortRef.current = null
      setMessages(previous => [...previous, { ...reply }])
      setStreamingMessage(null)
      setBusy(false)
    }
  }

  const lastIndex = messages.length - 1
  return <div className="ka-chat" style={{ ...S.main, height: "100%", position: "relative" }} onDragOver={event => { event.preventDefault(); setDragging(true) }} onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setDragging(false) }} onDrop={handleDrop}>
    {dragging && <div style={{ position: "absolute", inset: 0, background: "rgba(37,99,235,0.08)", border: "2px dashed #2563eb", zIndex: 10, pointerEvents: "none", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 16, fontWeight: 600, color: "#2563eb" }}>Drop files to upload</div>}
    <div className="ka-chat-toolbar" style={{ padding: "12px 24px", borderBottom: "1px solid #e5e7eb", background: "#fff", display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
      {docs.length === 0 ? <span className="ka-doc-label" style={{ fontSize: 13, color: "#6b7280" }}>Drop files or upload to start</span> : <>
        <label htmlFor="scope" className="ka-doc-label" style={{ fontSize: 13, color: "#6b7280" }}>Search in:</label>
        <select id="scope" value={scope} onChange={event => setScope(event.target.value)} style={{ ...S.inp, width: "auto", maxWidth: 260, padding: "6px 10px", background: "#fff" }}>
          <option value="">All documents ({docs.length})</option>
          {docs.map(doc => <option key={doc.name} value={doc.name}>{doc.name}</option>)}
        </select>
      </>}
      <div className="ka-chat-actions" style={{ marginLeft: "auto", display: "flex", gap: 8, alignItems: "center" }}>
        {messages.length > 0 && <>
          <button onClick={exportChat} style={{ ...S.btn("secondary"), padding: "6px 12px", fontSize: 12 }}>⬇ Export</button>
          <button onClick={() => { if (!busy && window.confirm("Clear this conversation?")) setMessages([]) }} disabled={busy} style={{ ...S.btn("secondary"), padding: "6px 12px", fontSize: 12 }}>New chat</button>
        </>}
        <UploadBtn onDone={reloadDocs} />
      </div>
    </div>
    {status && <div style={{ padding: "8px 24px 0" }}><Notice kind={status.kind} onClose={() => setStatus(null)}>{status.text}</Notice></div>}
    <div className="ka-chat-messages" role="log" aria-live="polite" style={{ flex: 1, minHeight: 0, overflowY: "auto", padding: 24, display: "flex", flexDirection: "column", gap: 16 }}>
      {!messages.length && !streamingMessage && <div style={{ margin: "auto", textAlign: "center", color: "#9ca3af" }}><div aria-hidden="true" style={{ fontSize: 36, marginBottom: 8 }}>💬</div><div style={{ fontSize: 14 }}>Upload documents and ask anything</div><div style={{ fontSize: 12, marginTop: 4 }}>Each source is checked against the answer.</div></div>}
      {messages.map((message, index) => <ChatBubble key={`${message.role}-${index}`} message={message} onRetry={message.error && index === lastIndex && !busy ? () => send(messages[index - 1]?.content) : undefined} />)}
      {streamingMessage && <ChatBubble message={streamingMessage} streaming />}
      <div ref={bottomRef} />
    </div>
    <div className="ka-chat-composer" style={{ padding: 16, borderTop: "1px solid #e5e7eb", background: "#fff", display: "flex", gap: 8 }}>
      <input className="ka-chat-input" aria-label="Your question" value={input} maxLength={2000} onChange={event => setInput(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); send() } }} placeholder={scope ? `Ask about ${scope}…` : "Ask a question across all uploaded documents…"} style={{ flex: 1, ...S.inp }} />
      {busy
        ? <button onClick={stop} style={S.btn("secondary")}>■ Stop</button>
        : <button onClick={() => send()} disabled={!input.trim()} style={{ ...S.btn(), opacity: input.trim() ? 1 : 0.6 }}>Ask</button>}
    </div>
    <style>{`@keyframes blink {0%,100%{opacity:1} 50%{opacity:0}} @keyframes spin {from{transform:rotate(0deg)} to{transform:rotate(360deg)}}`}</style>
  </div>
}
