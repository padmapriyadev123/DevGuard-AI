"""Email OTP verification for self-registration. Nothing here knows about Flask.

Security design (each point is covered by tests):
* The code is 6 digits from `secrets` (cryptographically secure). Only a keyed HMAC hash is stored (key = the app secret, plus a per-code salt), never the code.
* A code lives 5 minutes, allows 5 wrong guesses, and works ONCE. A new code invalidates the old one. Expired / used / locked codes are dead.
* Verification runs in one write transaction (BEGIN IMMEDIATE): two simultaneous requests cannot both consume a code or both skip the attempt counter.
* The code is bound to the BROWSER that started the registration (a random token held in that browser's signed session; only its hash is stored),
  so a code mailed to an address cannot be used by someone else's browser, and re-registering over a pending account cannot hijack it.
* Sending is rate-limited (60 s between codes per account, 5 per hour per address, 20 per hour per IP); guessing is rate-limited per IP.
* A failed email send leaves no usable code behind and does not start the cooldown.
* Codes, passwords and SMTP credentials are never logged or returned. Errors shown to people are fixed texts."""
import hashlib, hmac, html, logging, re, secrets, time
import config, notifications
from auth import service
from database import db
from incidents import retry

TTL, COOLDOWN, MAX_ATTEMPTS = 300, 60, 5          # seconds, seconds, wrong guesses per code
SEND_PER_HOUR_EMAIL, SEND_PER_HOUR_IP, VERIFY_PER_15MIN_IP = 5, 20, 40
log = logging.getLogger("devguard.otp")

class OtpError(service.AuthError): status = 400
class OtpInvalid(OtpError):
    def __init__(self, message, remaining=None): super().__init__(message); self.remaining = remaining
class OtpExpired(OtpError): pass
class OtpLocked(OtpError): status = 429
class OtpCooldown(service.RateLimited): pass
class MailUnavailable(service.AuthError):
    status = 503

def generate_code(): return f"{secrets.randbelow(1_000_000):06d}"            # leading zeros are kept: "000042"
def _hash(salt, uid, code): return f"{salt}${hmac.new(config.secret_key().encode(), f'devguard-otp|{salt}|{uid}|{code}'.encode(), hashlib.sha256).hexdigest()}"
def _bind_hash(bind): return hashlib.sha256(("devguard-otp-bind|" + bind).encode()).hexdigest()
def new_binding(): return secrets.token_urlsafe(24)
def mask_email(e):
    local, _, domain = e.partition("@"); return (local[:1] + "*" * max(1, min(len(local) - 1, 6))) + "@" + domain
def available(): return notifications.direct_email_configured()

# ---------- the emails ----------
def _otp_mail(name, code):
    minutes = TTL // 60
    text = (f"Hello {name},\n\nYour DevGuard AI verification code is:\n\n    {code}\n\nIt expires in {minutes} minutes and can be used once. Enter it on the verification page to finish creating your account.\n\n"
            "If you did not try to create a DevGuard AI account, ignore this email: nothing happens unless this code is entered.\nNever share this code. DevGuard AI will never ask you for it.\n")
    page = (f'<div style="font-family:Arial,Helvetica,sans-serif;max-width:480px;margin:auto;color:#16213a"><h2 style="margin:0 0 12px">Verify your email</h2><p>Hello {html.escape(name)},</p>'
            f'<p>Your DevGuard AI verification code is:</p><p style="font-size:32px;letter-spacing:8px;font-weight:700;background:#f3f6fb;padding:14px;text-align:center;border-radius:8px">{code}</p>'
            f'<p>It expires in {minutes} minutes and can be used once.</p><p style="color:#5b6b88;font-size:13px">If you did not try to create a DevGuard AI account, ignore this email. Never share this code with anyone.</p></div>')
    return "Your DevGuard AI verification code", text, page
def _notice_mail(name):
    base = notifications.public_url()
    text = (f"Hello {name},\n\nSomeone (hopefully you) tried to create a DevGuard AI account with this email address, but an account already exists.\n"
            f"Just sign in{(' at ' + base + '/login') if base else ''}. No verification code is needed.\n\nIf this was not you, you can ignore this email; your account was not changed.\n")
    return "DevGuard AI account already exists", text, None
def _send(to, subject, text, html_body):
    def once(): notifications.send_direct_email(to, subject, text, html_body)
    retry.call(once, attempts=2, base=0.5, transient=notifications.TRANSIENT)

# ---------- issuing codes ----------
def issue(uid, email, name, bind, ip):
    """Create and email a new code for this account. Returns seconds until it expires. Raises OtpCooldown, RateLimited or MailUnavailable."""
    service._rate_check("otp_send_email", email, SEND_PER_HOUR_EMAIL, 3600, "Too many codes were requested for this address. Try again later.")
    service._rate_check("otp_send_ip", ip, SEND_PER_HOUR_IP, 3600, "Too many codes were requested from this address. Try again later.")
    now, code, salt = time.time(), generate_code(), secrets.token_hex(8)
    def reserve(c):
        last = c.execute("SELECT MAX(created_at) FROM email_otps WHERE user_id=?", (uid,)).fetchone()[0]
        if last and now - last < COOLDOWN: return None, int(COOLDOWN - (now - last)) + 1     # checked and reserved in ONE transaction: simultaneous resends cannot both pass
        return c.execute("INSERT INTO email_otps(user_id,otp_hash,binding_hash,created_at,expires_at) VALUES(?,?,?,?,?)", (uid, _hash(salt, uid, code), _bind_hash(bind), now, now + TTL)).lastrowid, 0
    oid, wait = db.transact(reserve)
    if oid is None: raise OtpCooldown(f"Please wait {wait} seconds before requesting another code.", wait)
    service._rate_hit("otp_send_email", email); service._rate_hit("otp_send_ip", ip)
    try: _send(email, *_otp_mail(name, code))
    except Exception as e:
        db.run("DELETE FROM email_otps WHERE id=?", (oid,))              # nothing was delivered, so there must be no usable code and no cooldown
        log.error("OTP email could not be sent (%s)", type(getattr(e, "last", e)).__name__)  # class name of the real cause only: never the message (it could contain credentials) and never the code
        raise MailUnavailable("We could not send the email right now. Please try again in a moment.")
    def activate(c):
        c.execute("UPDATE email_otps SET sent_at=? WHERE id=?", (time.time(), oid))
        c.execute("UPDATE email_otps SET invalidated_at=? WHERE user_id=? AND id!=? AND used_at IS NULL AND invalidated_at IS NULL", (time.time(), uid, oid))
    db.transact(activate); return TTL
def send_notice(email, name, ip):
    """For a registration with an address that already has a verified account: tell the owner, change nothing. Never raises (the response must look the same)."""
    try:
        service._rate_check("otp_send_email", email, SEND_PER_HOUR_EMAIL, 3600, "limit"); service._rate_check("otp_send_ip", ip, SEND_PER_HOUR_IP, 3600, "limit")
        service._rate_hit("otp_send_email", email); service._rate_hit("otp_send_ip", ip); _send(email, *_notice_mail(name))
    except Exception as e: log.info("account-exists notice not sent (%s)", type(e).__name__)

# ---------- verifying ----------
def status(uid):
    """What the verification page shows: seconds until the live code expires, seconds until a new one may be requested, attempts left."""
    now = time.time(); a = db.rows("SELECT expires_at, attempts FROM email_otps WHERE user_id=? AND sent_at IS NOT NULL AND used_at IS NULL AND invalidated_at IS NULL ORDER BY id DESC LIMIT 1", (uid,))
    last = db.val("SELECT MAX(created_at) FROM email_otps WHERE user_id=?", (uid,))
    return dict(expires_in=max(0, int(a[0]["expires_at"] - now)) if a else 0, attempts_left=(MAX_ATTEMPTS - a[0]["attempts"]) if a else 0, cooldown=max(0, int(COOLDOWN - (now - last)) + 1) if last and now - last < COOLDOWN else 0)

def verify(uid, code, bind, ip):
    """Check a code. Returns True on success (the account is then verified). Raises OtpInvalid / OtpExpired / OtpLocked / RateLimited."""
    service._rate_check("otp_verify_ip", ip, VERIFY_PER_15MIN_IP, 900, "Too many attempts. Try again in a few minutes.")
    code = re.sub(r"\s", "", code or "") if isinstance(code, str) else ""
    if not re.fullmatch(r"[0-9]{6}", code): raise OtpInvalid("Enter the 6-digit code from your email.")     # ASCII digits only: \d would also accept e.g. full-width digits
    service._rate_hit("otp_verify_ip", ip); now, bh = time.time(), _bind_hash(bind or "")
    def tx(c):                                                           # BEGIN IMMEDIATE: one verifier at a time, so counters and replay checks are exact
        r = c.execute("SELECT * FROM email_otps WHERE user_id=? AND sent_at IS NOT NULL AND used_at IS NULL AND invalidated_at IS NULL ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
        if r is None: return "none", 0
        if r["expires_at"] <= now: c.execute("UPDATE email_otps SET invalidated_at=? WHERE id=?", (now, r["id"])); return "expired", 0
        if r["attempts"] >= MAX_ATTEMPTS: c.execute("UPDATE email_otps SET invalidated_at=? WHERE id=?", (now, r["id"])); return "locked", 0
        salt = r["otp_hash"].split("$", 1)[0]
        good = hmac.compare_digest(_hash(salt, uid, code), r["otp_hash"]) & hmac.compare_digest(bh, r["binding_hash"])      # both always evaluated (no early exit)
        if not good:
            n = r["attempts"] + 1; c.execute("UPDATE email_otps SET attempts=?, invalidated_at=CASE WHEN ?>=? THEN ? ELSE NULL END WHERE id=?", (n, n, MAX_ATTEMPTS, now, r["id"]))
            return ("locked", 0) if n >= MAX_ATTEMPTS else ("wrong", MAX_ATTEMPTS - n)
        if c.execute("UPDATE email_otps SET used_at=? WHERE id=? AND used_at IS NULL AND invalidated_at IS NULL", (now, r["id"])).rowcount != 1: return "none", 0     # lost a race: replay refused
        c.execute("UPDATE users SET email_verified=1, email_verified_at=? WHERE id=?", (now, uid))
        c.execute("UPDATE email_otps SET invalidated_at=? WHERE user_id=? AND used_at IS NULL AND invalidated_at IS NULL", (now, uid))
        return "ok", 0
    result, left = db.transact(tx)                                        # committed BEFORE any exception below, so failed guesses are really counted
    if result == "ok": return True
    if result == "wrong": raise OtpInvalid(f"That code is not correct. {left} attempt{'s' if left != 1 else ''} left.", left)
    if result == "expired": raise OtpExpired("That code has expired. Request a new one.")
    if result == "locked": raise OtpLocked("Too many incorrect attempts. Request a new code.")
    raise OtpInvalid("That code is no longer valid. Request a new one.")
