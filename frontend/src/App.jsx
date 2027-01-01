import { useEffect, useState } from "react"
import { clearSession, currentUser, deleteAccount, get, getAccessKey, getToken } from "./api"
import { AuthScreen, Gate } from "./components/AuthScreens"
import Chat from "./components/Chat"
import Compare from "./components/Compare"
import Dashboard from "./components/Dashboard"
import ErrorBoundary from "./components/ErrorBoundary"
import Reports from "./components/Reports"
import { EXTRA_CSS, RESPONSIVE_CSS, S } from "./styles"

const TABS = [
  { id: "dashboard", label: "Dashboard", icon: "📊" },
  { id: "chat", label: "Chat", icon: "💬" },
  { id: "compare", label: "Compare", icon: "⚖️" },
  { id: "reports", label: "Reports", icon: "📋" },
]
const TITLES = { dashboard: "Dashboard", chat: "Document chat", compare: "Document comparison", reports: "Report generator" }

export default function App() {
  const [tab, setTab] = useState("dashboard")
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [auth, setAuth] = useState("checking")      // checking | locked | ready
  const [health, setHealth] = useState({})
  const [user, setUser] = useState(null)             // accounts mode only
  const [messages, setMessages] = useState([])       // kept here so the conversation survives switching tabs

  useEffect(() => {
    let cancelled = false
    async function start() {
      let info = {}
      try { info = await get("/health") } catch { if (!cancelled) setAuth("ready"); return }   // backend down: pages show their own error
      if (cancelled) return
      setHealth(info)
      if (info.auth_mode === "accounts") {
        if (!getToken()) return setAuth("locked")
        try { setUser((await currentUser()).user); setAuth("ready") } catch { clearSession(); setAuth("locked") }
      } else {
        setAuth(info.access_key_required && !getAccessKey() ? "locked" : "ready")
      }
    }
    start()
    const onAuthRequired = () => { clearSession(); setUser(null); setMessages([]); setAuth("locked") }
    window.addEventListener("ka-auth-required", onAuthRequired)
    return () => { cancelled = true; window.removeEventListener("ka-auth-required", onAuthRequired) }
  }, [])

  function signOut() {
    clearSession()
    setUser(null)
    setMessages([])
    setTab("dashboard")
    setAuth("locked")
  }

  async function removeAccount() {
    if (!window.confirm("Delete your account and ALL of your documents, history and reports? This cannot be undone.")) return
    try { await deleteAccount() } catch (err) { return window.alert(err.message) }
    signOut()
  }

  if (auth === "checking") return <div style={{ ...S.app, alignItems: "center", justifyContent: "center", color: "#6b7280" }}>Connecting to KnowledgeAI…<style>{RESPONSIVE_CSS}</style></div>
  if (auth === "locked") {
    return <ErrorBoundary label="the sign-in screen">
      {health.auth_mode === "accounts"
        ? <AuthScreen registrationOpen={health.registration_open} onSignedIn={signedIn => { setUser(signedIn); setMessages([]); setAuth("ready") }} />
        : <Gate onUnlock={() => setAuth("ready")} />}
      <style>{RESPONSIVE_CSS}{EXTRA_CSS}</style>
    </ErrorBoundary>
  }

  return <>
    <div className="ka-app" style={S.app}>
      {mobileNavOpen && <button className="ka-nav-backdrop" aria-label="Close navigation" onClick={() => setMobileNavOpen(false)} />}
      <aside className={`ka-sidebar${mobileNavOpen ? " ka-sidebar-open" : ""}`} style={S.side} aria-label="Main navigation">
        <div style={S.logo}><div style={S.dot} />KnowledgeAI</div>
        {TABS.map(item => <button key={item.id} aria-current={tab === item.id ? "page" : undefined} onClick={() => { setTab(item.id); setMobileNavOpen(false) }} style={S.nav(tab === item.id)}><span aria-hidden="true">{item.icon}</span>{item.label}</button>)}
        <div style={{ marginTop: "auto", fontSize: 11, color: "#9ca3af", lineHeight: 1.9 }}>Hybrid search<br />Follow-up aware<br />Source verification<br />Live streaming<br />PDF reports</div>
        {user && <div style={{ fontSize: 11, color: "#6b7280", margin: "10px 0 2px", overflowWrap: "anywhere" }} title={user.email}>Signed in as<br /><strong>{user.email}</strong></div>}
        {(user || getAccessKey()) && <button onClick={signOut} style={{ ...S.nav(false), marginTop: 4 }}>{user ? "Sign out" : "🔒 Lock"}</button>}
        {user && <button onClick={removeAccount} style={{ ...S.nav(false), fontSize: 12, color: "#b91c1c" }}>Delete my account</button>}
      </aside>
      <div className="ka-main" style={S.main}>
        <div className="ka-header" style={{ ...S.hdr, display: "flex", alignItems: "center", gap: 12 }}>
          <button className="ka-mobile-menu-button" onClick={() => setMobileNavOpen(true)} aria-label="Open navigation">☰</button>
          <h1 style={{ margin: 0, fontSize: "inherit", fontWeight: "inherit" }}>{TITLES[tab]}</h1>
        </div>
        {tab === "dashboard" && <ErrorBoundary label="the dashboard"><Dashboard /></ErrorBoundary>}
        {/* The chat stays mounted (just hidden) so an answer that is still streaming is not lost. */}
        <div style={{ display: tab === "chat" ? "flex" : "none", flex: 1, minHeight: 0, flexDirection: "column" }}>
          <ErrorBoundary label="the chat"><Chat active={tab === "chat"} messages={messages} setMessages={setMessages} /></ErrorBoundary>
        </div>
        {tab === "compare" && <ErrorBoundary label="comparison"><Compare active /></ErrorBoundary>}
        {tab === "reports" && <ErrorBoundary label="reports"><Reports active /></ErrorBoundary>}
      </div>
    </div>
    <style>{RESPONSIVE_CSS}{EXTRA_CSS}</style>
  </>
}
