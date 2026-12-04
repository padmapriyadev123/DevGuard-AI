"use strict";
(function () {
  const { h } = DG; const state = { diag: { q: "", source: "" }, fix: { q: "", decision: "" }, an: { days: 30, app: "all" } };
  const match = (q, ...f) => !q || f.some((x) => String(x || "").toLowerCase().includes(q.toLowerCase()));
  const toolbar = (...kids) => h("div", { class: "toolbar" }, kids);
  const searchBox = (st, reload, ph) => h("input", { type: "search", placeholder: ph, value: st.q, maxlength: 100, "aria-label": ph, oninput: DG.debounce((e) => { st.q = e.target.value; reload(); }, 250) });
  const page = (root, bar, load, paint, interval) => { root.append(bar); let ctl; ctl = DG.live(root, { interval, load, paint: (b, d) => paint(b, d, () => ctl.reload()) }); return ctl; };

  // =============================================================== AI DIAGNOSIS
  DG.register("diagnosis", { title: "AI Diagnosis", render(root) {
    let ctl; const reload = () => ctl.reload(); const st = state.diag;
    const bar = toolbar(searchBox(st, reload, "Search incident, error or cause…"), DG.select([["", "All sources"], ["rule-based", "Rule-based"], ["llm", "AI model"]], st.source, { "aria-label": "Source", onchange: (e) => { st.source = e.target.value; reload(); } }));
    return (ctl = page(root, bar, () => DG.get("/api/records/diagnoses"), (body, rows) => {
      const f = rows.filter((r) => (!st.source || r.source === st.source) && match(st.q, r.incident_id, r.error_type, r.root_cause, r.message));
      body.replaceChildren(h("div", { class: "banner info" }, "Every diagnosis shows where it came from. “Rule-based” results come from stack-trace analysis and a fixed rule set; “AI model” results appear only when an LLM key is configured and it answered. Confidence is a heuristic score, not a probability."),
        f.length ? h("div", { class: "cards" }, f.map((r) => DG.card(null, h("div", { class: "diag" }, h("div", { class: "row wrap" }, DG.incLink(r.incident_id), DG.sev(r.severity), DG.badge(r.source === "llm" ? "AI model" : "Rule-based", r.source === "llm" ? "purple" : "blue"), DG.status(r.incident_status), h("span", { class: "muted" }, DG.ago(r.ts))),
          h("h4", {}, r.error_type + ": ", h("span", { class: "muted" }, (r.message || "").slice(0, 100))), r.confidence != null ? h("div", { class: "conf" }, h("span", {}, "Confidence " + Math.round(r.confidence * 100) + "%"), DG.charts.meter(r.confidence, r.confidence >= 0.75 ? "g" : r.confidence >= 0.5 ? "a" : "r")) : DG.badge("No confidence reported", "muted"),
          h("p", {}, h("b", {}, "Likely cause: "), r.root_cause), r.explanation ? h("p", { class: "muted" }, r.explanation) : null,
          r.evidence && r.evidence.length ? h("details", {}, h("summary", {}, `Evidence (${r.evidence.length})`), h("ul", { class: "evidence" }, r.evidence.map((e) => h("li", {}, e)))) : null, h("p", {}, h("b", {}, "Recommended: "), r.solution), h("a", { class: "btn small", href: `#incidents/${r.incident_id}/diagnosis` }, "Open incident"))))) : DG.empty("No diagnoses yet", "Open an incident and run the diagnosis."));
    }, 8000)); } });

  // =============================================================== SUGGESTED FIXES
  const DECIDABLE = ["AWAITING_APPROVAL", "RESOLVED", "FAILED", "NEEDS_REVIEW"];
  DG.register("fixes", { title: "Suggested Fixes", render(root) {
    let ctl; const reload = () => ctl.reload(); const st = state.fix;
    const bar = toolbar(searchBox(st, reload, "Search incident, file or explanation…"), DG.select([["", "All decisions"], ["pending", "Decision pending"], ["approved", "Approved"], ["rejected", "Rejected"]], st.decision, { "aria-label": "Decision", onchange: (e) => { st.decision = e.target.value; reload(); } }));
    return (ctl = page(root, bar, () => DG.get("/api/records/fixes"), (body, rows) => {
      const f = rows.filter((r) => (!st.decision || r.approval_status === st.decision) && match(st.q, r.incident_id, r.file, r.explanation, r.error_type));
      body.replaceChildren(h("div", { class: "banner info" }, "DevGuard only suggests code changes. It never edits your real source files. Approve or reject here; an approved diff is for you to apply and deploy."),
        f.length ? f.map((r) => DG.card(null, h("div", {}, h("div", { class: "row wrap" }, DG.incLink(r.incident_id), DG.sev(r.severity), DG.status(r.incident_status), r.verified ? DG.badge("Built-in, sandbox-testable", "green") : DG.badge("Unverified AI suggestion", "amber"), DG.approvalBadge(r.approval_status), h("span", { class: "muted" }, DG.ago(r.ts))),
          h("h4", {}, r.error_type + " in " + r.src_file + ":" + r.src_function), h("p", {}, r.explanation), DG.diff(r),
          h("div", { class: "actions" }, r.approval_status === "pending" && r.verified && r.incident_status === "RESOLVED" && DG.can("fixes.approve") ? DG.decisionBtn("approve", r.incident_id, reload) : null,
            r.approval_status === "pending" && DECIDABLE.includes(r.incident_status) && DG.can("fixes.approve") ? DG.decisionBtn("reject", r.incident_id, reload) : null, h("a", { class: "btn", href: `#incidents/${r.incident_id}/fix` }, "Open incident"),
            r.approval_status === "pending" && r.incident_status !== "RESOLVED" && r.verified ? h("span", { class: "muted small" }, "Approval opens after the sandbox tests pass.") : null)))) : DG.empty("No suggested fixes", "Fixes appear after an incident is diagnosed."));
    }, 8000)); } });

  // =============================================================== SANDBOX TESTING
  DG.register("sandbox", { title: "Sandbox Testing", render(root) {
    return DG.live(root, { interval: 6000, load: async () => { const [runs, ready] = await Promise.all([DG.get("/api/records/sandbox_tests"), DG.get("/api/incidents?status=AWAITING_APPROVAL")]); return { runs, ready }; },
      paint(body, { runs, ready }) {
        const ok = runs.filter((r) => r.passed === 1).length, bad = runs.filter((r) => r.passed === 0).length, avg = runs.length ? runs.reduce((a, r) => a + (r.duration || 0), 0) / runs.length : null;
        body.replaceChildren(h("div", { class: "banner info" }, "Each test run applies the suggested patch to a temporary COPY of the application, runs its tests in an isolated process with a time limit and memory/CPU limits, then deletes the copy. Your real code is never touched."),
          h("div", { class: "kpis" }, DG.kpi("Test runs", runs.length), DG.kpi("Passed", ok, "", ok ? "ok" : ""), DG.kpi("Failed", bad, "the patch was wrong", bad ? "bad" : ""), DG.kpi("Pass rate", runs.length ? DG.pct((100 * ok) / runs.length, 0) : "-"), DG.kpi("Average duration", avg != null ? avg.toFixed(2) + " s" : "-")),
          DG.card("Ready to test", ready.length ? DG.table([{ label: "Incident", render: (r) => DG.incLink(r.id) }, { label: "Error", render: (r) => r.error_type }, { label: "Severity", render: (r) => DG.sev(r.severity) }, { label: "", render: (r) => DG.can("sandbox.run") ? h("button", { class: "btn primary small", type: "button", onclick: async (e) => { const c = await DG.confirm({ title: "Run sandbox tests?", text: "The patch is tested on a temporary copy. Your real code is not modified.", confirmLabel: "Run tests" }); if (c) { await DG.act(e.target, () => DG.post(`/api/incidents/${r.id}/test-fix`), "Sandbox test finished"); location.hash = `#incidents/${r.id}/tests`; } } }, "Run tests") : h("span", { class: "muted" }, "Engineer or Admin") }], ready) : DG.empty("No fix is waiting for tests")),
          DG.card("Test history", runs.length ? h("div", {}, runs.map((t) => h("div", { class: "run-wrap" }, h("div", { class: "row wrap" }, DG.incLink(t.incident_id), h("span", { class: "muted" }, t.error_type)), DG.testRun(t)))) : DG.empty("No sandbox tests have been run yet")));
      } }); } });

  // =============================================================== RECOVERY VERIFICATION
  DG.register("recovery", { title: "Recovery Verification", render(root) {
    return DG.live(root, { interval: 6000, load: async () => { const [sb, live, inc] = await Promise.all([DG.get("/api/records/recovery_verification"), DG.get("/api/records/production_recovery"), DG.get("/api/incidents")]); return { sb, live, inc }; },
      paint(body, { sb, live, inc }) {
        const pendingSb = inc.filter((r) => r.status === "VERIFICATION"), toLive = inc.filter((r) => r.production_status !== "recovered" && ["RESOLVED", "NEEDS_REVIEW", "FAILED"].includes(r.status));
        const rec = new Set(live.filter((r) => r.passed === 1).map((r) => r.incident_id)).size, failing = inc.filter((r) => r.production_status === "still_failing").length;
        const btn = (r, path, label, okMsg) => DG.can("recovery.run") ? h("button", { class: "btn small primary", type: "button", onclick: async (e) => { await DG.act(e.target, () => DG.post(`/api/incidents/${r.id}/${path}`), okMsg); location.hash = `#incidents/${r.id}/tests`; } }, label) : h("span", { class: "muted" }, "Engineer or Admin");
        const hist = (rows, liveFlag) => rows.length ? DG.table([{ label: "Incident", render: (r) => DG.incLink(r.incident_id) }, { label: "Result", render: (r) => (r.passed === 1 ? DG.badge(liveFlag ? "Live app healthy" : "Passed in sandbox", "green") : r.passed === 0 ? DG.badge(r.category === "unreachable" ? "Unreachable" : liveFlag ? "Still failing" : "Failed", "red") : DG.badge("Could not run", "amber")) },
          { label: "Detail", render: (r) => h("span", { class: "muted small" }, (r.output || "").slice(0, 140)) }, { label: "When", render: (r) => DG.time(r.ts) }], rows) : DG.empty(liveFlag ? "No live checks yet" : "No sandbox verifications yet");
        body.replaceChildren(h("div", { class: "banner warn" }, h("b", {}, "Two different things are tracked here. "), "A SANDBOX pass means the patch works in a temporary copy. LIVE recovery means the real running application was checked and is healthy. A fix is only really recovered once the live check passes."),
          h("div", { class: "kpis" }, DG.kpi("Sandbox verifications passed", sb.filter((r) => r.passed === 1).length, `of ${sb.length}`), DG.kpi("Incidents recovered live", rec, "real application verified", rec ? "ok" : ""), DG.kpi("Still failing live", failing, "", failing ? "bad" : ""), DG.kpi("Sandbox-fixed, not yet live-verified", inc.filter((r) => r.status === "RESOLVED" && r.production_status !== "recovered").length, "", "warn")),
          h("div", { class: "grid2" }, DG.card("Waiting for sandbox verification", pendingSb.length ? DG.table([{ label: "Incident", render: (r) => DG.incLink(r.id) }, { label: "Error", render: (r) => r.error_type }, { label: "", render: (r) => btn(r, "verify", "Verify in sandbox", "Sandbox verification finished") }], pendingSb) : DG.empty("Nothing waiting")),
            DG.card("Verify the live application", toLive.length ? DG.table([{ label: "Incident", render: (r) => DG.incLink(r.id) }, { label: "Status", render: (r) => DG.status(r.status) }, { label: "Live status", render: (r) => DG.prodBadge(r) }, { label: "", render: (r) => btn(r, "verify-production", "Check now", "Live check finished") }], toLive.slice(0, 15)) : DG.empty("No incidents to check"))),
          DG.card("Live application checks (real recovery)", hist(live, true)), DG.card("Sandbox verifications", hist(sb, false)));
      } }); } });

  // =============================================================== ANALYTICS
  const SEV = { critical: "c-critical", high: "c-high", medium: "c-medium", low: "c-low" };
  DG.register("analytics", { title: "Analytics & Reports", render(root) {
    const st = state.an, bar = h("div", { class: "toolbar" }); root.append(bar); let ctl; const reload = () => ctl.reload();
    DG.get("/api/applications").then((apps) => bar.replaceChildren(DG.select([[7, "Last 7 days"], [30, "Last 30 days"], [90, "Last 90 days"], [365, "Last year"]], st.days, { "aria-label": "Period", onchange: (e) => { st.days = +e.target.value; reload(); } }), apps.length > 1 ? DG.appSelect(apps, st.app, (v) => { st.app = v; reload(); }, true) : null,
      h("span", { class: "spacer" }), h("span", { class: "muted" }, "Download:"), ...["incidents.csv", "summary.csv", "incidents.json", "summary.json"].map((f) => h("a", { class: "btn small", href: `/api/reports/${f}` + DG.qs({ days: st.days, app_id: st.app === "all" ? "" : st.app }), download: "" }, f)))).catch(() => {});
    ctl = DG.live(root, { interval: 15000, load: () => DG.get("/api/analytics" + DG.qs({ days: st.days, app_id: st.app === "all" ? "" : st.app })),
      paint(body, a) {
        const S = a.summary, T = S.totals, M = S.mttr, AV = S.availability, H = S.http;
        body.replaceChildren(h("div", { class: "kpis" }, DG.kpi("Total incidents", T.total, `${T.duplicates_suppressed} duplicate occurrences merged`), DG.kpi("Resolved", T.resolved, `${T.resolved_production} live-verified · ${T.resolved_sandbox_only} sandbox only`, "ok"), DG.kpi("Unresolved", T.unresolved, `${T.critical_open} critical`, T.unresolved ? "warn" : ""),
          DG.kpi("MTTR (live-verified)", M.production_s != null ? DG.dur(M.production_s) : "-", "detection to verified recovery"), DG.kpi("MTTR (sandbox)", M.sandbox_s != null ? DG.dur(M.sandbox_s) : "-", "detection to sandbox pass; not live"), DG.kpi("Availability", DG.pct(AV.pct, 2), AV.checks ? `from ${AV.checks} health checks` : "no checks in period", AV.pct == null ? "" : AV.pct >= 99 ? "ok" : "warn"),
          DG.kpi("Fixes approved / rejected", `${T.fix_approved} / ${T.fix_rejected}`), DG.kpi("HTTP 5xx rate", H.error_rate_pct != null ? DG.pct(H.error_rate_pct, 2) : "not reported", H.requests != null && H.samples ? `${DG.num(H.requests)} requests` : "", H.error_rate_pct > 5 ? "bad" : "")),
          h("div", { class: "grid2" }, DG.card("Incident trend", h("div", { id: "anTrend" })), DG.card("Severity distribution", h("div", { id: "anSev" }))),
          h("div", { class: "grid2" }, DG.card("Most frequent errors", S.top_errors.length ? DG.table([{ label: "Error", render: (r) => h("b", {}, r.error_type) }, { label: "Where", render: (r) => h("span", { class: "mono small" }, `${r.file}:${r.function}`) }, { label: "Incidents", class: "num", render: (r) => r.incidents }, { label: "Occurrences", class: "num", render: (r) => r.occurrences }, { label: "Last seen", render: (r) => DG.ago(r.last_seen) }], S.top_errors) : DG.empty("No errors in this period")),
            DG.card("Status breakdown", h("div", { id: "anStatus" }))),
          h("div", { class: "grid2" }, DG.card("Health-check response time", h("div", { id: "anResp" })), DG.card("MTTR by severity", h("div", { id: "anMttr" }))));
        DG.charts.bars(body.querySelector("#anTrend"), { label: "Incident trend (UTC days)", emptyText: "No incidents in this period.", data: S.trend.map((d) => ({ label: d.day.slice(5), full: d.day, parts: ["critical", "high", "medium", "low"].map((k) => ({ key: k, name: DG.cap(k), cls: SEV[k], value: d[k] || 0 })) })) });
        DG.charts.donut(body.querySelector("#anSev"), { label: "Severity distribution", centre: "incidents", parts: ["critical", "high", "medium", "low"].map((k) => ({ label: DG.cap(k), cls: SEV[k], value: (S.by_severity.find((x) => x.severity === k) || {}).n || 0 })) });
        DG.charts.donut(body.querySelector("#anStatus"), { label: "Status breakdown", centre: "incidents", parts: S.by_status.map((x, n) => ({ label: DG.STATUS[x.status] || x.status, cls: "c" + ((n % 5) + 1), value: x.n })) });
        DG.charts.line(body.querySelector("#anResp"), { label: "Health-check response time", yFmt: (v) => Math.round(v) + " ms", tipY: DG.ms, area: true, series: [{ name: "Response", cls: "c1", points: a.response_times.map((r) => [r.ts, r.response_ms]) }] });
        DG.charts.bars(body.querySelector("#anMttr"), { label: "MTTR by severity (minutes)", emptyText: "No resolved incidents in this period.", data: ["critical", "high", "medium", "low"].filter((k) => M.by_severity_s[k] != null).map((k) => ({ label: DG.cap(k), full: DG.cap(k) + " (" + DG.dur(M.by_severity_s[k]) + ")", parts: [{ key: k, name: "Minutes", cls: SEV[k], value: Math.round(M.by_severity_s[k] / 6) / 10 }] })) });
      } });
    return ctl; } });
})();
