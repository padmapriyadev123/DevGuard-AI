"use strict";
(function () {
  const { h } = DG, SEV_W = { critical: 0, high: 1, medium: 2, low: 3 };
  const SEV_CLS = { critical: "c-critical", high: "c-high", medium: "c-medium", low: "c-low" };
  const appSelect = (apps, value, onchange, all) => DG.select([...(all ? [["all", "All applications"]] : []), ...apps.map((a) => [a.id, a.name + (a.is_active ? "" : " (inactive)")])], value, { "aria-label": "Application", onchange: (e) => onchange(e.target.value) });
  DG.appSelect = appSelect;

  // =============================================================== OVERVIEW
  const TRIGGERS = [["zero", "Divide by zero"], ["config", "Missing config"], ["db", "Database error"], ["slow", "Slow response"], ["http500", "HTTP 500"]];
  DG.register("overview", { title: "Overview", render(root) {
    return DG.live(root, { interval: 5000,
      load: async () => { const [m, a, inc] = await Promise.all([DG.get("/api/metrics"), DG.get("/api/analytics?days=30"), DG.get("/api/incidents?status=DETECTED,INVESTIGATING,FIX_PROPOSED,AWAITING_APPROVAL,TESTING,VERIFICATION,FAILED,NEEDS_REVIEW")]); return { m, a, inc }; },
      paint(body, { m, a, inc }) {
        const S = a.summary, mt = m.mttr || {}, health = m.app_health;
        const open = inc.slice().sort((x, y) => SEV_W[x.severity] - SEV_W[y.severity] || y.last_seen - x.last_seen).slice(0, 7);
        body.replaceChildren(
          h("div", { class: "kpis" },
            DG.kpi("Application health", health === "up" ? "Healthy" : health === "down" ? "Down" : "Unknown", m.last_check_ts ? `checked ${DG.ago(m.last_check_ts)}${m.health_stale ? " (stale)" : ""}` : "no checks yet", health === "up" && !m.health_stale ? "ok" : health === "down" ? "bad" : "warn"),
            DG.kpi("Active incidents", DG.num(m.active), `${m.total} total · ${m.duplicates_suppressed} duplicates merged`, "", "#incidents"),
            DG.kpi("Critical open", DG.num(m.critical_open), m.unassigned_open ? m.unassigned_open + " unassigned" : "all assigned", m.critical_open ? "bad" : "ok", "#incidents"),
            DG.kpi("Awaiting your decision", DG.num(m.awaiting_decision), "sandbox-verified fixes to approve or reject", m.awaiting_decision ? "warn" : "", "#fixes"),
            DG.kpi("Resolved", DG.num(m.resolved), `${m.production_recovered} live-verified · ${m.sandbox_only_resolved} sandbox only`, "ok"),
            DG.kpi("Mean time to resolution", mt.production_s != null ? DG.dur(mt.production_s) : mt.sandbox_s != null ? DG.dur(mt.sandbox_s) : "-", mt.production_s != null ? "live-verified recoveries" : mt.sandbox_s != null ? "sandbox-verified (not live)" : "no resolved incidents yet"),
            DG.kpi("Availability (24 h)", DG.pct(m.availability_24h_pct, 2), "share of successful health checks"),
            DG.kpi("Avg health-check time", DG.ms(m.avg_response_ms), `${m.apps_total} application${m.apps_total === 1 ? "" : "s"} monitored`)),
          h("div", { class: "grid2" },
            DG.card("Incidents per day (30 days)", h("div", { id: "ovTrend" })), DG.card("By severity", h("div", { id: "ovSev" }))),
          h("div", { class: "grid2" },
            DG.card("Needs attention", open.length ? DG.table([
              { label: "Severity", render: (r) => DG.sev(r.severity) }, { label: "Incident", render: (r) => DG.incLink(r.id) }, { label: "Error", render: (r) => h("span", {}, r.error_type + ": ", h("span", { class: "muted" }, (r.message || "").slice(0, 60))) },
              { label: "Status", render: (r) => DG.status(r.status) }, { label: "Assignee", render: (r) => r.assignee_name || h("span", { class: "muted" }, "Unassigned") }], open, { onRow: (r) => (location.hash = "#incidents/" + r.id) }) : DG.empty("Nothing needs attention", "No open incidents. Start monitoring to watch your application."), { actions: h("a", { class: "btn small", href: "#incidents" }, "All incidents") }),
            DG.card("Health-check response time", h("div", { id: "ovResp" }))),
          DG.can("incidents.manage") ? DG.card("Simulate a failure (demo application only)", h("div", {}, h("p", { class: "muted" }, "Sends a real request to the bundled sample app's buggy endpoint, so you can watch detection, diagnosis and the approval workflow end to end. Nothing is faked: the sample app really fails and logs the error."),
            h("div", { class: "row wrap" }, TRIGGERS.map(([k, t]) => h("button", { class: "btn", type: "button", onclick: (e) => DG.act(e.target, () => DG.post("/api/demo/trigger/" + k), "Failure triggered. Monitoring will detect it if it is running.") }, t))))) : null);
        DG.charts.bars(body.querySelector("#ovTrend"), { label: "Incidents per day", emptyText: "Incidents will appear here once detected.", data: S.trend.map((d) => ({ label: d.day.slice(5), full: d.day, parts: ["critical", "high", "medium", "low"].map((k) => ({ key: k, name: DG.cap(k), cls: SEV_CLS[k], value: d[k] || 0 })) })) });
        DG.charts.donut(body.querySelector("#ovSev"), { label: "Incidents by severity", centre: "incidents", parts: ["critical", "high", "medium", "low"].map((k) => ({ label: DG.cap(k), cls: SEV_CLS[k], value: (S.by_severity.find((x) => x.severity === k) || {}).n || 0 })) });
        DG.charts.line(body.querySelector("#ovResp"), { label: "Health-check response time", yFmt: (v) => Math.round(v) + " ms", tipY: DG.ms, series: [{ name: "Response time", cls: "c1", points: a.response_times.map((r) => [r.ts, r.response_ms]) }], area: true, emptyText: "Start monitoring to collect real health checks." });
      } });
  } });

  // =============================================================== LIVE MONITORING
  const mon = { app: "", hours: 1 };
  DG.register("monitoring", { title: "Live Monitoring", render(root) {
    const bar = h("div", { class: "toolbar" }); root.append(bar); let ctl;
    const apply = () => ctl && ctl.reload();
    const deltas = (series, key) => { const out = []; for (let i = 1; i < series.length; i++) { const a = series[i - 1], b = series[i]; if (a[key] != null && b[key] != null && b[key] >= a[key]) out.push([b.ts, b[key] - a[key]]); } return out; };
    ctl = DG.live(root, { interval: 4000,
      load: () => DG.get("/api/monitoring" + DG.qs({ app_id: mon.app, hours: mon.hours })),
      paint(body, j) {
        if (!mon.app) mon.app = String(j.application.id);
        bar.replaceChildren(h("label", { class: "inline" }, "Application ", appSelect(j.applications, mon.app, (v) => { mon.app = v; apply(); })), h("label", { class: "inline" }, "Window ", DG.select([[1, "Last hour"], [6, "6 hours"], [24, "24 hours"], [168, "7 days"]], mon.hours, { onchange: (e) => { mon.hours = +e.target.value; apply(); } })));
        const M = j.metrics, L = M.latest || {}, T = M.totals, av = j.availability, ser = M.series;
        const state = j.app_health === "up" ? ["Healthy", "green"] : j.app_health === "down" ? ["Down", "red"] : ["Unknown", "muted"];
        body.replaceChildren(
          h("div", { class: "status-strip" }, DG.badge(state[0], state[1]), h("span", {}, j.application.name), h("span", { class: "muted mono" }, j.application.base_url), h("span", { class: "muted" }, j.last_check_ts ? `Last check ${DG.ago(j.last_check_ts)} · every ${j.interval_s}s` : "No health check recorded yet."),
            j.monitoring ? DG.badge("Monitoring on", "green") : DG.badge("Monitoring off", "amber", "Use Start monitoring in the header"), j.health_stale ? DG.badge("Data is stale", "amber") : null),
          !M.supported ? h("div", { class: "banner info" }, "This application does not expose a metrics endpoint (or has not been checked yet), so request counts, CPU and memory are not available. Health, response time and availability are still monitored. Nothing is estimated.") : null,
          h("div", { class: "kpis" },
            DG.kpi("Availability", DG.pct(av.pct, 2), av.checks ? `${av.up_checks}/${av.checks} checks OK` : "no checks in window", av.pct == null ? "" : av.pct >= 99 ? "ok" : av.pct >= 95 ? "warn" : "bad"),
            DG.kpi("Uptime (app-reported)", L.uptime_s != null ? DG.dur(L.uptime_s) : "not reported"), DG.kpi("Avg latency", L.avg_latency_ms != null ? DG.ms(L.avg_latency_ms) : "not reported", L.p95_latency_ms != null ? "p95 " + DG.ms(L.p95_latency_ms) : ""),
            DG.kpi("Requests", T.samples ? DG.num(T.requests) : "not reported", "in this window"), DG.kpi("HTTP 5xx error rate", T.error_rate_pct != null ? DG.pct(T.error_rate_pct, 2) : "not reported", T.samples ? `${T.errors} of ${T.requests} requests` : "", T.error_rate_pct > 5 ? "bad" : T.error_rate_pct > 1 ? "warn" : ""),
            DG.kpi("CPU", L.cpu_pct != null ? DG.pct(L.cpu_pct) : "not reported", L.cpu_pct == null && M.supported ? "psutil not installed in the app" : "application process"), DG.kpi("Memory", L.mem_mb != null ? DG.num(L.mem_mb, 1) + " MB" : "not reported", L.mem_pct != null ? DG.pct(L.mem_pct) + " of RAM" : ""),
            DG.kpi("Application database", L.db_ok == null ? "not reported" : L.db_ok ? "Healthy" : "Failing", "reported by the app", L.db_ok === 0 ? "bad" : L.db_ok ? "ok" : "")),
          h("div", { class: "grid2" }, DG.card("Health-check response time", h("div", { id: "mResp" })), DG.card("Latency reported by the application", h("div", { id: "mLat" }))),
          h("div", { class: "grid2" }, DG.card("Requests and errors per sample", h("div", { id: "mReq" })), DG.card("CPU and memory", h("div", { id: "mRes" }))),
          h("div", { class: "grid2" },
            DG.card("Recent health checks", j.history.length ? DG.table([{ label: "Time", render: (r) => DG.time(r.ts) }, { label: "Result", render: (r) => (r.kind === "health" && r.status_code === 200 ? DG.badge("OK", "green") : r.kind === "health_up" ? DG.badge("Recovered", "green") : DG.badge("Down", "red")) }, { label: "HTTP", render: (r) => r.status_code ?? "-" }, { label: "Time", render: (r) => (r.response_ms != null ? DG.ms(r.response_ms) : "-") }, { label: "Detail", render: (r) => h("span", { class: "muted" }, r.detail || "") }], j.history) : DG.empty("No checks yet", "Press Start monitoring.")),
            DG.card("Recent errors", j.recent_errors.length ? DG.table([{ label: "Severity", render: (r) => DG.sev(r.severity) }, { label: "Incident", render: (r) => DG.incLink(r.id) }, { label: "Error", render: (r) => r.error_type }, { label: "Seen", render: (r) => r.occurrence_count + "×" }, { label: "Last", render: (r) => DG.ago(r.last_seen) }], j.recent_errors) : DG.empty("No errors recorded"))),
          h("div", { class: "grid2" },
            DG.card("Retry activity", j.retries.length ? DG.table([{ label: "Time", render: (r) => DG.time(r.ts) }, { label: "Event", render: (r) => DG.badge(r.kind.replace("retry_", "").replace("retry", "attempt"), r.kind === "retry_exhausted" ? "red" : r.kind === "retry_recovered" ? "green" : "amber") }, { label: "Detail", render: (r) => h("span", { class: "muted" }, r.detail || "") }], j.retries) : DG.empty("No retries needed", `${j.retry_attempts_total} retry attempts so far`)),
            DG.card("DevGuard system health", h("dl", { class: "dl" }, h("dt", {}, "DevGuard database"), h("dd", {}, j.system.db_ok ? DG.badge("Healthy", "green") : DG.badge("Failing", "red"), ` ${j.system.db_latency_ms} ms · ${j.system.db_size_kb ?? "?"} KB`), h("dt", {}, "Monitoring thread"), h("dd", {}, j.system.monitor_running ? "Running" : "Stopped"),
              h("dt", {}, "Host CPU"), h("dd", {}, j.system.cpu_pct != null ? DG.pct(j.system.cpu_pct) : "not available"), h("dt", {}, "Host memory"), h("dd", {}, j.system.mem_pct != null ? DG.pct(j.system.mem_pct) : "not available"), h("dt", {}, "DevGuard process"), h("dd", {}, j.system.process_mem_mb != null ? j.system.process_mem_mb + " MB" : "not available")))));
        DG.charts.line(body.querySelector("#mResp"), { label: "Health-check response time", yFmt: (v) => Math.round(v) + " ms", tipY: DG.ms, area: true, series: [{ name: "Response", cls: "c1", points: j.response_series.map((r) => [r.ts, r.response_ms]) }] });
        DG.charts.line(body.querySelector("#mLat"), { label: "Reported latency", yFmt: (v) => Math.round(v) + " ms", tipY: DG.ms, series: [{ name: "Average", cls: "c1", points: ser.filter((x) => x.avg_latency_ms != null).map((x) => [x.ts, x.avg_latency_ms]) }, { name: "p95", cls: "c3", points: ser.filter((x) => x.p95_latency_ms != null).map((x) => [x.ts, x.p95_latency_ms]) }], emptyText: "The application does not report latency." });
        DG.charts.line(body.querySelector("#mReq"), { label: "Requests and errors", series: [{ name: "Requests", cls: "c1", points: deltas(ser, "requests_total") }, { name: "5xx errors", cls: "c-critical", points: deltas(ser, "errors_total") }], emptyText: "The application does not report request counters." });
        DG.charts.line(body.querySelector("#mRes"), { label: "CPU and memory", yMax: 100, yFmt: (v) => Math.round(v) + "%", tipY: (v) => v.toFixed(1) + "%", series: [{ name: "CPU", cls: "c2", points: ser.filter((x) => x.cpu_pct != null).map((x) => [x.ts, x.cpu_pct]) }, { name: "Memory", cls: "c3", points: ser.filter((x) => x.mem_pct != null).map((x) => [x.ts, x.mem_pct]) }], emptyText: "CPU and memory are reported when the application has psutil installed." });
      } });
    return ctl;
  } });

  // =============================================================== INCIDENT LIST
  const flt = { q: "", severity: "", status: "open", assignee: "", app: "all" };
  const OPEN = "DETECTED,INVESTIGATING,FIX_PROPOSED,AWAITING_APPROVAL,TESTING,VERIFICATION,FAILED,NEEDS_REVIEW";
  function incidentList(root) {
    const bar = h("div", { class: "toolbar" }); root.append(bar); let ctl; const reload = () => ctl && ctl.reload();
    const search = h("input", { type: "search", placeholder: "Search id, error, message, file, endpoint…", value: flt.q, "aria-label": "Search incidents", maxlength: 100, oninput: DG.debounce((e) => { flt.q = e.target.value; reload(); }, 300) });
    DG.get("/api/applications").then((apps) => { bar.replaceChildren(search,
      DG.select([["", "All severities"], ["critical", "Critical"], ["high", "High"], ["medium", "Medium"], ["low", "Low"]], flt.severity, { "aria-label": "Severity", onchange: (e) => { flt.severity = e.target.value; reload(); } }),
      DG.select([["open", "Open (unresolved)"], ["", "All statuses"], ...Object.entries(DG.STATUS)], flt.status, { "aria-label": "Status", onchange: (e) => { flt.status = e.target.value; reload(); } }),
      DG.select([["", "Anyone"], ["me", "Assigned to me"], ["none", "Unassigned"]], flt.assignee, { "aria-label": "Assignee", onchange: (e) => { flt.assignee = e.target.value; reload(); } }),
      apps.length > 1 ? appSelect(apps, flt.app, (v) => { flt.app = v; reload(); }, true) : null); }).catch(() => {});
    ctl = DG.live(root, { interval: 5000,
      load: () => DG.get("/api/incidents" + DG.qs({ q: flt.q, severity: flt.severity, status: flt.status === "open" ? OPEN : flt.status, assignee: flt.assignee, app_id: flt.app === "all" ? "" : flt.app })),
      paint(body, rows) {
        body.replaceChildren(h("p", { class: "muted count" }, `${rows.length} incident${rows.length === 1 ? "" : "s"}`), rows.length ? DG.table([
          { label: "Severity", render: (r) => h("span", {}, DG.sev(r.severity), r.escalated ? h("span", { class: "esc", title: "Escalated" }, " ▲") : null) }, { label: "Incident", render: (r) => DG.incLink(r.id) },
          { label: "Error", render: (r) => h("div", {}, h("b", {}, r.error_type), h("div", { class: "muted clip" }, r.message)) }, { label: "Where", render: (r) => h("span", { class: "mono small" }, `${r.file}:${r.function}`) }, { label: "Application", render: (r) => r.app_name || "-" },
          { label: "Status", render: (r) => DG.status(r.status) }, { label: "Fix", render: (r) => DG.approvalBadge(r.approval_status) }, { label: "Assignee", render: (r) => r.assignee_name || h("span", { class: "muted" }, "Unassigned") },
          { label: "Seen", class: "num", render: (r) => r.occurrence_count + "×" }, { label: "Last seen", render: (r) => DG.ago(r.last_seen) }], rows, { onRow: (r) => (location.hash = "#incidents/" + r.id) })
          : DG.empty("No incidents match", flt.q || flt.severity || flt.assignee || flt.status !== "open" ? "Try clearing the filters." : "Nothing has failed. Start monitoring and use the demo triggers on the Overview page to see an incident."));
      } });
    return ctl;
  }

  // =============================================================== INCIDENT DETAIL
  const STAGES = ["DETECTED", "INVESTIGATING", "FIX_PROPOSED", "AWAITING_APPROVAL", "TESTING", "VERIFICATION", "RESOLVED"];
  const TABS = [["overview", "Overview"], ["diagnosis", "AI diagnosis"], ["fix", "Suggested fix"], ["tests", "Tests & recovery"], ["discussion", "Discussion"], ["timeline", "Timeline"]];
  const KIND = { sandbox_tests: "Sandbox tests", recovery_verification: "Sandbox recovery check", production_recovery: "Live application check" };
  const resultBadge = (t) => (t.passed === 1 ? DG.badge("Passed", "green") : t.passed === 0 ? DG.badge(t.category === "still_failing" ? "Still failing" : t.category === "unreachable" ? "Unreachable" : "Failed", "red") : DG.badge("Could not run", "amber"));
  DG.testRun = (t) => h("details", { class: "run" }, h("summary", {}, h("b", {}, KIND[t.kind] || t.kind), resultBadge(t), t.passed_count != null ? h("span", { class: "muted" }, `${t.passed_count} passed · ${t.failed_count} failed · ${t.skipped_count} skipped`) : null, h("span", { class: "muted" }, DG.time(t.ts) + " · " + (t.duration != null ? t.duration.toFixed(2) + " s" : ""))),
    (t.tests || []).length ? DG.table([{ label: "Test / check", render: (x) => h("span", { class: "mono small" }, x.name) }, { label: "Result", render: (x) => DG.badge(x.status, x.status === "passed" ? "green" : x.status === "failed" ? "red" : "muted") }, { label: "Time", render: (x) => (x.ms != null ? DG.ms(x.ms) : "-") }, { label: "Message", render: (x) => h("span", { class: "muted" }, x.message || "") }], t.tests) : null,
    h("pre", { class: "out" }, t.output || "(no output)"));

  /** Approve / Reject button with its confirmation dialog (shared by the incident page and the Suggested Fixes page). */
  DG.decisionBtn = (kind, iid, reload) => h("button", { type: "button", class: "btn " + (kind === "reject" ? "danger" : "primary"), onclick: async (e) => {
    const r = await DG.confirm(kind === "approve" ? { title: "Approve this fix?", text: "This records your approval. DevGuard will NOT change your code: apply the diff yourself, deploy it, then use \"Verify live application\".", confirmLabel: "Approve", input: { label: "Note (optional)", maxlength: 1000 } }
      : { title: "Reject this fix?", text: "The incident returns to manual review and the proposal is kept for the record.", confirmLabel: "Reject fix", danger: true, input: { label: "Reason (required)", required: true, minlength: 3, maxlength: 1000 } });
    if (r) { await DG.act(e.target, () => DG.post(`/api/incidents/${iid}/${kind}`, { note: r.value }), kind === "approve" ? "Fix approved" : "Fix rejected"); reload(); } } }, kind === "approve" ? "Approve fix" : "Reject fix");
  function incidentDetail(root, iid, tab) {
    const ctl = DG.live(root, { interval: 4000, load: () => DG.get("/api/incidents/" + encodeURIComponent(iid)), paint: (body, d) => paintIncident(body, d, tab, ctl) });
    return ctl;
  }
  function paintIncident(body, d, tab, ctl) {
    const i = d.incident, A = d.actions, fix = d.fix, diag = d.diagnosis, reload = () => ctl.reload();
    const run = (label, path, okMsg, confirm) => h("button", { type: "button", class: "btn primary", onclick: async (e) => { if (confirm && !(await DG.confirm(confirm))) return; await DG.act(e.target, () => DG.post(`/api/incidents/${i.id}/${path}`), okMsg); reload(); } }, label);
    const decide = (kind) => DG.decisionBtn(kind, i.id, reload);
    const recommend = h("button", { type: "button", class: "btn", onclick: async (e) => {
      const r = await DG.dialog((dlg, close) => { const sel = DG.select([["approve", "I recommend approving"], ["reject", "I recommend rejecting"]], "approve", { "aria-label": "Recommendation" }), ta = h("textarea", { rows: 3, maxlength: 1000, "aria-label": "Review note" });
        dlg.append(h("h2", {}, "Review suggested fix"), h("p", { class: "dlg-text" }, "Your recommendation is recorded for the approver. It does not approve or reject the fix."), DG.field("Recommendation", sel), DG.field("Note", ta), h("div", { class: "row" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), h("button", { type: "button", class: "btn primary", onclick: () => close({ recommendation: sel.value, note: ta.value }) }, "Submit review"))); });
      if (r) { await DG.act(e.target, () => DG.post(`/api/incidents/${i.id}/review`, r), "Review recorded"); reload(); } } }, "Review fix…");
    const assign = A.assign ? h("select", { "aria-label": "Assignee", disabled: true, onchange: (e) => DG.act(null, () => DG.post(`/api/incidents/${i.id}/assign`, { user_id: e.target.value ? +e.target.value : null }), "Assignment updated").then(reload).catch(() => {}) }, h("option", { value: "" }, "Loading…")) : null;
    if (assign) DG.get("/api/assignees").then((us) => { assign.replaceChildren(h("option", { value: "" }, "Unassigned"), us.map((u) => h("option", { value: u.id, selected: u.id === i.assignee_id }, `${u.name} (${u.role})`))); assign.disabled = false; }).catch(() => {});
    const approver = (d.approvals || []).filter((a) => a.decision === "approved").pop();
    const banner = i.production_status === "recovered" ? h("div", { class: "banner ok" }, h("b", {}, "Live application verified healthy "), DG.time(i.production_verified_at) + ". This is real recovery, checked against the running application.")
      : i.production_status === "still_failing" ? h("div", { class: "banner error" }, h("b", {}, "The live application is still failing "), "when last checked " + DG.time(i.production_verified_at) + ". " + (i.status === "RESOLVED" ? "The sandbox fix passed, but the patch has not taken effect in production." : ""))
      : i.status === "RESOLVED" ? h("div", { class: "banner warn" }, h("b", {}, "Fixed in a sandbox copy only. "), "The live application has NOT been verified. " + (approver ? `Approved by ${approver.reviewer}. Apply the diff to your code and deploy it, then click “Verify live application”.` : "An Admin must approve the fix; then apply the diff yourself and click “Verify live application”."))
      : i.status === "NEEDS_REVIEW" ? h("div", { class: "banner info" }, "No safe automatic fix was verified for this incident. Investigate manually" + (fix && fix.source === "llm" ? " (an unverified AI suggestion is shown on the Suggested fix tab)." : ".")) : i.status === "FAILED" ? h("div", { class: "banner error" }, "The proposed patch failed in the sandbox. Open the Tests tab for the reasons, then re-run diagnosis.") : null;
    const idx = STAGES.indexOf(i.status);
    const stepper = h("ol", { class: "stepper", "aria-label": "Incident progress" }, STAGES.map((s, n) => h("li", { class: (n < idx || (i.status === "RESOLVED") ? "done" : n === idx ? "now" : "") }, h("span", { class: "dotn" }, n < idx || i.status === "RESOLVED" ? "✓" : n + 1), h("span", {}, s === "AWAITING_APPROVAL" ? "Ready to test" : DG.STATUS[s]))));
    const actions = h("div", { class: "actions" }, A.diagnose ? run(i.status === "DETECTED" ? "Run AI diagnosis" : "Re-run diagnosis", "diagnose", "Diagnosis finished") : null, A.test_fix ? run("Run sandbox tests", "test-fix", "Sandbox test finished", { title: "Run the fix in a sandbox?", text: "The patch is applied to a temporary COPY of the sample app and tested there. Your real code is never modified.", confirmLabel: "Run tests" }) : null,
      A.verify ? run("Verify in sandbox", "verify", "Sandbox verification finished") : null, A.review ? recommend : null, A.approve ? decide("approve") : null, A.reject ? decide("reject") : null,
      A.verify_production ? run("Verify live application", "verify-production", "Live check finished") : null, h("a", { class: "btn", href: `/api/incidents/${i.id}/postmortem?download=1`, download: `postmortem-${i.id}.md` }, "Download postmortem"),
      !A.diagnose && !A.review && !A.approve && !A.assign && !A.verify_production ? h("span", { class: "muted" }, "Read-only access: you can view this incident but not change it.") : null);
    const panels = {
      overview: () => h("div", { class: "grid2" },
        DG.card("What happened", h("dl", { class: "dl" }, h("dt", {}, "Error"), h("dd", {}, h("b", {}, i.error_type)), h("dt", {}, "Message"), h("dd", {}, i.message), h("dt", {}, "Location"), h("dd", { class: "mono" }, `${i.file}:${i.function}`), h("dt", {}, "Endpoint"), h("dd", { class: "mono" }, i.endpoint || "-"),
          h("dt", {}, "Application"), h("dd", {}, d.application ? d.application.name : "-"), h("dt", {}, "First detected"), h("dd", {}, DG.time(i.created_at)), h("dt", {}, "Last seen"), h("dd", {}, DG.time(i.last_seen) + ` (${i.occurrence_count} occurrence${i.occurrence_count === 1 ? "" : "s"})`),
          h("dt", {}, "Escalated"), h("dd", {}, i.escalated ? "Yes, " + DG.time(i.escalated_at) : "No"), h("dt", {}, "Fix decision"), h("dd", {}, DG.approvalBadge(i.approval_status)), h("dt", {}, "Resolution"), h("dd", {}, DG.prodBadge(i), i.verification ? h("span", { class: "muted" }, " " + i.verification) : null))),
        DG.card("Stack trace analysis", d.stack.frames.length ? h("div", {}, h("p", { class: "muted" }, d.stack.exc_type ? `${d.stack.exc_type}: ${d.stack.exc_message}` : ""), h("ol", { class: "frames" }, d.stack.frames.map((f) => h("li", { class: (f.is_library ? "lib " : "") + (d.stack.culprit && f.file === d.stack.culprit.file && f.line === d.stack.culprit.line && f.func === d.stack.culprit.func ? "culprit" : "") }, h("span", { class: "mono small" }, `${f.file.split("/").slice(-2).join("/")}:${f.line} in ${f.func}()`), f.code ? h("code", {}, f.code) : null, f.is_library ? h("small", { class: "muted" }, "library") : null))), h("details", {}, h("summary", {}, "Raw traceback"), h("pre", { class: "out" }, i.traceback)))
          : DG.empty("No stack trace was logged", "The application logged only an error summary, so the failing line cannot be identified. Log full tracebacks for stronger diagnosis.") )),
      diagnosis: () => diag ? DG.card("Diagnosis", h("div", { class: "diag" }, h("div", { class: "row wrap" }, DG.badge(diag.source === "llm" ? "AI model" : "Rule-based", diag.source === "llm" ? "purple" : "blue", "Where this diagnosis came from"), diag.confidence != null ? h("span", { class: "conf" }, h("span", {}, "Confidence " + Math.round(diag.confidence * 100) + "% (" + (diag.confidence >= 0.75 ? "high" : diag.confidence >= 0.5 ? "medium" : "low") + ")"), DG.charts.meter(diag.confidence, diag.confidence >= 0.75 ? "g" : diag.confidence >= 0.5 ? "a" : "r")) : DG.badge("No confidence reported", "muted")),
        h("p", { class: "note" }, diag.confidence_note || ""), h("h4", {}, "Likely root cause"), h("p", {}, diag.root_cause), diag.explanation ? [h("h4", {}, "Explanation"), h("p", {}, diag.explanation)] : null,
        h("h4", {}, "Supporting evidence"), diag.evidence.length ? h("ul", { class: "evidence" }, diag.evidence.map((e) => h("li", {}, e))) : h("p", { class: "muted" }, "No evidence recorded."), h("h4", {}, "Recommended action"), h("p", {}, diag.solution), h("small", { class: "muted" }, "Diagnosed " + DG.time(diag.ts))))
        : DG.card("Diagnosis", DG.empty("Not diagnosed yet", A.diagnose ? "Click “Run AI diagnosis” above." : "An Engineer or Admin can run the diagnosis.")),
      fix: () => !fix ? DG.card("Suggested fix", DG.empty("No fix proposed", i.status === "DETECTED" ? "Run the diagnosis first." : "No safe automatic fix exists for this error type.")) : h("div", {},
        DG.card("Suggested fix", h("div", {}, h("div", { class: "row wrap" }, fix.verified ? DG.badge("Built-in, sandbox-testable", "green") : DG.badge("Unverified AI suggestion: never executed by DevGuard", "amber"), DG.approvalBadge(i.approval_status)), h("p", {}, fix.explanation),
          !fix.verified ? h("div", { class: "banner warn" }, "This patch was written by a language model. DevGuard does not run it or apply it. Read it critically and test it yourself before use. It cannot be approved here.") : null, DG.diff(fix),
          h("p", { class: "muted small" }, "DevGuard never modifies your real source files. Approving records a decision; you apply the change."))),
        DG.card("Review and approval history", (d.approvals || []).length ? DG.table([{ label: "When", render: (a) => DG.time(a.ts) }, { label: "Reviewer", render: (a) => `${a.reviewer} (${a.role || "-"})` }, { label: "Decision", render: (a) => DG.badge(a.decision.replace("_", " "), a.decision === "approved" ? "green" : a.decision === "rejected" ? "red" : "muted") }, { label: "Note", render: (a) => a.note || "" }], d.approvals) : DG.empty("No decisions yet"))),
      tests: () => d.tests.length ? h("div", {}, h("p", { class: "muted" }, "“Sandbox” results prove a patch works in a temporary copy. “Live application check” results come from the real running application."), d.tests.slice().reverse().map(DG.testRun)) : DG.card("Tests", DG.empty("No tests run yet", "Sandbox tests run after a fix is proposed; live checks can be run any time.")),
      discussion: () => DG.card("Investigation notes", h("div", {}, d.comments.length ? h("ul", { class: "comments" }, d.comments.map((c) => h("li", {}, h("div", { class: "who" }, h("b", {}, c.author), h("span", { class: "muted" }, " " + DG.time(c.ts))), h("p", {}, c.body)))) : DG.empty("No notes yet"),
        A.comment ? h("form", { class: "comment-form", onsubmit: async (e) => { e.preventDefault(); const ta = e.target.elements.body; const v = ta.value.trim(); if (!v) return; await DG.act(e.target.querySelector("button"), () => DG.post(`/api/incidents/${i.id}/comments`, { body: v }), "Note added"); reload(); } }, h("textarea", { name: "body", rows: 3, maxlength: 2000, placeholder: "Add an investigation note…", "aria-label": "Add an investigation note" }), h("button", { class: "btn primary", type: "submit" }, "Add note")) : h("p", { class: "muted" }, "Viewers cannot add notes."))),
      timeline: () => { const ev = [...d.events.map((e) => ({ ts: e.ts, t: e.event, x: e.detail })), ...d.comments.map((c) => ({ ts: c.ts, t: "NOTE", x: `${c.author}: ${c.body}` }))].sort((a, b) => a.ts - b.ts); return DG.card("Timeline", h("ol", { class: "timeline" }, ev.map((e) => h("li", {}, h("span", { class: "tt mono small" }, DG.time(e.ts)), DG.badge(e.t.replace(/_/g, " ").toLowerCase(), /FAIL|REJECT|STILL/.test(e.t) ? "red" : /RESOLVED|RECOVER|APPROVED|COMPLETE/.test(e.t) ? "green" : /ESCAL|ALERT/.test(e.t) ? "amber" : "blue"), h("span", {}, e.x || ""))))); },
    };
    body.replaceChildren(
      h("div", { class: "crumbs" }, h("a", { href: "#incidents" }, "← All incidents")),
      h("div", { class: "inc-head" }, h("div", {}, h("h2", { class: "mono" }, i.id), h("div", { class: "row wrap" }, DG.sev(i.severity), DG.status(i.status), DG.prodBadge(i), i.escalated ? DG.badge("Escalated", "amber") : null), h("p", { class: "inc-title" }, h("b", {}, i.error_type), ": " + i.message)),
        h("div", { class: "assign" }, h("label", {}, "Assignee"), assign || h("span", {}, d.assignee ? d.assignee.name : "Unassigned"))), stepper, banner, actions,
      h("div", { class: "tabs", role: "tablist" }, TABS.map(([k, t]) => h("a", { role: "tab", href: `#incidents/${i.id}/${k}`, "aria-selected": k === tab ? "true" : "false", class: k === tab ? "on" : "" }, t, k === "discussion" && d.comments.length ? h("span", { class: "cnt" }, d.comments.length) : null))), (panels[tab] || panels.overview)());
  }
  DG.register("incidents", { title: "Incident Management", render(root, route) { return route[1] ? incidentDetail(root, route[1], route[2] || "overview") : incidentList(root); } });
})();
