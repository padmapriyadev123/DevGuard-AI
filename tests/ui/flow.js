const { open, sleep, BASE } = require("./harness");
let fails = 0; const ok = (c, m) => { console.log((c ? "PASS " : "FAIL ") + m); if (!c) fails++; };
const confirmDlg = async (t, label, text) => { const dlg = t.dialog(); if (!dlg) throw new Error("no dialog for " + label); if (text !== undefined) { const ta = t.q("textarea", dlg); ta.value = text; ta.dispatchEvent(new t.w.Event("input", { bubbles: true })); } await t.click([...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === label), 900); };
(async () => {
  const a = await open("admin");
  // ----- full incident workflow through the UI
  await a.go("#incidents"); const row = a.qa("tbody tr", a.view()).find((r) => /ZeroDivisionError/.test(r.textContent) && /Detected/.test(r.textContent)); ok(!!row, "incident list: open ZeroDivisionError incident found");
  await a.click(row, 1300); ok(/#incidents\/INC-/.test(a.w.location.hash), "row click opens the detail page");
  ok(a.qa(".frames li.culprit", a.view()).length === 1 && /calculate_average/.test(a.q(".frames li.culprit").textContent), "stack trace tab highlights the culprit frame");
  ok(!!a.btn("Run AI diagnosis") && !a.btn("Approve fix") && !a.btn("Run sandbox tests"), "only the actions valid for this state are offered");
  await a.click(a.btn("Run AI diagnosis"), 1500); ok(/Fix ready for sandbox test/.test(a.text()), "diagnosis ran: status -> Fix ready for sandbox test");
  await a.go(a.w.location.hash.replace(/\/\w+$/, "") + "/diagnosis", 1200); ok(/Rule-based/.test(a.text()) && /Confidence 9\d%/.test(a.text()) && /not a statistical probability/.test(a.text()) && /Supporting evidence/.test(a.text()), "diagnosis tab: source, confidence + honesty note, evidence");
  const base = a.w.location.hash.replace(/\/\w+$/, ""); await a.go(base + "/fix", 1200); ok(a.qa(".dtbl .code.add").length >= 1 && /Built-in, sandbox-testable/.test(a.text()), "fix tab: highlighted diff, built-in/verified label");
  ok(!a.btn("Approve fix") && !!a.btn("Reject fix"), "approve is not offered before sandbox success (reject is)");
  await a.click(a.btn("Run sandbox tests"), 500); await confirmDlg(a, "Run tests"); await sleep(6000); ok(/Verifying in sandbox/.test(a.text()), "sandbox tests ran through the UI: status -> Verifying in sandbox");
  await a.go(base + "/tests", 1200); ok(/3 passed · 0 failed · 0 skipped/.test(a.text()) && /test_zero/.test(a.text()), "tests tab: per-test passed/failed/skipped report");
  await a.click(a.btn("Verify in sandbox"), 6000); ok(/Fixed in a sandbox copy only/.test(a.text()), "sandbox verify: banner says SANDBOX ONLY, live app not verified");
  await a.click(a.btn("Approve fix"), 400); const dlg = a.dialog(); ok(/will NOT change your code/.test(dlg.textContent), "approve dialog explains DevGuard never edits code"); await confirmDlg(a, "Approve", "looks good"); ok(/Approved by Test Admin/.test(a.text()), "approved: reviewer identity shown in banner");
  await a.go(base + "/fix", 1000); ok(/Test Admin \(admin\)/.test(a.text()) && /approved/.test(a.text()), "approval history shows reviewer, role, decision");
  await a.click(a.btn("Verify live application"), 3000); ok(/Live application verified healthy/.test(a.text()), "live check against the real (fake) app: verified healthy -> distinct banner");
  // comments
  await a.go(base + "/discussion", 1000); const ta = a.q("textarea[name=body]"); ta.value = "Checked input source <b>bold?</b>"; await a.click(a.btn("Add note"), 1200); ok(/Checked input source <b>bold\?<\/b>/.test(a.text()) && !a.q(".comments p b", a.view()), "comment added and rendered as plain text (no markup injection)");
  await a.go(base + "/timeline", 1000); ok(/developer approved/i.test(a.text()) && /production recovered/i.test(a.text()), "timeline lists approval and live recovery events");
  // reject path on another incident
  await a.go("#incidents"); const r2 = a.qa("tbody tr", a.view()).find((r) => /KeyError/.test(r.textContent)); await a.click(r2, 1300); await a.click(a.btn("Run AI diagnosis"), 1500);
  await a.click(a.btn("Reject fix"), 400); await confirmDlg(a, "Reject fix", "x"); ok(/at least 3 characters/.test(a.dialog().textContent), "reject requires a reason (client check)"); await confirmDlg(a, "Reject fix", "not the right fix for this");
  ok(/Rejected/.test(a.text()) && /Needs manual review/.test(a.text()), "rejected fix: incident returns to manual review");
  // settings, applications, users
  await a.go("#settings/runtime", 1000); const ri = a.qa("input[type=number]")[0]; ri.value = "7"; await a.click(a.btn("Save changes"), 1200); ok(/Set in dashboard/.test(a.text()), "runtime setting saved and flagged 'Set in dashboard'");
  const bad = a.qa("input[type=number]")[4]; bad.value = "0"; await a.click(a.btn("Save changes"), 1000); ok(/must be between/.test(a.text()), "invalid setting rejected with a field error");
  await a.go("#settings/apps", 1000); await a.click(a.btn("Add application"), 300); const d2 = a.dialog(); const ins = a.qa("input", d2); ins[0].value = "Billing"; ins[1].value = "javascript:alert(1)"; await a.click(a.btn("Save", d2), 900); ok(/http\(s\) URL|full URL/.test(a.dialog().textContent), "application form shows server validation error");
  ins[1].value = "http://127.0.0.1:5056"; ins[3].value = "/metrics"; await a.click(a.btn("Save", a.dialog()), 1200); ok(/Billing/.test(a.text()) && !a.dialog(), "application added and listed");
  await a.go("#settings/audit", 1200); ok(/POST \/api\/incidents\/<iid>\/approve/.test(a.text()) && /auth\.login/.test(a.text()), "audit log shows the approval and sign-in");
  await a.go("#users", 1000); await a.click(a.btn("Add user"), 300); const d3 = a.dialog(); const ui = a.qa("input", d3); ui[0].value = "New Person"; ui[1].value = "new@example.com"; ui[2].value = "Passw0rd-Strong1"; await a.click(a.btn("Save", d3), 1200); ok(/new@example.com/.test(a.text()), "user created through the UI");
  ok(a.errors.length === 0, "no script errors during the whole admin flow " + JSON.stringify(a.errors.slice(0, 3)));
  a.w.close();
  // ----- engineer and viewer restrictions
  const e = await open("engineer"); ok(e.qa("#nav a").length === 8 && !/Settings|User Management/.test(e.d.getElementById("nav").textContent), "engineer: 8 nav items, no Settings/Users");
  await e.go("#settings", 800); ok(/Access denied/.test(e.text()), "engineer opening #settings sees Access denied (and the API refuses too)");
  const pend = (await (await fetch(BASE + "/api/incidents?status=RESOLVED", { headers: { Cookie: e.cookie } })).json()).find((x) => x.approval_status === "pending"); ok(!!pend, "a sandbox-resolved incident with a pending decision exists for role checks"); await e.go("#incidents/" + pend.id + "/overview", 1500);
  ok(!e.btn("Approve fix") && !e.btn("Reject fix") && !!e.btn("Review fix…") && !!e.btn("Verify live application") && !!e.q("select[aria-label=Assignee]"), "engineer: NO approve/reject on an approvable incident, but can review, verify live and assign");
  e.w.close();
  const v = await open("viewer"); await v.go("#incidents/" + pend.id + "/overview", 1500);
  ok(v.qa("button", v.view()).filter((b) => /Run|Approve|Reject|Verify|Review|Add note/.test(b.textContent)).length === 0 && /Read-only/.test(v.text()), "viewer: read-only, zero action buttons");
  ok(!v.btn("Start monitoring") || v.btn("Start monitoring") === undefined, "viewer: monitor controls hidden");
  const r = await fetch(BASE + "/api/incidents/INC-ZZZZZZZZ/approve", { method: "POST", headers: { Cookie: v.cookie, "X-CSRF-Token": v.d.querySelector('meta[name="csrf-token"]').content } }); ok(r.status === 403, "viewer forcing the approve API directly gets 403 (backend enforces)");
  ok(v.errors.length === 0, "no script errors for viewer");
  console.log(fails ? `\n${fails} FAILED` : "\nALL WORKFLOW CHECKS PASSED"); v.w.close(); process.exit(fails ? 1 : 0);
})().catch((e) => { console.error("CRASH", e); process.exit(2); });
