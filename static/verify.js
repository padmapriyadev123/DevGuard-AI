"use strict";
/* Email verification page: digits-only code box, expiry and resend countdowns. The page also works without JavaScript (both forms post normally).
   Countdowns use the seconds the SERVER sent (not the browser clock), so a wrong device clock cannot mislead the user. */
(function () {
  const input = document.querySelector(".otp-input");
  if (input) input.addEventListener("input", () => { const v = input.value.replace(/\D/g, "").slice(0, 6); if (v !== input.value) input.value = v; if (v.length === 6) input.setAttribute("aria-invalid", "false"); });
  const fmt = (s) => Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  const exp = document.getElementById("otp-expiry"), timeEl = document.querySelector("[data-expiry-time]");
  let left = exp ? Number(exp.dataset.expires) : 0;
  const tick = () => {
    if (!exp) return;
    if (left > 0) { left -= 1; if (timeEl) timeEl.textContent = fmt(left); }
    if (left <= 0) { exp.textContent = "This code has expired. Request a new one below."; const v = document.querySelector("[data-verify-btn]"); if (v) v.disabled = true; clearInterval(t1); }
  };
  const t1 = left > 0 ? setInterval(tick, 1000) : null;
  const rf = document.querySelector("[data-resend-form]"), rb = document.querySelector("[data-resend-btn]"); let cd = rf ? Number(rf.dataset.cooldown) : 0;
  if (rb && cd > 0) {
    const t2 = setInterval(() => { cd -= 1; if (cd > 0) { const s = rb.querySelector("[data-cooldown-time]"); if (s) s.textContent = String(cd); } else { clearInterval(t2); rb.disabled = false; rb.textContent = "Resend code"; } }, 1000);
  }
  // a fresh page load after a successful resend must not leave the Verify button disabled by an old expiry
  window.addEventListener("pageshow", () => { const v = document.querySelector("[data-verify-btn]"); if (v && left > 0) v.disabled = false; });
})();
