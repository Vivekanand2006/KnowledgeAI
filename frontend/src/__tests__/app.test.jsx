// @vitest-environment jsdom
// Drives the real <App/> in a simulated browser against a mocked backend.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import App from "../App"

const enc = new TextEncoder()
const jsonResponse = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
const sse = events => new Response(new ReadableStream({
  start(controller) {
    events.forEach(e => controller.enqueue(enc.encode(e === "[DONE]" ? "data: [DONE]\n\n" : `data: ${JSON.stringify(e)}\n\n`)))
    controller.close()
  },
}), { status: 200, headers: { "Content-Type": "text/event-stream" } })

const DOCS = [{ name: "handbook.txt", pages: 1, chunks: 4, uploaded_at: "17 Dec 2026, 10:00", summary: "A short summary." }]
const ANSWER = [
  { type: "confidence", confidence: 82, from_cache: false },
  { type: "text", content: "The notice period is **30 days** " },
  { type: "text", content: "[handbook.txt, Page 1]." },
  { type: "citations", citations: [{ doc: "handbook.txt", page: 1, status: "verified", confidence: 95, exact_quote: "30 days", reason: "ok", cited: true }] },
  "[DONE]",
]

let calls
function backend({ accessKey = "", docs = DOCS, ask = () => sse(ANSWER) } = {}) {
  calls = []
  vi.stubGlobal("fetch", vi.fn(async (url, options = {}) => {
    const path = String(url).replace("http://localhost:8000", "")
    calls.push({ path, options })
    const supplied = options.headers?.["X-Access-Key"]
    if (path !== "/health" && accessKey && supplied !== accessKey) return jsonResponse({ detail: "A valid access key is required." }, 401)
    if (path === "/health") return jsonResponse({ status: "ok", access_key_required: Boolean(accessKey), documents: docs.length })
    if (path === "/stats") return jsonResponse({ documents: docs, total_documents: docs.length, questions_asked: 7, comparisons_done: 1, reports_generated: 2, recent_questions: ["What is leave?"], indexed_chunks: 9, llm_configured: true })
    if (path === "/documents") return jsonResponse({ documents: docs })
    if (path.startsWith("/documents/") && options.method === "DELETE") return jsonResponse({ message: "deleted" })
    if (path === "/ask/stream") return ask(options)
    if (path === "/report") return jsonResponse({ report: "## Summary\n- First point", source: "handbook.txt", type: "summary", pdf_filename: "report_20261217_101500_ab12cd.pdf" })
    if (path.startsWith("/report/download/")) return new Response(new Blob(["%PDF-1.4"], { type: "application/pdf" }), { status: 200 })
    return jsonResponse({ detail: `unexpected ${path}` }, 404)
  }))
}

beforeEach(() => {
  sessionStorage.clear()
  Element.prototype.scrollIntoView = vi.fn()
  vi.stubGlobal("confirm", vi.fn(() => true))
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const openChat = async () => { fireEvent.click(await screen.findByRole("button", { name: "Chat" })) }
const ask = async text => {
  const box = await screen.findByLabelText("Your question")
  fireEvent.change(box, { target: { value: text } })
  fireEvent.keyDown(box, { key: "Enter" })
}

describe("App", () => {
  it("shows dashboard numbers and the document list", async () => {
    backend()
    render(<App />)
    expect(await screen.findByText("handbook.txt")).toBeTruthy()
    expect(screen.getByText("7")).toBeTruthy()            // questions asked
    expect(screen.getByText("A short summary.")).toBeTruthy()
  })

  it("removes a document after confirmation", async () => {
    backend()
    render(<App />)
    fireEvent.click(await screen.findByRole("button", { name: "Remove handbook.txt" }))
    await waitFor(() => expect(calls.some(c => c.path === "/documents/handbook.txt" && c.options.method === "DELETE")).toBe(true))
  })

  it("streams a formatted answer with a citation tag and a match score", async () => {
    backend()
    render(<App />)
    await openChat()
    await ask("What is the notice period?")
    const bold = await screen.findByText("30 days")
    expect(bold.tagName).toBe("STRONG")
    expect(await screen.findByText(/handbook\.txt · p\.1/)).toBeTruthy()
    expect(await screen.findByText(/82% match/)).toBeTruthy()
    const body = JSON.parse(calls.find(c => c.path === "/ask/stream").options.body)
    expect(body).toMatchObject({ question: "What is the notice period?", chat_history: [], doc_name: null })
  })

  it("keeps the conversation when switching tabs and sends it as history", async () => {
    backend()
    render(<App />)
    await openChat()
    await ask("What is the notice period?")
    await screen.findByText(/82% match/)
    fireEvent.click(screen.getByRole("button", { name: "Dashboard" }))
    fireEvent.click(screen.getByRole("button", { name: "Chat" }))
    expect(screen.getAllByText(/What is the notice period\?/).length).toBeGreaterThan(0)
    await ask("And for managers?")
    await waitFor(() => expect(calls.filter(c => c.path === "/ask/stream")).toHaveLength(2))
    const second = JSON.parse(calls.filter(c => c.path === "/ask/stream")[1].options.body)
    expect(second.chat_history.map(m => m.role)).toEqual(["user", "assistant"])
  })

  it("scopes a question to one document", async () => {
    backend()
    render(<App />)
    await openChat()
    fireEvent.change(await screen.findByLabelText("Search in:"), { target: { value: "handbook.txt" } })
    await ask("Notice period?")
    await waitFor(() => expect(calls.some(c => c.path === "/ask/stream")).toBe(true))
    expect(JSON.parse(calls.find(c => c.path === "/ask/stream").options.body).doc_name).toBe("handbook.txt")
  })

  it("can stop a running answer and keeps the partial text", async () => {
    backend({
      ask: options => new Response(new ReadableStream({
        start(controller) {
          controller.enqueue(enc.encode(`data: ${JSON.stringify({ type: "text", content: "Partial answer" })}\n\n`))
          options.signal.addEventListener("abort", () => controller.error(new DOMException("Aborted", "AbortError")))
        },
      }), { status: 200 }),
    })
    render(<App />)
    await openChat()
    await ask("Long question")
    await screen.findByText(/Partial answer/)
    fireEvent.click(screen.getByRole("button", { name: /Stop/ }))
    expect(await screen.findByText(/stopped/)).toBeTruthy()
    expect(screen.getByText(/Partial answer/)).toBeTruthy()
    expect(screen.getByRole("button", { name: "Ask" })).toBeTruthy()      // ready for the next question
  })

  it("shows server errors with a working Retry", async () => {
    let attempt = 0
    backend({ ask: () => (++attempt === 1 ? sse([{ type: "error", content: "The AI service is busy." }, "[DONE]"]) : sse(ANSWER)) })
    render(<App />)
    await openChat()
    await ask("What is the notice period?")
    expect(await screen.findByText(/The AI service is busy\./)).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    expect(await screen.findByText(/82% match/)).toBeTruthy()
    expect(screen.queryByText(/The AI service is busy\./)).toBeNull()
    expect(calls.filter(c => c.path === "/ask/stream")).toHaveLength(2)
  })

  it("asks for the access key and unlocks with the right one", async () => {
    backend({ accessKey: "s3cret" })
    render(<App />)
    const field = await screen.findByLabelText(/Enter the access key/)
    fireEvent.change(field, { target: { value: "wrong" } })
    fireEvent.click(screen.getByRole("button", { name: "Unlock" }))
    expect(await screen.findByText(/valid access key is required/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText(/Enter the access key/), { target: { value: "s3cret" } })
    fireEvent.click(screen.getByRole("button", { name: "Unlock" }))
    expect(await screen.findByText("handbook.txt")).toBeTruthy()
    expect(sessionStorage.getItem("knowledgeai.accessKey")).toBe("s3cret")
  })

  it("generates a report and downloads the PDF with the key in a header, not the URL", async () => {
    backend({ accessKey: "s3cret" })
    sessionStorage.setItem("knowledgeai.accessKey", "s3cret")
    URL.createObjectURL = vi.fn(() => "blob:fake")
    URL.revokeObjectURL = vi.fn()
    HTMLAnchorElement.prototype.click = vi.fn()
    render(<App />)
    fireEvent.click(await screen.findByRole("button", { name: "Reports" }))
    await screen.findByText("handbook.txt", { selector: "option" })
    fireEvent.click(screen.getByRole("button", { name: "Generate report" }))
    expect(await screen.findByText("First point")).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: /Download PDF/ }))
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled())
    const download = calls.find(c => c.path.startsWith("/report/download/"))
    expect(download.path).not.toContain("s3cret")
    expect(download.options.headers["X-Access-Key"]).toBe("s3cret")
  })

  it("explains when the backend is unreachable", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch") }))
    render(<App />)
    expect(await screen.findByText(/Cannot reach the server/)).toBeTruthy()
  })
})
