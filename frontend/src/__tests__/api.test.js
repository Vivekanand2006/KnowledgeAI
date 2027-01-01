import { afterEach, describe, expect, it, vi } from "vitest"

// api.js reads window/sessionStorage; provide the minimum browser surface in Node.
const store = {}
globalThis.sessionStorage = { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v }, removeItem: k => { delete store[k] } }
globalThis.window = { dispatchEvent: vi.fn(), setTimeout: (...args) => setTimeout(...args) }
globalThis.localStorage = { getItem: k => store["ls:" + k] ?? null, setItem: (k, v) => { store["ls:" + k] = v }, removeItem: k => { delete store["ls:" + k] } }
globalThis.Event = class { constructor(type) { this.type = type } }

const { streamAsk, requestJson, setAccessKey, setToken, uploadDocument } = await import("../api.js")

const sse = chunks => new Response(new ReadableStream({
  start(controller) { chunks.forEach(c => controller.enqueue(new TextEncoder().encode(c))); controller.close() },
}), { status: 200, headers: { "Content-Type": "text/event-stream" } })

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); setAccessKey(""); setToken("") })

describe("streamAsk", () => {
  it("parses events even when they are split across network chunks", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(sse([
      'data: {"type":"confidence","confidence":80,"from_cache":false}\n\ndata: {"type":"te',
      'xt","content":"Hello"}\n\ndata: {"type":"citations","citations":[]}\n\ndata: [DONE]\n\n',
    ])))
    const events = []
    await streamAsk({ question: "q", history: [], onEvent: e => events.push(e) })
    expect(events.map(e => e.type)).toEqual(["confidence", "text", "citations"])
    expect(events[1].content).toBe("Hello")
  })

  it("turns HTTP errors into readable messages", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "No documents uploaded yet." }), { status: 400 })))
    await expect(streamAsk({ question: "q", history: [], onEvent() {} })).rejects.toThrow("No documents uploaded yet.")
  })

  it("sends the access key header when one is set", async () => {
    setAccessKey("s3cret")
    const fetchMock = vi.fn().mockResolvedValue(sse(["data: [DONE]\n\n"]))
    vi.stubGlobal("fetch", fetchMock)
    await streamAsk({ question: "q", history: [], onEvent() {} })
    expect(fetchMock.mock.calls[0][1].headers["X-Access-Key"]).toBe("s3cret")
  })
})

describe("requestJson", () => {
  it("formats FastAPI validation errors and reports 401 to the app", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: [{ msg: "Field required" }] }), { status: 422 })))
    await expect(requestJson("/x")).rejects.toThrow("Field required")
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "A valid access key is required." }), { status: 401 })))
    await expect(requestJson("/x")).rejects.toThrow("access key")
    expect(window.dispatchEvent).toHaveBeenCalled()
  })

  it("explains network failures", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")))
    await expect(requestJson("/x")).rejects.toThrow("Cannot reach the server")
  })
})


// ── background-job uploads ───────────────────────────────────────────────────
class FakeXHR {
  static reply = { status: 202, body: { job_id: "job1", filename: "a.txt" } }
  static last = null
  constructor() { this.upload = { addEventListener: (_, cb) => { this.onProgress = cb } }; this.listeners = {}; this.headers = {}; FakeXHR.last = this }
  addEventListener(event, cb) { this.listeners[event] = cb }
  open(method, url) { this.method = method; this.url = url }
  setRequestHeader(name, value) { this.headers[name] = value }
  send() {
    queueMicrotask(() => {
      this.onProgress?.({ lengthComputable: true, loaded: 50, total: 100 })
      this.status = FakeXHR.reply.status
      this.responseText = JSON.stringify(FakeXHR.reply.body)
      this.listeners.load?.()
    })
  }
}

const json = (body, status = 200) => new Response(JSON.stringify(body), { status })

describe("uploadDocument", () => {
  it("sends the file, then follows the server's processing stages to the result", async () => {
    FakeXHR.reply = { status: 202, body: { job_id: "job1", filename: "a.txt" } }
    vi.stubGlobal("XMLHttpRequest", FakeXHR)
    setToken("tok123")
    const polls = [
      json({ status: "processing", stage: "Embedding passages (32/40)", percent: 50 }),
      json({ status: "done", stage: "Done", percent: 100, result: { chunks: 4 } }),
    ]
    vi.stubGlobal("fetch", vi.fn(async () => polls.shift()))
    const seen = []
    const result = await uploadDocument(new Blob(["x"]), stage => seen.push(stage.label), { pollMs: 1 })
    expect(result).toEqual({ chunks: 4 })
    expect(seen).toContain("Uploading 50%")
    expect(seen).toContain("Embedding passages (32/40)")
    expect(FakeXHR.last.url).toContain("/uploads")
    expect(FakeXHR.last.headers.Authorization).toBe("Bearer tok123")
  })

  it("reports a processing failure with the server's reason", async () => {
    FakeXHR.reply = { status: 202, body: { job_id: "job2" } }
    vi.stubGlobal("XMLHttpRequest", FakeXHR)
    vi.stubGlobal("fetch", vi.fn(async () => json({ status: "error", error: "This file could not be read." })))
    await expect(uploadDocument(new Blob(["x"]), () => {}, { pollMs: 1 })).rejects.toThrow("could not be read")
  })

  it("surfaces an immediate rejection such as an unsupported file type", async () => {
    FakeXHR.reply = { status: 415, body: { detail: "Unsupported file type." } }
    vi.stubGlobal("XMLHttpRequest", FakeXHR)
    await expect(uploadDocument(new Blob(["x"]), () => {})).rejects.toThrow("Unsupported file type.")
  })
})
