"use strict";
(function () {
  const { h } = DG;
  const TABS = [["runtime", "Runtime settings"], ["apps", "Applications"], ["notify", "Notifications"], ["audit", "Audit log"], ["env", "Environment"]];
  const ENV_HINT = { email: "DEVGUARD_SMTP_HOST, DEVGUARD_SMTP_FROM, DEVGUARD_SMTP_TO (+ _PORT, _USER, _PASSWORD, _TLS)", slack: "DEVGUARD_SLACK_WEBHOOK_URL", teams: "DEVGUARD_TEAMS_WEBHOOK_URL", webhook: "DEVGUARD_WEBHOOK_URL" };
  const setErrs = (form, fields) => form.querySelectorAll("[data-f]").forEach((el) => { const m = fields && fields[el.dataset.f]; el.textContent = m || ""; el.hidden = !m; });

  function runtime(root) {
    let ctl; return (ctl = DG.live(root, { load: () => DG.get("/api/settings"), paint(body, s) {
      const inputs = {}; const form = h("form", { class: "form-grid", novalidate: true, onsubmit: async (e) => {
        e.preventDefault(); const changed = {}; s.runtime_settings.forEach((r) => { const el = inputs[r.key]; const v = r.kind === "bool" ? el.checked : el.value; if (String(v) !== String(r.value)) changed[r.key] = v; });
        if (!Object.keys(changed).length) return DG.toast("Nothing changed", "ok");
        try { await DG.put("/api/settings", { values: changed }); DG.toast("Settings saved"); setErrs(form, {}); ctl.reload(); } catch (err) { setErrs(form, err.fields); DG.fail(err); } } },
        s.runtime_settings.map((r) => { inputs[r.key] = r.kind === "bool" ? h("input", { type: "checkbox", checked: r.value }) : h("input", { type: "number", value: r.value, min: r.min, max: r.max, step: "any", required: true });
          return h("div", { class: "setting" }, r.kind === "bool" ? h("label", { class: "check" }, inputs[r.key], " " + r.label) : DG.field(r.label, inputs[r.key], `Allowed ${r.min} to ${r.max}`), h("span", { class: "field-err", "data-f": r.key, hidden: true }),
            h("div", { class: "row wrap small" }, DG.badge(r.source === "dashboard" ? "Set in dashboard" : r.source === "environment" ? "From environment" : "Default", r.source === "dashboard" ? "blue" : "muted"), r.source === "dashboard" ? h("button", { class: "btn small", type: "button", onclick: (e) => DG.act(e.target, async () => { await DG.del("/api/settings/" + r.key); ctl.reload(); }, "Reset to default") }, "Reset") : null, r.updated_by ? h("span", { class: "muted" }, "by " + r.updated_by + " " + DG.ago(r.updated_at)) : null)); }),
        h("div", { class: "row" }, h("button", { class: "btn primary", type: "submit" }, "Save changes")));
      body.replaceChildren(h("div", { class: "banner info" }, "These values can be changed here. Secrets (API keys, SMTP password, webhook URLs) are never shown or stored in the dashboard: set them as environment variables."), DG.card("Runtime settings", form));
    } })); }
  // ---- applications
  function appDialog(a) { return DG.dialog((dlg, close) => {
    const f = { name: h("input", { value: a ? a.name : "", maxlength: 60, required: true }), base_url: h("input", { value: a ? a.base_url : "", placeholder: "https://app.example.com", disabled: a && a.is_default }), health_path: h("input", { value: a ? a.health_path : "/health", disabled: a && a.is_default }),
      metrics_path: h("input", { value: (a && a.metrics_path) || "", placeholder: "/metrics (optional)", disabled: a && a.is_default }), log_path: h("input", { value: (a && a.log_path) || "", placeholder: "/var/log/app.log (optional, absolute path)", disabled: a && a.is_default }) };
    const act = h("input", { type: "checkbox", checked: a ? !!a.is_active : true }); const err = h("div", { class: "form-error", role: "alert", hidden: true });
    const form = h("form", { novalidate: true, onsubmit: async (e) => { e.preventDefault(); const body = { name: f.name.value, is_active: act.checked }; if (!(a && a.is_default)) Object.assign(body, { base_url: f.base_url.value, health_path: f.health_path.value, metrics_path: f.metrics_path.value, log_path: f.log_path.value });
      try { await (a ? DG.patch("/api/applications/" + a.id, body) : DG.post("/api/applications", body)); close(true); } catch (x) { err.textContent = x.message; err.hidden = false; setErrs(form, x.fields); } } },
      h("h2", {}, a ? "Edit application" : "Add application"), err, a && a.is_default ? h("p", { class: "muted" }, "The default application's address comes from the SAMPLE_APP_URL environment variable.") : null,
      ...[["Name", "name"], ["Base URL", "base_url"], ["Health path", "health_path"], ["Metrics path", "metrics_path"], ["JSON log file", "log_path"]].map(([l, k]) => h("div", {}, DG.field(l, f[k]), h("span", { class: "field-err", "data-f": k, hidden: true }))),
      h("label", { class: "check" }, act, " Monitor this application"), h("div", { class: "row" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), h("button", { type: "submit", class: "btn primary" }, "Save")));
    dlg.append(form); }); }
  function apps(root) {
    let ctl; return (ctl = DG.live(root, { interval: 8000, load: () => DG.get("/api/applications"), paint(body, rows) {
      const reload = () => ctl.reload();
      body.replaceChildren(DG.card("Monitored applications", h("div", {}, h("div", { class: "row" }, h("button", { class: "btn primary", type: "button", onclick: async () => { if (await appDialog(null)) { DG.toast("Application added"); reload(); } } }, "Add application")),
        DG.table([{ label: "Name", render: (a) => h("span", {}, h("b", {}, a.name), a.is_default ? DG.badge("default", "blue") : null) }, { label: "Base URL", render: (a) => h("span", { class: "mono small" }, a.base_url) }, { label: "Health / metrics", render: (a) => h("span", { class: "mono small" }, `${a.health_path} · ${a.metrics_path || "no metrics"}`) },
          { label: "Log", render: (a) => (a.log_path ? h("span", { class: "mono small clip" }, a.log_path) : h("span", { class: "muted" }, "none")) }, { label: "Health", render: (a) => (!a.is_active ? DG.badge("Inactive", "muted") : a.health === "up" ? DG.badge("Up", "green") : a.health === "down" ? DG.badge("Down", "red") : DG.badge("Unknown", "muted")) }, { label: "Open incidents", class: "num", render: (a) => a.open_incidents },
          { label: "", render: (a) => h("div", { class: "row small" }, h("button", { class: "btn small", type: "button", onclick: async () => { if (await appDialog(a)) { DG.toast("Application updated"); reload(); } } }, "Edit"),
            h("button", { class: "btn small", type: "button", onclick: (e) => DG.act(e.target, () => DG.patch("/api/applications/" + a.id, { is_active: !a.is_active }).then(reload), a.is_active ? "Deactivated" : "Activated") }, a.is_active ? "Deactivate" : "Activate"),
            a.is_default ? null : h("button", { class: "btn small danger", type: "button", onclick: async () => { if (await DG.confirm({ title: "Delete " + a.name + "?", text: "Its monitoring history stays in the database. Applications with unresolved incidents cannot be deleted.", confirmLabel: "Delete", danger: true })) { try { await DG.del("/api/applications/" + a.id); DG.toast("Application deleted"); reload(); } catch (e) { DG.fail(e); } } } }, "Delete")) }], rows))));
    } })); }
  // ---- notifications
  function notify(root) {
    let ctl; return (ctl = DG.live(root, { interval: 8000, load: () => DG.get("/api/notifications"), paint(body, j) {
      body.replaceChildren(h("div", { class: "banner info" }, "Alerts go out for High and Critical incidents, escalations and live recoveries. Channels are configured with environment variables only; failed deliveries are retried automatically and identical alerts are suppressed for a short time."),
        h("div", { class: "grid4" }, Object.entries(j.channels).map(([k, on]) => DG.card(DG.cap(k === "webhook" ? "generic webhook" : k), h("div", {}, on ? DG.badge("Configured", "green") : DG.badge("Not configured", "muted"), h("p", { class: "muted small mono" }, ENV_HINT[k]), h("button", { class: "btn small", type: "button", disabled: !on, onclick: (e) => DG.act(e.target, async () => { const r = await DG.post("/api/notifications/test", { channel: k }); const x = r.results[0]; if (x.status !== "sent") throw new Error("Test failed: " + (x.detail || x.status)); ctl.reload(); }, "Test alert sent") }, "Send test"))))),
        DG.card("Delivery log", j.history.length ? DG.table([{ label: "When", render: (r) => DG.time(r.ts) }, { label: "Channel", render: (r) => r.channel }, { label: "Kind", render: (r) => r.kind.replace(/_/g, " ") }, { label: "Incident", render: (r) => (r.incident_id ? DG.incLink(r.incident_id) : "-") },
          { label: "Result", render: (r) => DG.badge(r.status, r.status === "sent" ? "green" : r.status === "failed" ? "red" : "muted") }, { label: "Attempts", class: "num", render: (r) => r.attempts }, { label: "Detail", render: (r) => h("span", { class: "muted small" }, r.detail || "") }], j.history) : DG.empty("No alerts have been sent yet")));
    } })); }
  // ---- audit
  const au = { q: "", action: "" };
  function audit(root) {
    const bar = h("div", { class: "toolbar" }, h("input", { type: "search", placeholder: "Search user, target or detail…", value: au.q, maxlength: 100, "aria-label": "Search audit log", oninput: DG.debounce((e) => { au.q = e.target.value; ctl.reload(); }, 300) }),
      DG.select([["", "All actions"], ["auth", "Sign-in / out"], ["POST /api/incidents", "Incident actions"], ["PATCH", "Edits"], ["PUT", "Settings changes"], ["DELETE", "Deletions"]], au.action, { "aria-label": "Action", onchange: (e) => { au.action = e.target.value; ctl.reload(); } })); root.append(bar); var ctl;
    ctl = DG.live(root, { interval: 10000, load: () => DG.get("/api/audit" + DG.qs({ q: au.q, action: au.action, limit: 200 })), paint(body, rows) {
      body.replaceChildren(rows.length ? DG.table([{ label: "When", render: (r) => DG.time(r.ts) }, { label: "Who", render: (r) => h("span", {}, r.actor || "anonymous", r.role ? h("span", { class: "muted" }, " (" + r.role + ")") : null) }, { label: "Action", render: (r) => h("span", { class: "mono small" }, r.action) }, { label: "Target", render: (r) => r.target || "" },
        { label: "Outcome", render: (r) => (r.status ? DG.badge(String(r.status), r.status < 300 ? "green" : r.status < 500 ? "amber" : "red") : "") }, { label: "Detail", render: (r) => h("span", { class: "muted small" }, r.detail || "") }, { label: "Address", render: (r) => h("span", { class: "mono small" }, r.ip || "") }], rows) : DG.empty("No audit entries match"));
    } }); return ctl; }
  // ---- environment (read only)
  function env(root) {
    return DG.live(root, { load: () => DG.get("/api/settings"), paint(body, s) {
      const row = (k, v) => [h("dt", {}, k), h("dd", {}, v)];
      body.replaceChildren(DG.card("Active configuration (read-only, set through environment variables)", h("dl", { class: "dl" }, ...row("Authentication", s.authentication), ...row("Diagnosis mode", s.diagnosis_mode), ...row("Email verification (OTP)", s.email_verification && s.email_verification.available ? DG.badge("Available (SMTP configured)", "green") : DG.badge("Not available: self-registration is closed", "amber")),
        ...row("AI model key", s.llm_configured ? DG.badge("Configured", "green") : DG.badge("Not configured (rule-based only)", "muted")),
        ...row("Default application URL", h("span", { class: "mono" }, s.sample_app_url)), ...row("Database file", h("span", { class: "mono" }, s.database_file)), ...row("Application log", h("span", { class: "mono" }, s.app_log_file)), ...row("API rate limiting", s.rate_limit.enabled ? "On" : "Off"), ...row("HTTPS redirect", s.https_enforced ? "Enforced" : "Not enforced (enable DEVGUARD_FORCE_HTTPS behind TLS)"),
        ...row("Public URL for alert links", s.public_url || "not set (DEVGUARD_PUBLIC_URL)"), ...row("Built-in fix types", s.auto_fix_types.join(", ")), ...row("Alert owners", Object.entries(s.alert_owners).map(([k, v]) => `${k} → ${v}`).join(", ") + `; everything else → ${s.default_owner}`))));
    } }); }
  const SUB = { runtime, apps, notify, audit, env };
  DG.register("settings", { title: "Settings", perm: "settings.manage", render(root, route) {
    const tab = SUB[route[1]] ? route[1] : "runtime"; root.append(h("div", { class: "tabs", role: "tablist" }, TABS.map(([k, t]) => h("a", { role: "tab", href: "#settings/" + k, class: k === tab ? "on" : "", "aria-selected": k === tab ? "true" : "false" }, t))));
    const host = h("div"); root.append(host); return SUB[tab](host); } });

  // =============================================================== USERS
  const uf = { q: "", role: "", status: "" };
  function userDialog(u) { return DG.dialog((dlg, close) => {
    const f = { full_name: h("input", { value: u ? u.full_name : "", maxlength: 80, autocomplete: "off" }), email: h("input", { type: "email", value: u ? u.email : "", maxlength: 254, autocomplete: "off" }), password: h("input", { type: "password", maxlength: 128, autocomplete: "new-password" }), role: DG.select([["viewer", "Viewer (read-only)"], ["engineer", "Engineer"], ["admin", "Admin"]], u ? u.role : "viewer") };
    const act = h("input", { type: "checkbox", checked: u ? u.is_active : true }), err = h("div", { class: "form-error", role: "alert", hidden: true });
    const form = h("form", { novalidate: true, onsubmit: async (e) => { e.preventDefault(); const b = { full_name: f.full_name.value, email: f.email.value, role: f.role.value, is_active: act.checked }; if (f.password.value) b.password = f.password.value;
      try { await (u ? DG.patch("/api/users/" + u.id, b) : DG.post("/api/users", b)); close(true); } catch (x) { err.textContent = x.message; err.hidden = false; setErrs(form, x.fields); } } },
      h("h2", {}, u ? "Edit user" : "Add user"), err, ...[["Full name", "full_name"], ["Email address", "email"], [u ? "New password (leave blank to keep)" : "Password", "password"], ["Role", "role"]].map(([l, k]) => h("div", {}, DG.field(l, f[k]), h("span", { class: "field-err", "data-f": k, hidden: true }))),
      h("label", { class: "check" }, act, " Account is active"), h("div", { class: "row" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), h("button", { type: "submit", class: "btn primary" }, "Save"))); dlg.append(form); }); }
  DG.register("users", { title: "User Management", perm: "users.manage", render(root) {
    let ctl; const reload = () => ctl.reload();
    root.append(h("div", { class: "toolbar" }, h("input", { type: "search", placeholder: "Search name or email…", value: uf.q, maxlength: 100, "aria-label": "Search users", oninput: DG.debounce((e) => { uf.q = e.target.value; reload(); }, 300) }),
      DG.select([["", "All roles"], ["admin", "Admin"], ["engineer", "Engineer"], ["viewer", "Viewer"]], uf.role, { "aria-label": "Role", onchange: (e) => { uf.role = e.target.value; reload(); } }), DG.select([["", "Any status"], ["active", "Active"], ["inactive", "Inactive"]], uf.status, { "aria-label": "Status", onchange: (e) => { uf.status = e.target.value; reload(); } }),
      h("span", { class: "spacer" }), h("button", { class: "btn primary", type: "button", onclick: async () => { if (await userDialog(null)) { DG.toast("User created"); reload(); } } }, "Add user")));
    ctl = DG.live(root, { interval: 15000, load: () => DG.get("/api/users" + DG.qs(uf)), paint(body, j) {
      body.replaceChildren(h("p", { class: "muted count" }, `${j.users.length} user${j.users.length === 1 ? "" : "s"}`), j.users.length ? DG.table([{ label: "Name", render: (u) => h("span", {}, h("b", {}, u.full_name), u.id === DG.me.id ? DG.badge("you", "blue") : null) }, { label: "Email", render: (u) => h("span", {}, u.email, u.email_verified === false ? DG.badge("Unverified", "amber", "This person has not entered the code we emailed them yet. They cannot sign in until they do.") : null) }, { label: "Role", render: (u) => DG.badge(DG.cap(u.role), u.role === "admin" ? "purple" : u.role === "engineer" ? "blue" : "muted") },
        { label: "Status", render: (u) => (u.is_active ? DG.badge("Active", "green") : DG.badge("Inactive", "muted")) }, { label: "Last sign-in", render: (u) => (u.last_login ? DG.ago(u.last_login) : "never") },
        { label: "", render: (u) => h("div", { class: "row small" }, h("button", { class: "btn small", type: "button", onclick: async () => { if (await userDialog(u)) { DG.toast("User updated"); reload(); } } }, "Edit"),
          u.id === DG.me.id ? null : h("button", { class: "btn small", type: "button", onclick: (e) => DG.act(e.target, () => DG.patch("/api/users/" + u.id, { is_active: !u.is_active }).then(reload), u.is_active ? "User deactivated" : "User activated") }, u.is_active ? "Deactivate" : "Activate"),
          u.id === DG.me.id ? null : h("button", { class: "btn small danger", type: "button", onclick: async () => { if (await DG.confirm({ title: "Delete " + u.full_name + "?", text: "This permanently removes the account and signs the person out everywhere. Their past actions stay in the audit log.", confirmLabel: "Delete user", danger: true })) { try { await DG.del("/api/users/" + u.id); DG.toast("User deleted"); reload(); } catch (e) { DG.fail(e); } } } }, "Delete")) }], j.users) : DG.empty("No users match"));
    } }); return ctl; } });
})();
