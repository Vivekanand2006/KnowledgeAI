// All communication with the backend lives here.

export const API = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/+$/, "")

const KEY_NAME = "knowledgeai.accessKey"

export function getAccessKey() {
  try { return sessionStorage.getItem(KEY_NAME) || "" } catch { return "" }
}

export function setAccessKey(key) {
  try { key ? sessionStorage.setItem(KEY_NAME, key) : sessionStorage.removeItem(KEY_NAME) } catch { /* storage blocked */ }
}

const TOKEN_NAME = "knowledgeai.token"

export function getToken() {
  try { return localStorage.getItem(TOKEN_NAME) || "" } catch { return "" }
}

export function setToken(token) {
  try { token ? localStorage.setItem(TOKEN_NAME, token) : localStorage.removeItem(TOKEN_NAME) } catch { /* storage blocked */ }
}

export function clearSession() {
  setAccessKey("")
  setToken("")
}

/** The shared access key (key mode) and the sign-in token (accounts mode) travel in headers, never in URLs. */
function authHeaders(extra = {}) {
  const headers = { ...extra }
  const key = getAccessKey()
  const token = getToken()
  if (key) headers["X-Access-Key"] = key
  if (token) headers.Authorization = `Bearer ${token}`
  return headers
}

/** Turn FastAPI's error body ({detail: "text"} or a list of validation problems) into one sentence. */
async function errorMessage(response) {
  const payload = await response.json().catch(() => ({}))
  const detail = payload.detail ?? payload.error
  if (Array.isArray(detail)) return detail.map(item => item.msg || String(item)).join("; ")
  if (typeof detail === "string" && detail) return detail
  if (response.status === 429) return "Too many requests. Please wait a moment and try again."
  return `Request failed (HTTP ${response.status}).`
}

function networkError() {
  return new Error("Cannot reach the server. Check your connection, or that the backend is running.")
}

function handleAuth(status) {
  if (status === 401) window.dispatchEvent(new Event("ka-auth-required"))
}

export async function requestJson(path, options = {}) {
  let response
  try {
    response = await fetch(`${API}${path}`, { ...options, headers: authHeaders(options.headers) })
  } catch (err) {
    if (err.name === "AbortError") throw err
    throw networkError()
  }
  if (!response.ok) {
    handleAuth(response.status)
    throw new Error(await errorMessage(response))
  }
  return response.json().catch(() => ({}))
}

export const get = path => requestJson(path)
export const del = path => requestJson(path, { method: "DELETE" })
export const post = (path, body) => requestJson(path, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
})

/** Send the file to /uploads (XHR, because fetch cannot report upload progress). Resolves with {job_id}. */
function sendFile(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    const form = new FormData()
    form.append("file", file)
    xhr.upload.addEventListener("progress", event => {
      if (event.lengthComputable) onProgress(Math.round(event.loaded / event.total * 100))
    })
    xhr.addEventListener("load", () => {
      let payload = {}
      try { payload = JSON.parse(xhr.responseText || "{}") } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(payload)
      handleAuth(xhr.status)
      const detail = Array.isArray(payload.detail) ? payload.detail.map(d => d.msg).join("; ") : payload.detail
      reject(new Error(detail || payload.error || `Upload failed (HTTP ${xhr.status}).`))
    })
    xhr.addEventListener("error", () => reject(networkError()))
    xhr.addEventListener("timeout", () => reject(new Error("Upload timed out. Please try again.")))
    xhr.open("POST", `${API}/uploads`)
    const headers = authHeaders()
    Object.entries(headers).forEach(([name, value]) => xhr.setRequestHeader(name, value))
    xhr.timeout = 180000
    xhr.send(form)
  })
}

const sleep = ms => new Promise(resolve => window.setTimeout(resolve, ms))

/**
 * Upload a document and follow the server's background processing.
 * onStage receives {label, percent} (0-100) for the whole journey: sending, then reading, embedding, saving.
 * Resolves with the server's result; rejects with a readable message.
 */
export async function uploadDocument(file, onStage = () => {}, { pollMs = 600, maxWaitMs = 15 * 60 * 1000 } = {}) {
  onStage({ label: "Uploading", percent: 0 })
  const { job_id: jobId } = await sendFile(file, percent => onStage({ label: `Uploading ${percent}%`, percent: Math.round(percent * 0.1) }))
  const deadline = Date.now() + maxWaitMs
  while (Date.now() < deadline) {
    const job = await get(`/uploads/${encodeURIComponent(jobId)}`)
    if (job.status === "error") throw new Error(job.error || "Processing failed.")
    onStage({ label: job.stage || "Processing", percent: Math.max(10, job.percent || 0) })
    if (job.status === "done") return job.result
    await sleep(pollMs)
  }
  throw new Error("Processing is taking too long. Check the dashboard in a minute.")
}

/**
 * Ask a question and stream the answer. Calls onEvent for each server event:
 *   {type: "confidence" | "text" | "citations" | "error", ...}
 * Resolves when the stream ends; rejects on HTTP/network errors or when `signal` aborts.
 */
export async function streamAsk({ question, history, docName, signal, onEvent }) {
  let response
  try {
    response = await fetch(`${API}/ask/stream`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json", Accept: "text/event-stream" }),
      body: JSON.stringify({ question, chat_history: history, doc_name: docName || null }),
      signal,
    })
  } catch (err) {
    if (err.name === "AbortError") throw err
    throw networkError()
  }
  if (!response.ok) {
    handleAuth(response.status)
    throw new Error(await errorMessage(response))
  }
  if (!response.body) throw new Error("The server did not return a response stream.")

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""

  const handleBlock = block => {
    const data = block.split("\n").filter(line => line.startsWith("data:")).map(line => line.slice(5).replace(/^ /, "")).join("\n")
    if (!data) return false
    if (data.trim() === "[DONE]") return true
    try { onEvent(JSON.parse(data)) } catch (err) { console.warn("Ignoring malformed stream event", err) }
    return false
  }

  for (;;) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done }).replace(/\r\n/g, "\n")
    let boundary
    while ((boundary = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      if (handleBlock(block)) { reader.cancel().catch(() => {}); return }
    }
    if (done) {
      if (buffer.trim()) handleBlock(buffer)
      return
    }
  }
}

/** Download a generated PDF. The access key travels in a header, never in the URL. */
export async function downloadReport(filename) {
  let response
  try {
    response = await fetch(`${API}/report/download/${encodeURIComponent(filename)}`, { headers: authHeaders() })
  } catch {
    throw networkError()
  }
  if (!response.ok) {
    handleAuth(response.status)
    throw new Error(await errorMessage(response))
  }
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement("a")
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 10000)
}

export const signIn = (email, password) => post("/auth/login", { email, password })
export const signUp = (email, password) => post("/auth/register", { email, password })
export const currentUser = () => get("/auth/me")
export const deleteAccount = () => del("/auth/me")
export const forgetHistory = () => del("/history")
