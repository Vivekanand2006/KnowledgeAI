import { useState } from "react"
import { get, setAccessKey, setToken, signIn, signUp } from "../api"
import { S } from "../styles"
import { Notice } from "./common"

function Shell({ children, onSubmit }) {
  return <div style={{ ...S.app, alignItems: "center", justifyContent: "center", padding: 16 }}>
    <form onSubmit={onSubmit} style={{ ...S.card, width: "100%", maxWidth: 380, marginBottom: 0 }}>
      <div style={{ ...S.logo, paddingTop: 0 }}><div style={S.dot} />KnowledgeAI</div>
      {children}
    </form>
  </div>
}

/** Shared passphrase screen (APP_ACCESS_KEY mode). */
export function Gate({ onUnlock }) {
  const [value, setValue] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError("")
    setAccessKey(value.trim())
    try {
      await get("/stats")
      onUnlock()
    } catch (err) {
      setAccessKey("")
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return <Shell onSubmit={submit}>
    <label htmlFor="access-key" style={S.lbl}>This workspace is protected. Enter the access key.</label>
    <input id="access-key" type="password" autoFocus autoComplete="current-password" value={value} onChange={event => setValue(event.target.value)} style={{ ...S.inp, marginBottom: 12 }} />
    <Notice>{error}</Notice>
    <button type="submit" disabled={busy || !value.trim()} style={{ ...S.btn(), width: "100%", opacity: busy || !value.trim() ? 0.6 : 1 }}>{busy ? "Checking…" : "Unlock"}</button>
  </Shell>
}

/** Sign in / create account (ENABLE_ACCOUNTS mode). Everyone sees only their own documents. */
export function AuthScreen({ registrationOpen, onSignedIn }) {
  const [mode, setMode] = useState("signin")
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const creating = mode === "signup"

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError("")
    try {
      const { token, user } = await (creating ? signUp : signIn)(email.trim(), password)
      setToken(token)
      onSignedIn(user)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return <Shell onSubmit={submit}>
    <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 12 }}>{creating ? "Create your account" : "Sign in"}</div>
    <label htmlFor="email" style={S.lbl}>Email</label>
    <input id="email" type="email" autoFocus autoComplete="email" required value={email} onChange={event => setEmail(event.target.value)} style={{ ...S.inp, marginBottom: 10 }} />
    <label htmlFor="password" style={S.lbl}>Password{creating ? " (at least 8 characters)" : ""}</label>
    <input id="password" type="password" autoComplete={creating ? "new-password" : "current-password"} required minLength={creating ? 8 : undefined} value={password} onChange={event => setPassword(event.target.value)} style={{ ...S.inp, marginBottom: 12 }} />
    <Notice>{error}</Notice>
    <button type="submit" disabled={busy || !email.trim() || !password} style={{ ...S.btn(), width: "100%", opacity: busy || !email.trim() || !password ? 0.6 : 1 }}>
      {busy ? "Please wait…" : creating ? "Create account" : "Sign in"}
    </button>
    {(registrationOpen || creating) && <button type="button" onClick={() => { setMode(creating ? "signin" : "signup"); setError("") }} style={{ ...S.btn("secondary"), width: "100%", marginTop: 8 }}>
      {creating ? "I already have an account" : "Create an account"}
    </button>}
    <div style={{ marginTop: 12, fontSize: 11, color: "#9ca3af", lineHeight: 1.5 }}>Your documents are private to your account.</div>
  </Shell>
}
