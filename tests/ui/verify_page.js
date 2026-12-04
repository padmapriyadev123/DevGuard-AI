// jsdom test of the email-verification page script (static/verify.js) on the REAL rendered page. Run: node verify_page.js (needs `npm install` first)
const { JSDOM } = require("jsdom"); const { execFileSync } = require("child_process"); const fs = require("fs"); const path = require("path");
let fails = 0; const ok = (c, m) => { console.log((c ? "PASS " : "FAIL ") + m); if (!c) fails++; }; const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const html = execFileSync(process.env.PYTHON || "python", [path.join(__dirname, "render_verify_page.py")], { encoding: "utf8" });
  ok(/Verify your email/.test(html) && /one-time-code/.test(html) && !/<script>[^<]/.test(html), "page renders; no inline scripts (CSP-safe)");
  const dom = new JSDOM(html, { runScripts: "outside-only", pretendToBeVisual: true }); const w = dom.window, d = w.document;
  w.eval(fs.readFileSync(path.join(__dirname, "../../static/verify.js"), "utf8"));
  const input = d.querySelector(".otp-input"), expiry = d.querySelector("[data-expiry-time]"), rbtn = d.querySelector("[data-resend-btn]"), cd = () => d.querySelector("[data-cooldown-time]");
  input.value = "12a-34 56789"; input.dispatchEvent(new w.Event("input", { bubbles: true })); ok(input.value === "123456", "input keeps digits only and at most 6: '" + input.value + "'");
  input.value = "abc"; input.dispatchEvent(new w.Event("input", { bubbles: true })); ok(input.value === "", "letters are removed");
  const e0 = expiry.textContent, c0 = Number(cd().textContent); ok(/^[45]:\d\d$/.test(e0), "expiry countdown starts near 5:00 (" + e0 + ")"); ok(rbtn.disabled && c0 >= 55 && c0 <= 60, "resend is disabled with a ~60 s countdown (" + c0 + ")");
  await sleep(2300); ok(expiry.textContent !== e0, "expiry countdown ticks (" + e0 + " -> " + expiry.textContent + ")"); ok(cd() && Number(cd().textContent) <= c0 - 2, "resend countdown ticks (" + c0 + " -> " + cd().textContent + ")");
  console.log(fails ? `\n${fails} FAILED` : "\nALL VERIFY-PAGE CHECKS PASSED"); w.close(); process.exit(fails ? 1 : 0);
})().catch((e) => { console.error("CRASH", e); process.exit(2); });
