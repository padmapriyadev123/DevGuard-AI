"use strict";
/* Small helpers for the login, registration and profile pages. The forms also work without JavaScript. */
document.querySelectorAll("[data-toggle-pw]").forEach(btn => {
  const input = btn.parentElement.querySelector("input");
  btn.addEventListener("click", () => {
    const show = input.type === "password"; input.type = show ? "text" : "password";
    btn.textContent = show ? "Hide" : "Show"; btn.setAttribute("aria-pressed", String(show)); btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
  });
});
const pw = document.querySelector('input[name="password"][autocomplete="new-password"]'), cf = document.querySelector('input[name="confirm_password"]'), msg = document.querySelector("[data-match-msg]");
if (pw && cf && msg) {
  const check = () => { const bad = cf.value !== "" && pw.value !== cf.value; msg.hidden = !bad; cf.setAttribute("aria-invalid", String(bad)); };
  pw.addEventListener("input", check); cf.addEventListener("input", check);
}
document.querySelectorAll("form").forEach(f => f.addEventListener("submit", () => { const b = f.querySelector('button[type="submit"]'); if (b && f.checkValidity()) { b.disabled = true; setTimeout(() => { b.disabled = false; }, 4000); } }));
window.addEventListener("pageshow", e => { document.querySelectorAll('button[type="submit"]').forEach(b => { b.disabled = false; }); if (e.persisted && /^\/(profile)/.test(location.pathname)) location.reload(); });
document.querySelectorAll("time.ts").forEach(t => { const v = Number(t.dataset.ts); if (v) t.textContent = new Date(v * 1000).toLocaleString(); });
