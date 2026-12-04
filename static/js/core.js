"use strict";
/* DevGuard AI dashboard: core helpers. Every piece of UI is built with h()/s() using text nodes (never innerHTML), so data from
   the server (error messages, log text, user names) can never inject markup. */
const DG = (window.DG = {});
(function () {
  const BOOT = JSON.parse(document.getElementById("boot").textContent);
  DG.me = BOOT.user; DG.perms = new Set(BOOT.permissions); DG.can = (p) => DG.perms.has(p);
  const SVGNS = "http://www.w3.org/2000/svg";
  function add(el, kids) { for (const k of kids) { if (k == null || k === false) continue; if (Array.isArray(k)) add(el, k); else el.appendChild(k instanceof Node ? k : document.createTextNode(String(k))); } }
  function build(el, attrs, kids) {
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.setAttribute("class", v); else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (v === true) el.setAttribute(k, ""); else el.setAttribute(k, String(v));
    }
    add(el, kids); return el;
  }
  // Make replaceChildren()/append() accept arrays, null/false (skipped) and plain strings exactly like h() does, so views can pass
  // conditionals and .map() results without surprises (the native methods would print "null" or "[object HTMLElement]").
  for (const m of ["replaceChildren", "append"]) {
    const native = Element.prototype[m];
    Element.prototype[m] = function (...kids) { const f = document.createDocumentFragment(); add(f, kids); return native.call(this, f); };
  }
  DG.h = (tag, attrs, ...kids) => build(document.createElement(tag), attrs, kids);
  DG.s = (tag, attrs, ...kids) => build(document.createElementNS(SVGNS, tag), attrs, kids);
  const h = DG.h;

  // ---------- formatting ----------
  const p2 = (n) => String(n).padStart(2, "0");
  DG.time = (ts) => { if (!ts) return "-"; const d = new Date(ts * 1000); return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`; };
  DG.clock = (ts) => { const d = new Date(ts * 1000); return `${p2(d.getHours())}:${p2(d.getMinutes())}`; };
  DG.ago = (ts) => { if (!ts) return "-"; const s = Math.max(0, Date.now() / 1000 - ts); if (s < 5) return "just now"; if (s < 60) return Math.round(s) + "s ago"; if (s < 3600) return Math.round(s / 60) + "m ago"; if (s < 86400) return Math.round(s / 3600) + "h ago"; return Math.round(s / 86400) + "d ago"; };
  DG.dur = (s) => { if (s == null) return "-"; s = Math.round(s); if (s < 60) return s + "s"; const m = Math.floor(s / 60); if (m < 60) return m + "m " + (s % 60) + "s"; const hr = Math.floor(m / 60); if (hr < 48) return hr + "h " + (m % 60) + "m"; return Math.floor(hr / 24) + "d " + (hr % 24) + "h"; };
  DG.num = (n, d = 0) => (n == null ? "-" : Number(n).toLocaleString(undefined, { maximumFractionDigits: d }));
  DG.pct = (n, d = 1) => (n == null ? "-" : Number(n).toFixed(d) + "%");
  DG.ms = (n) => (n == null ? "-" : (n >= 1000 ? (n / 1000).toFixed(2) + " s" : Number(n).toFixed(n < 10 ? 1 : 0) + " ms"));
  DG.cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : "");

  // ---------- labels / badges ----------
  DG.STATUS = { DETECTED: "Detected", INVESTIGATING: "Investigating", FIX_PROPOSED: "Fix proposed", AWAITING_APPROVAL: "Fix ready for sandbox test", TESTING: "Testing in sandbox", VERIFICATION: "Verifying in sandbox", RESOLVED: "Resolved", FAILED: "Fix failed", NEEDS_REVIEW: "Needs manual review" };
  DG.STATUS_CLASS = { DETECTED: "blue", INVESTIGATING: "blue", FIX_PROPOSED: "blue", AWAITING_APPROVAL: "amber", TESTING: "blue", VERIFICATION: "blue", RESOLVED: "green", FAILED: "red", NEEDS_REVIEW: "amber" };
  DG.badge = (text, cls, title) => h("span", { class: "badge " + (cls || ""), title }, text);
  DG.sev = (s) => h("span", { class: "badge sev-" + s }, DG.cap(s));
  DG.status = (s) => DG.badge(DG.STATUS[s] || s, DG.STATUS_CLASS[s]);
  DG.prodBadge = (inc) => (inc.production_status === "recovered" ? DG.badge("Live app verified", "green", "The real application was checked and is healthy") : inc.production_status === "still_failing" ? DG.badge("Live app still failing", "red") : inc.status === "RESOLVED" ? DG.badge("Sandbox only", "amber", "Fixed in a sandbox copy; the live application was not verified") : DG.badge("Not verified live", "muted"));
  DG.approvalBadge = (a) => (a === "approved" ? DG.badge("Approved", "green") : a === "rejected" ? DG.badge("Rejected", "red") : DG.badge("Decision pending", "muted"));
  DG.link = (text, href, cls) => h("a", { href, class: cls }, text);
  DG.incLink = (id) => h("a", { href: "#incidents/" + id, class: "mono" }, id);
  DG.code = (text) => h("code", {}, text);

  // ---------- generic UI pieces ----------
  DG.empty = (title, text) => h("div", { class: "empty" }, h("b", {}, title), text ? h("p", {}, text) : null);
  DG.skeleton = (rows = 3) => h("div", { class: "skeleton", "aria-busy": "true", "aria-label": "Loading" }, Array.from({ length: rows }, () => h("div", { class: "sk-row" })));
  DG.errorState = (e, retry) => h("div", { class: "banner error", role: "alert" }, h("b", {}, "Could not load this page."), h("span", {}, " " + (e && e.message ? e.message : "Unknown error")), retry ? h("button", { class: "btn small", type: "button", onclick: retry }, "Try again") : null);
  DG.card = (title, body, opts = {}) => h("section", { class: "card " + (opts.class || "") }, title || opts.actions ? h("header", { class: "card-h" }, h("h3", {}, title || ""), opts.actions || null) : null, body);
  DG.kpi = (label, value, sub, cls, href) => { const e = h(href ? "a" : "div", { class: "kpi " + (cls || ""), href }, h("span", { class: "kpi-l" }, label), h("b", { class: "kpi-v" }, value), sub ? h("small", { class: "kpi-s" }, sub) : null); return e; };
  DG.table = (cols, rows, opts = {}) => h("div", { class: "table-wrap" }, h("table", { class: "tbl " + (opts.class || "") },
    h("thead", {}, h("tr", {}, cols.map((c) => h("th", { scope: "col", class: c.class }, c.label)))),
    h("tbody", {}, rows.map((r) => { const tr = h("tr", { class: opts.rowClass ? opts.rowClass(r) : null, tabindex: opts.onRow ? "0" : null }, cols.map((c) => h("td", { class: c.class, "data-label": c.label }, c.render(r))));
      if (opts.onRow) { tr.addEventListener("click", (ev) => { if (!ev.target.closest("a,button,select,input")) opts.onRow(r); }); tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && ev.target === tr) opts.onRow(r); }); } return tr; }))));
  DG.field = (label, input, hint) => h("label", { class: "field" }, h("span", {}, label), input, hint ? h("small", { class: "muted" }, hint) : null);
  DG.select = (options, value, attrs) => h("select", attrs || {}, options.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value) }, t)));
  DG.debounce = (fn, ms = 250) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

  // ---------- API ----------
  class ApiError extends Error { constructor(message, status, fields, data) { super(message); this.status = status; this.fields = fields || {}; this.data = data; } }
  DG.ApiError = ApiError;
  DG.api = async (method, url, body) => {
    const headers = { Accept: "application/json" };
    if (method !== "GET") headers["X-CSRF-Token"] = document.querySelector('meta[name="csrf-token"]').content;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let r;
    try { r = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: "same-origin" }); }
    catch (e) { DG.conn(false); throw new ApiError("Cannot reach the server. Check your connection.", 0); }
    DG.conn(true);
    if (r.status === 401) { location.href = "/login"; throw new ApiError("Your session has ended. Please sign in again.", 401); }
    let data = null; try { data = await r.json(); } catch (e) { /* non-JSON body */ }
    if (!r.ok) { const retry = r.headers.get("Retry-After"); throw new ApiError((data && data.error) || (r.status === 429 ? `Too many requests. Try again in ${retry || "a few"} seconds.` : `Request failed (${r.status})`), r.status, data && data.fields, data); }
    return data;
  };
  DG.get = (u) => DG.api("GET", u); DG.post = (u, b) => DG.api("POST", u, b === undefined ? {} : b); DG.patch = (u, b) => DG.api("PATCH", u, b); DG.put = (u, b) => DG.api("PUT", u, b); DG.del = (u) => DG.api("DELETE", u);
  DG.conn = (ok) => { const e = document.getElementById("conn"); if (e) { e.textContent = ok ? "" : "Offline: retrying…"; e.className = "conn" + (ok ? "" : " bad"); } };
  DG.qs = (o) => { const p = new URLSearchParams(); for (const [k, v] of Object.entries(o)) if (v !== "" && v != null) p.set(k, v); const s = p.toString(); return s ? "?" + s : ""; };

  // ---------- toasts ----------
  DG.toast = (msg, kind = "ok") => {
    const box = document.getElementById("toasts"); const t = h("div", { class: "toast " + kind, role: kind === "error" ? "alert" : "status" }, msg);
    box.appendChild(t); setTimeout(() => t.remove(), kind === "error" ? 7000 : 3500);
  };
  DG.fail = (e) => DG.toast(e && e.message ? e.message : "Something went wrong", "error");

  // ---------- dialogs ----------
  DG.dialog = (build) => new Promise((resolve) => {
    const dlg = h("dialog", { class: "dlg" }); const close = (v) => { if (dlg.open) dlg.close(); dlg.remove(); resolve(v); };
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(null); });
    dlg.addEventListener("click", (e) => { if (e.target === dlg) close(null); });
    build(dlg, close); document.body.appendChild(dlg);
    if (typeof dlg.showModal === "function") dlg.showModal(); else dlg.setAttribute("open", "");
    const first = dlg.querySelector("textarea,input,select,button.primary"); if (first) first.focus();
  });
  /** confirm({title,text,confirmLabel,danger,input:{label,required,minlength,maxlength,placeholder}}) -> {value} | null */
  DG.confirm = ({ title, text, confirmLabel = "Confirm", danger, input }) => DG.dialog((dlg, close) => {
    const ta = input ? h("textarea", { rows: 3, maxlength: input.maxlength || 1000, placeholder: input.placeholder || "", "aria-label": input.label }) : null; const err = h("small", { class: "field-err", hidden: true });
    const ok = h("button", { type: "button", class: "btn " + (danger ? "danger" : "primary"), onclick: () => { const v = ta ? ta.value.trim() : ""; if (input && input.required && v.length < (input.minlength || 1)) { err.textContent = `Please enter at least ${input.minlength || 1} characters.`; err.hidden = false; ta.focus(); return; } close({ value: v }); } }, confirmLabel);
    dlg.append(h("h2", {}, title), text ? h("p", { class: "dlg-text" }, text) : null, ta ? h("label", { class: "field" }, h("span", {}, input.label), ta, err) : null, h("div", { class: "row" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), ok));
  });
  /** Run an async action behind a button: disables it, shows a busy label, toasts the outcome. */
  DG.act = async (btn, fn, okMsg) => {
    const label = btn && btn.textContent; if (btn) { btn.disabled = true; btn.textContent = "Working…"; }
    try { const r = await fn(); if (okMsg) DG.toast(okMsg); return r; } catch (e) { DG.fail(e); return undefined; } finally { if (btn && btn.isConnected) { btn.disabled = false; btn.textContent = label; } }
  };

  // ---------- live-updating view helper ----------
  DG.live = (root, { load, paint, interval = 0 }) => {
    let alive = true, first = true, busy = false, timer = null;
    const banner = h("div", { class: "banner error", role: "alert", hidden: true }); const body = h("div", { class: "live" }, DG.skeleton(4)); root.append(banner, body);
    const typing = () => { const a = document.activeElement; return body.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName); };
    async function run() {
      if (!alive || busy) return; busy = true;
      try { const d = await load(); if (!alive) return; banner.hidden = true; if (first || !typing()) { paint(body, d); } first = false; }
      catch (e) { if (!alive) return; if (first) body.replaceChildren(DG.errorState(e, () => { body.replaceChildren(DG.skeleton(4)); first = true; run(); })); else { banner.replaceChildren(h("b", {}, "Showing the last data. "), e.message || "Update failed"); banner.hidden = false; } }
      finally { busy = false; if (alive && interval && !document.hidden) timer = setTimeout(run, interval); else if (alive && interval) timer = setTimeout(run, interval * 2); }
    }
    run(); return { stop() { alive = false; clearTimeout(timer); }, reload: run };
  };
  DG.views = {}; DG.register = (id, def) => { DG.views[id] = def; };
})();
