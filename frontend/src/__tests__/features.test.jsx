// @vitest-environment jsdom
// New in v3: source panel, accounts, background uploads, error boundary, history controls.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import App from "../App"
import ErrorBoundary from "../components/ErrorBoundary"

const enc = new TextEncoder()
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
const sse = events => new Response(new ReadableStream({
  start(controller) {
    events.forEach(e => controller.enqueue(enc.encode(e === "[DONE]" ? "data: [DONE]\n\n" : `data: ${JSON.stringify(e)}\n\n`)))
    controller.close()
  },
}), { status: 200 })

const DOCS = [{ name: "handbook.txt", pages: 1, chunks: 4, uploaded_at: "17 Dec 2026", summary: "" }]
const PASSAGE = "Employees must give 30 days notice before resigning from the company."
const CITED_ANSWER = [
  { type: "confidence", confidence: 80, from_cache: false },
  { type: "text", content: "Notice is 30 days [handbook.txt, Page 1]." },
  { type: "citations", citations: [{ doc: "handbook.txt", page: 1, status: "verified", confidence: 95, exact_quote: "30 days notice", reason: "Directly states it.", cited: true, passage: PASSAGE }] },
  "[DONE]",
]

let calls
function backend({ health = { auth_mode: "none", access_key_required: false }, validToken = "tok", docs = DOCS, extra = () => null } = {}) {
  calls = []
  vi.stubGlobal("fetch", vi.fn(async (url, options = {}) => {
    const path = String(url).replace("http://localhost:8000", "")
    calls.push({ path, options })
    const custom = extra(path, options)
    if (custom) return custom
    if (path === "/health") return json({ status: "ok", ...health })
    const bearer = options.headers?.Authorization
    if (health.auth_mode === "accounts" && !path.startsWith("/auth/login") && !path.startsWith("/auth/register") && bearer !== `Bearer ${validToken}`) return json({ detail: "Please sign in to continue." }, 401)
    if (path === "/auth/me" && options.method === "DELETE") return json({ message: "deleted" })
    if (path === "/auth/me") return json({ user: { id: "u1", email: "alice@example.com" } })
    if (path === "/stats") return json({ documents: docs, total_documents: docs.length, questions_asked: 2, comparisons_done: 0, reports_generated: 0, recent_questions: ["What is leave?"], indexed_chunks: 4, llm_configured: true })
    if (path === "/documents") return json({ documents: docs })
    if (path === "/history" && options.method === "DELETE") return json({ message: "cleared" })
    if (path === "/ask/stream") return sse(CITED_ANSWER)
    return json({ detail: `unexpected ${path}` }, 404)
  }))
}

beforeEach(() => {
  sessionStorage.clear(); localStorage.clear()
  Element.prototype.scrollIntoView = vi.fn()
  vi.stubGlobal("confirm", vi.fn(() => true))
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe("source panel", () => {
  it("opens the cited passage with the verified quote highlighted, and closes again", async () => {
    backend()
    render(<App />)
    fireEvent.click(await screen.findByRole("button", { name: "Chat" }))
    const box = await screen.findByLabelText("Your question")
    fireEvent.change(box, { target: { value: "Notice period?" } })
    fireEvent.keyDown(box, { key: "Enter" })
    await screen.findByRole("button", { name: "Ask" })          // the answer has finished (Stop turns back into Ask)
    fireEvent.click(await screen.findByRole("button", { name: /handbook\.txt · p\.1/ }))
    const panel = await screen.findByRole("region", { name: "Source: handbook.txt, page 1" })
    expect(within(panel).getByText("30 days notice").tagName).toBe("MARK")
    expect(panel.textContent).toContain(PASSAGE)
    expect(within(panel).getByText("Directly states it.")).toBeTruthy()
    fireEvent.click(within(panel).getByRole("button", { name: "Close source" }))
    expect(screen.queryByRole("region", { name: /Source:/ })).toBeNull()
  })
})

describe("accounts mode", () => {
  const accounts = { auth_mode: "accounts", access_key_required: false, registration_open: true }

  it("asks people to sign in, creates an account, and then sends the token with every request", async () => {
    backend({
      health: accounts,
      extra: (path, options) => path === "/auth/register" ? json({ token: "tok", user: { id: "u1", email: "alice@example.com" } }) : null,
    })
    render(<App />)
    fireEvent.click(await screen.findByRole("button", { name: "Create an account" }))
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "alice@example.com" } })
    fireEvent.change(screen.getByLabelText(/Password/), { target: { value: "a-good-password" } })
    fireEvent.click(screen.getByRole("button", { name: "Create account" }))
    expect(await screen.findByText("handbook.txt")).toBeTruthy()
    expect(screen.getByText("alice@example.com")).toBeTruthy()
    expect(localStorage.getItem("knowledgeai.token")).toBe("tok")
    expect(calls.find(c => c.path === "/stats").options.headers.Authorization).toBe("Bearer tok")
    expect(JSON.parse(calls.find(c => c.path === "/auth/register").options.body)).toEqual({ email: "alice@example.com", password: "a-good-password" })
  })

  it("shows the server's message for a wrong password and stays on the sign-in screen", async () => {
    backend({ health: accounts, extra: path => path === "/auth/login" ? json({ detail: "Incorrect email or password." }, 401) : null })
    render(<App />)
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "alice@example.com" } })
    fireEvent.change(screen.getByLabelText(/Password/), { target: { value: "wrong-password" } })
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByText("Incorrect email or password.")).toBeTruthy()
    expect(localStorage.getItem("knowledgeai.token")).toBeNull()
  })

  it("resumes a saved session, and sign-out wipes the token and the conversation", async () => {
    localStorage.setItem("knowledgeai.token", "tok")
    backend({ health: accounts })
    render(<App />)
    expect(await screen.findByText("handbook.txt")).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Chat" }))
    const box = await screen.findByLabelText("Your question")
    fireEvent.change(box, { target: { value: "Notice period?" } })
    fireEvent.keyDown(box, { key: "Enter" })
    await screen.findByText(/handbook\.txt · p\.1/)
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }))
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy()
    expect(localStorage.getItem("knowledgeai.token")).toBeNull()
    expect(screen.queryByText(/Notice is 30 days/)).toBeNull()
  })

  it("falls back to the sign-in screen when the saved token has expired", async () => {
    localStorage.setItem("knowledgeai.token", "old-token")
    backend({ health: accounts })
    render(<App />)
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy()
    expect(localStorage.getItem("knowledgeai.token")).toBeNull()
  })

  it("deletes the account and all data after confirmation", async () => {
    localStorage.setItem("knowledgeai.token", "tok")
    backend({ health: accounts })
    render(<App />)
    fireEvent.click(await screen.findByRole("button", { name: "Delete my account" }))
    await waitFor(() => expect(calls.some(c => c.path === "/auth/me" && c.options.method === "DELETE")).toBe(true))
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy()
    expect(localStorage.getItem("knowledgeai.token")).toBeNull()
  })

  it("hides the create-account option when sign-ups are closed", async () => {
    backend({ health: { ...accounts, registration_open: false } })
    render(<App />)
    await screen.findByRole("button", { name: "Sign in" })
    expect(screen.queryByRole("button", { name: "Create an account" })).toBeNull()
  })
})

describe("history and failures", () => {
  it("clears the recent-question history from the dashboard", async () => {
    backend()
    render(<App />)
    fireEvent.click(await screen.findByRole("button", { name: "Clear history" }))
    await waitFor(() => expect(calls.some(c => c.path === "/history" && c.options.method === "DELETE")).toBe(true))
  })

  it("contains a crash inside one screen instead of blanking the app", () => {
    const Bomb = () => { throw new Error("kaboom") }
    vi.spyOn(console, "error").mockImplementation(() => {})
    render(<ErrorBoundary label="the chat"><Bomb /></ErrorBoundary>)
    expect(screen.getByRole("alert").textContent).toContain("Something went wrong in the chat")
    expect(screen.getByText("kaboom")).toBeTruthy()
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy()
  })
})

describe("upload button", () => {
  class FakeXHR {
    constructor() { this.upload = { addEventListener: () => {} }; this.listeners = {}; FakeXHR.last = this }
    addEventListener(event, cb) { this.listeners[event] = cb }
    open() {}
    setRequestHeader() {}
    send() { queueMicrotask(() => { this.status = 202; this.responseText = JSON.stringify({ job_id: "j1" }); this.listeners.load() }) }
  }

  it("shows the server's processing stages, then refreshes the document list", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXHR)
    let polls = 0
    backend({
      extra: path => {
        if (path === "/uploads/j1") return ++polls === 1 ? json({ status: "processing", stage: "Embedding passages (8/8)", percent: 60 }) : json({ status: "done", result: { chunks: 8 } })
        return null
      },
    })
    const { container } = render(<App />)
    fireEvent.click(await screen.findByRole("button", { name: "Compare" }))
    const input = await waitFor(() => { const el = container.querySelector('input[type="file"]'); if (!el) throw new Error("no input"); return el })
    const before = calls.filter(c => c.path === "/documents").length
    fireEvent.change(input, { target: { files: [new File(["hello"], "notes.txt", { type: "text/plain" })] } })
    expect(await screen.findByText(/Embedding passages \(8\/8\)/)).toBeTruthy()
    await waitFor(() => expect(calls.filter(c => c.path === "/documents").length).toBeGreaterThan(before))
  })

  it("shows why an upload failed next to the button", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXHR)
    backend({ extra: path => path === "/uploads/j1" ? json({ status: "error", error: "This PDF is password-protected." }) : null })
    const { container } = render(<App />)
    fireEvent.click(await screen.findByRole("button", { name: "Compare" }))
    const input = await waitFor(() => { const el = container.querySelector('input[type="file"]'); if (!el) throw new Error("no input"); return el })
    fireEvent.change(input, { target: { files: [new File(["x"], "locked.pdf")] } })
    expect(await screen.findByText(/locked\.pdf: This PDF is password-protected\./)).toBeTruthy()
  })
})
