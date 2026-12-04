const { open } = require("./harness");
let fails = 0; const ok = (c, m) => { console.log((c ? "PASS " : "FAIL ") + m); if (!c) fails++; };
(async () => {
  const t = await open("admin");
  ok(t.errors.length === 0, "boot: no script errors " + JSON.stringify(t.errors.slice(0, 2)));
  ok(t.qa("#nav a").length === 10, "admin sees 10 nav items: " + t.qa("#nav a").map((a) => a.textContent).join("|"));
  const pages = ["overview", "monitoring", "incidents", "diagnosis", "fixes", "sandbox", "recovery", "analytics", "settings/runtime", "settings/apps", "settings/notify", "settings/audit", "settings/env", "users"];
  for (const p of pages) {
    await t.go("#" + p, 1100);
    const err = t.q(".banner.error:not([hidden])", t.view()), sk = t.q(".skeleton", t.view());
    ok(!err && !sk && t.text().trim().length > 40, `page #${p} renders (${t.qa("table", t.view()).length} tables, ${t.qa("svg", t.view()).length} svgs)` + (err ? " ERR: " + err.textContent : ""));
  }
  await t.go("#overview"); ok(t.qa(".kpi").length >= 8 && t.qa("svg.chart, svg.donut").length >= 2, "overview: KPI cards and charts drawn");
  ok(t.text().includes("Application health") && /Healthy/.test(t.text()), "overview shows REAL health from monitor (Healthy)");
  await t.go("#monitoring"); ok(/Requests/.test(t.text()) && /55(\.0)? MB/.test(t.text()) && !/does not expose a metrics/.test(t.text()), "monitoring shows reported memory/metrics from the monitored app");
  await t.go("#incidents"); const rows = t.qa("tbody tr", t.view()); ok(rows.length >= 2, "incident list has rows: " + rows.length);
  ok(!t.q("img", t.view()), "hostile <img onerror> in an error message is rendered as text, not markup"); ok(t.text().includes("<img src=x onerror=alert(1)>"), "hostile text is shown literally");
  await t.go("#analytics", 1300); ok(/Total incidents/.test(t.text()) && t.qa("a[download]", t.view()).length === 4, "analytics: KPIs + 4 download links");
  await t.go("#fixes", 1100); ok(t.qa(".dtbl", t.view()).length >= 1 && t.qa(".code.add", t.view()).length >= 1, "fixes: side-by-side diff with highlighted added lines");
  console.log(fails ? `\n${fails} FAILED` : "\nALL PAGE CHECKS PASSED"); t.w.close(); process.exit(fails ? 1 : 0);
})().catch((e) => { console.error("CRASH", e); process.exit(2); });
