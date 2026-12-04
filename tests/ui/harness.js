const { JSDOM, VirtualConsole } = require("jsdom");
const BASE = "http://127.0.0.1:5055";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function login(email) {
  let r = await fetch(BASE + "/login"); const html = await r.text(); let cookie = r.headers.getSetCookie().map((c) => c.split(";")[0]).join("; ");
  const tok = html.match(/name="csrf_token" value="([^"]+)"/)[1];
  r = await fetch(BASE + "/login", { method: "POST", redirect: "manual", headers: { "Content-Type": "application/x-www-form-urlencoded", Cookie: cookie }, body: new URLSearchParams({ email, password: "Passw0rd-test", csrf_token: tok }) });
  if (r.status !== 303) throw new Error("login failed " + r.status);
  cookie = r.headers.getSetCookie().map((c) => c.split(";")[0]).join("; ") || cookie; return cookie;
}
async function open(role) {
  const cookie = await login(`${role}@example.com`); const errors = [];
  const vc = new VirtualConsole(); vc.on("jsdomError", (e) => errors.push("jsdomError: " + (e.detail || e.message))); vc.on("error", (...a) => errors.push("console.error: " + a.join(" ")));
  const html = await (await fetch(BASE + "/", { headers: { Cookie: cookie } })).text();
  const dom = new JSDOM(html, { url: BASE + "/", runScripts: "dangerously", resources: "usable", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.fetch = (u, o = {}) => fetch(new URL(u, BASE), { ...o, headers: { ...(o.headers || {}), Cookie: cookie }, redirect: "manual" });
      w.HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); this.open = true; };
      w.HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); this.open = false; this.dispatchEvent(new w.Event("close")); };
      w.scrollTo = () => {}; w.matchMedia = () => ({ matches: false, addEventListener() {} });
    } });
  const w = dom.window, d = w.document;
  const api = {
    w, d, errors, cookie,
    async go(hash, ms = 900) { w.location.hash = hash; await sleep(ms); },
    view: () => d.getElementById("view"), text: () => d.getElementById("view").textContent,
    q: (s, root) => (root || d).querySelector(s), qa: (s, root) => [...(root || d).querySelectorAll(s)],
    btn: (label, root) => [...(root || d).querySelectorAll("button,a.btn")].find((b) => b.textContent.trim() === label && !b.hidden),
    async click(el, ms = 700) { if (!el) throw new Error("element not found"); el.dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true })); await sleep(ms); },
    async type(el, v) { el.value = v; el.dispatchEvent(new w.Event("input", { bubbles: true })); el.dispatchEvent(new w.Event("change", { bubbles: true })); },
    dialog: () => d.querySelector("dialog[open]"),
  };
  await sleep(1200); return api;
}
module.exports = { open, sleep, BASE };
