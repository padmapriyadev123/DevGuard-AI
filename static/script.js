"use strict";
/* DevGuard AI dashboard bootstrap: navigation, hash router, header status, theme. Views live in static/js/*.js. */
(function () {
  const { h, s } = DG; const $ = (id) => document.getElementById(id);
  const ICON = { overview: "M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z", monitoring: "M3 12h4l3-8 4 16 3-8h4", incidents: "M12 3l10 18H2zM12 10v5M12 18v.01", diagnosis: "M9 3h6v4h4v6h-4v4H9v-4H5V7h4zM9 9h6v4H9z", fixes: "M14 7l3-3 3 3-3 3M4 20l10-10M7 17l-3 3", sandbox: "M9 3h6M10 3v6L4 20h16L14 9V3", recovery: "M12 21s-8-5-8-11a4 4 0 0 1 8-1 4 4 0 0 1 8 1c0 6-8 11-8 11zM9 11l2 2 4-4", analytics: "M4 20V10M10 20V4M16 20v-7M22 20H2", settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12l2-1-2-4-2 1-2-1-1-2H9L8 7 6 8 4 7 2 11l2 1v2l-2 1 2 4 2-1 2 1 1 2h4l1-2 2-1 2 1 2-4-2-1z", users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8" };
  const ORDER = ["overview", "monitoring", "incidents", "diagnosis", "fixes", "sandbox", "recovery", "analytics", "settings", "users"];
  const NAV = { overview: "Overview", monitoring: "Live Monitoring", incidents: "Incidents", diagnosis: "AI Diagnosis", fixes: "Suggested Fixes", sandbox: "Sandbox Testing", recovery: "Recovery Verification", analytics: "Analytics & Reports", settings: "Settings", users: "User Management" };
  const root = $("view"); let current = null;

  // ---- navigation
  const allowed = ORDER.filter((id) => DG.views[id] && (!DG.views[id].perm || DG.can(DG.views[id].perm)));
  $("nav").replaceChildren(...allowed.map((id) => h("a", { href: "#" + id, "data-id": id }, s("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }, s("path", { d: ICON[id] })), h("span", {}, NAV[id]))));
  const closeMenu = () => { document.body.classList.remove("nav-open"); $("menu").setAttribute("aria-expanded", "false"); };
  $("menu").addEventListener("click", () => { const o = document.body.classList.toggle("nav-open"); $("menu").setAttribute("aria-expanded", String(o)); }); $("scrim").addEventListener("click", closeMenu);

  // ---- router
  function route() {
    const parts = (location.hash.slice(1) || "overview").split("/").map(decodeURIComponent); const id = DG.views[parts[0]] ? parts[0] : "overview"; const view = DG.views[id];
    if (current && current.stop) current.stop(); current = null; root.replaceChildren(); closeMenu();
    document.querySelectorAll("#nav a").forEach((a) => { const on = a.dataset.id === id; a.classList.toggle("on", on); if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    $("title").textContent = view.title; document.title = view.title + " · DevGuard AI";
    if (view.perm && !DG.can(view.perm)) { root.append(DG.empty("Access denied", "Your role does not include this area. Ask an Admin if you need it.")); return; }
    try { current = view.render(root, parts) || null; } catch (e) { root.replaceChildren(DG.errorState(e)); }
    window.scrollTo(0, 0); if (document.activeElement === document.body) root.focus({ preventScroll: true });
  }
  window.addEventListener("hashchange", route);

  // ---- header status (shared across all pages)
  let monOn = null;
  async function status() {
    try {
      const m = await DG.get("/api/metrics"); monOn = m.monitoring; const up = m.app_health === "up" && !m.health_stale, down = m.app_health === "down";
      $("pillHealth").textContent = "App: " + (m.app_health === "unknown" ? "no data" : m.health_stale && m.app_health === "up" ? "stale" : m.app_health); $("pillHealth").className = "pill " + (up ? "ok" : down ? "bad" : "warn");
      $("pillMon").textContent = "Monitoring: " + (m.monitoring ? "on" : "off"); $("pillMon").className = "pill " + (m.monitoring ? "ok" : "warn");
      $("sideDot").className = "dot " + (up ? "ok" : down ? "bad" : "warn"); $("sideState").textContent = down ? "Application down" : up ? "Application healthy" : m.app_health === "unknown" ? "Waiting for data" : "Data is stale";
      $("btnStart").disabled = m.monitoring; $("btnStop").disabled = !m.monitoring;
    } catch (e) { /* DG.api already shows the offline indicator; keep the last known state */ }
  }
  const canMon = DG.can("monitoring.control"); $("btnStart").hidden = $("btnStop").hidden = !canMon;
  $("btnStart").addEventListener("click", (e) => DG.act(e.target, async () => { await DG.post("/api/monitor/start"); await status(); }, "Monitoring started"));
  $("btnStop").addEventListener("click", (e) => DG.act(e.target, async () => { await DG.post("/api/monitor/stop"); await status(); }, "Monitoring stopped"));

  // ---- user menu
  const ub = $("userBtn"), ud = $("userDrop"); const setDrop = (o) => { ud.hidden = !o; ub.setAttribute("aria-expanded", String(o)); };
  ub.addEventListener("click", (e) => { e.stopPropagation(); setDrop(ud.hidden); }); document.addEventListener("click", (e) => { if (!ud.contains(e.target)) setDrop(false); }); document.addEventListener("keydown", (e) => { if (e.key === "Escape") setDrop(false); });

  // ---- theme (remembered in this browser; falls back gracefully if storage is blocked)
  const apply = (t) => { document.documentElement.dataset.theme = t; };
  let saved = null; try { saved = localStorage.getItem("dg-theme"); } catch (e) { /* storage unavailable */ }
  apply(saved || (window.matchMedia && matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"));
  $("theme").addEventListener("click", () => { const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; apply(t); try { localStorage.setItem("dg-theme", t); } catch (e) { /* ignore */ } });

  route(); status(); setInterval(() => { if (!document.hidden) status(); }, 5000);
})();
