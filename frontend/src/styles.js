// Styles extracted from the original single-file UI so every page shares them.

export const S = {
  app: { display: "flex", height: "100vh", fontFamily: "system-ui,sans-serif", background: "#f9fafb", color: "#111827" },
  side: { width: 220, flexShrink: 0, background: "#fff", borderRight: "1px solid #e5e7eb", display: "flex", flexDirection: "column", padding: 16, gap: 4 },
  logo: { fontSize: 16, fontWeight: 700, color: "#111827", padding: "8px 0 16px", display: "flex", alignItems: "center", gap: 8 },
  dot: { width: 8, height: 8, borderRadius: "50%", background: "#2563eb" },
  nav: active => ({ display: "flex", alignItems: "center", gap: 10, padding: "9px 12px", borderRadius: 8, border: "none", cursor: "pointer", fontSize: 13, fontWeight: 500, textAlign: "left", width: "100%", background: active ? "#eff6ff" : "transparent", color: active ? "#2563eb" : "#6b7280" }),
  main: { flex: 1, minWidth: 0, display: "flex", flexDirection: "column", overflow: "hidden" },
  hdr: { padding: "14px 24px", borderBottom: "1px solid #e5e7eb", background: "#fff", fontSize: 15, fontWeight: 600 },
  body: { flex: 1, overflowY: "auto", padding: 24 },
  card: { background: "#fff", border: "1px solid #e5e7eb", borderRadius: 12, padding: 20, marginBottom: 16 },
  lbl: { fontSize: 12, color: "#6b7280", marginBottom: 4, display: "block" },
  inp: { width: "100%", padding: "9px 12px", borderRadius: 8, border: "1px solid #d1d5db", fontSize: 13, outline: "none", boxSizing: "border-box" },
  btn: (variant = "primary") => ({ padding: "9px 18px", borderRadius: 8, border: "none", cursor: "pointer", fontSize: 13, fontWeight: 500, background: variant === "primary" ? "#2563eb" : variant === "danger" ? "#dc2626" : "#f3f4f6", color: variant === "primary" || variant === "danger" ? "#fff" : "#374151" }),
  tag: (bg = "#eff6ff", color = "#2563eb") => ({ fontSize: 11, padding: "3px 9px", borderRadius: 20, background: bg, color, fontWeight: 500, display: "inline-flex", alignItems: "center", gap: 4 }),
  grid: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(160px,1fr))", gap: 12, marginBottom: 20 },
  stat: { background: "#fff", border: "1px solid #e5e7eb", borderRadius: 10, padding: 16, textAlign: "center" },
  error: { background: "#fef2f2", border: "1px solid #fecaca", borderRadius: 8, padding: 10, color: "#b91c1c", fontSize: 13, marginBottom: 12 },
}

export const CITATION_STYLES = {
  verified: { bg: "#f0fdf4", color: "#15803d", icon: "✓" },
  partial: { bg: "#fefce8", color: "#854d0e", icon: "⚠" },
  incorrect: { bg: "#fef2f2", color: "#b91c1c", icon: "✗" },
  unrelated: { bg: "#f5f3ff", color: "#6d28d9", icon: "?" },
  unverified: { bg: "#f3f4f6", color: "#6b7280", icon: "~" },
}

export const RESPONSIVE_CSS = `
  *, *::before, *::after { box-sizing: border-box; }
  html, body, #root { width: 100%; min-width: 0; min-height: 100%; margin: 0; }
  body { overflow: hidden; }
  button, input, select, textarea { font: inherit; }
  button { touch-action: manipulation; }
  .ka-app { width: 100%; height: 100vh !important; height: 100dvh !important; min-height: 0; overflow: hidden; }
  .ka-sidebar { min-width: 0; height: 100%; overflow-y: auto; overscroll-behavior: contain; }
  .ka-main { min-width: 0 !important; min-height: 0; height: 100%; overflow: hidden; }
  .ka-page-content { width: 100%; min-width: 0; overflow-y: auto; overflow-x: hidden; }
  .ka-chat { width: 100%; min-width: 0; min-height: 0; }
  .ka-chat-toolbar { min-width: 0; flex-shrink: 0; }
  .ka-doc-tags { display: contents; }
  .ka-chat-actions { flex-shrink: 0; }
  .ka-chat-messages { min-width: 0; overflow-x: hidden; overflow-wrap: anywhere; overscroll-behavior: contain; }
  .ka-chat-bubble-content { min-width: 0; overflow-wrap: anywhere; word-break: break-word; }
  .ka-chat-composer { min-width: 0; flex-shrink: 0; padding-bottom: max(10px, env(safe-area-inset-bottom)); }
  .ka-chat-input { min-width: 0 !important; }
  .ka-mobile-menu-button, .ka-nav-backdrop { display: none; }
  .ka-card { min-width: 0; overflow-wrap: anywhere; }
  @media (max-width: 768px) {
    .ka-app { position: relative; }
    .ka-sidebar {
      position: fixed !important;
      inset: 0 auto 0 0;
      width: min(82vw, 290px) !important;
      max-width: 290px;
      height: 100vh !important;
      height: 100dvh !important;
      z-index: 1002;
      flex: 0 0 auto !important;
      padding: 16px !important;
      background: #fff;
      box-shadow: 8px 0 28px rgba(15, 23, 42, .16);
      transform: translateX(-105%);
      visibility: hidden;
      transition: transform .22s ease, visibility .22s ease;
    }
    .ka-sidebar.ka-sidebar-open { transform: translateX(0); visibility: visible; }
    .ka-nav-backdrop {
      display: block;
      position: fixed;
      inset: 0;
      width: 100%;
      height: 100vh;
      height: 100dvh;
      padding: 0;
      border: 0;
      border-radius: 0;
      z-index: 1001;
      background: rgba(15, 23, 42, .42);
    }
    .ka-main { width: 100% !important; max-width: 100%; flex: 1 1 0 !important; }
    .ka-header { min-height: 54px; padding: 9px 13px !important; gap: 10px !important; font-size: 15px !important; }
    .ka-mobile-menu-button {
      display: inline-flex !important;
      align-items: center;
      justify-content: center;
      flex: 0 0 36px;
      width: 36px;
      height: 36px;
      padding: 0;
      border: 0;
      border-radius: 9px;
      background: #eff6ff;
      color: #2563eb;
      font-size: 21px;
      cursor: pointer;
    }
    .ka-page-content { padding: 12px !important; }
    .ka-card { padding: 14px !important; margin-bottom: 12px !important; }
    .ka-chat-toolbar { padding: 10px 12px !important; gap: 8px !important; align-items: flex-start !important; }
    .ka-doc-label { padding-top: 5px; }
    .ka-doc-tags { display: flex; flex: 1 1 calc(100% - 55px); min-width: 0; flex-wrap: wrap; gap: 5px; }
    .ka-doc-tags .ka-tag { max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
    .ka-chat-actions { display: flex; width: 100%; margin-left: 0 !important; justify-content: flex-end; flex-wrap: wrap; }
    .ka-chat-actions button, .ka-chat-actions label { max-width: 100%; }
    .ka-chat-messages { padding: 12px !important; gap: 12px !important; }
    .ka-chat-bubble-content { max-width: min(94%, 800px) !important; padding: 10px 12px !important; font-size: 14px !important; line-height: 1.6 !important; }
    .ka-chat-composer { padding: 10px !important; padding-bottom: max(10px, env(safe-area-inset-bottom)) !important; gap: 7px !important; align-items: center; }
    .ka-chat-input { width: 0; flex: 1 1 auto; min-height: 42px; padding: 10px !important; font-size: 16px !important; }
    .ka-chat-composer > button { flex: 0 0 auto; padding: 10px 13px !important; white-space: nowrap; }
    .ka-page-content div[style*="grid-template-columns"] { grid-template-columns: minmax(0, 1fr) !important; }
    .ka-page-content select, .ka-page-content input { max-width: 100%; min-width: 0; }
  }
  @media (max-width: 420px) {
    .ka-header { font-size: 14px !important; }
    .ka-chat-toolbar { padding: 9px !important; }
    .ka-chat-actions { justify-content: flex-start; }
    .ka-chat-actions button, .ka-chat-actions label { padding-left: 10px !important; padding-right: 10px !important; font-size: 11px !important; }
    .ka-chat-messages { padding: 10px !important; }
    .ka-chat-bubble-content { max-width: 96% !important; }
    .ka-page-content { padding: 10px !important; }
    .ka-card { padding: 12px !important; }
  }
  @media (prefers-reduced-motion: reduce) {
    .ka-sidebar { transition: none; }
  }
`

// Extra rules: keyboard focus, markdown content, and small refinements.
export const EXTRA_CSS = `
  :focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; }
  button:disabled { cursor: not-allowed; }
  .ka-md { font-size: inherit; line-height: inherit; overflow-wrap: anywhere; }
  .ka-md > * { margin: 0 0 8px; }
  .ka-md > *:last-child { margin-bottom: 0; }
  .ka-md h4, .ka-md h5 { font-size: 13px; font-weight: 700; margin-top: 12px; color: #111827; }
  .ka-md ul, .ka-md ol { padding-left: 20px; }
  .ka-md li { margin: 2px 0; }
  .ka-md pre { background: #f3f4f6; padding: 10px 12px; border-radius: 8px; overflow-x: auto; font-size: 12px; }
  .ka-md code { background: #f3f4f6; padding: 1px 5px; border-radius: 4px; font-size: 12px; }
  .ka-md .ka-table-wrap { overflow-x: auto; }
  .ka-md table { border-collapse: collapse; font-size: 12px; }
  .ka-md th, .ka-md td { border: 1px solid #e5e7eb; padding: 5px 9px; text-align: left; }
  .ka-md th { background: #f9fafb; }
  .ka-md .ka-cite { display: inline-block; font-size: 11px; background: #eff6ff; color: #1d4ed8; padding: 0 6px; border-radius: 10px; white-space: nowrap; }
  .ka-bubble-user .ka-md code { background: rgba(255,255,255,.2); }
  .ka-bubble-user .ka-md .ka-cite { background: rgba(255,255,255,.2); color: #fff; }
  @media (prefers-reduced-motion: reduce) { * { animation-duration: .01ms !important; } }
`
