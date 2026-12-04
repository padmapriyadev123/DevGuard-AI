"""Alert delivery: email (SMTP), Slack, Microsoft Teams and a generic webhook. Every channel is configured ONLY through environment
variables (see .env.example) and is silently inactive when not configured. Each delivery is retried with backoff, logged in
`notifications_log`, and an identical alert for the same incident is suppressed for a configurable time."""
import json, os, smtplib, socket, ssl, time
from email.message import EmailMessage
import requests
import settings_store
from database import db
from incidents import retry

def _env(n): return (os.environ.get(n) or "").strip()
def public_url(): return _env("DEVGUARD_PUBLIC_URL").rstrip("/")
def configured():
    return dict(email=bool(_env("DEVGUARD_SMTP_HOST") and _env("DEVGUARD_SMTP_TO") and _env("DEVGUARD_SMTP_FROM")),
                slack=bool(_env("DEVGUARD_SLACK_WEBHOOK_URL")), teams=bool(_env("DEVGUARD_TEAMS_WEBHOOK_URL")), webhook=bool(_env("DEVGUARD_WEBHOOK_URL")))
COLORS = {"critical": "attention", "high": "warning", "medium": "accent", "low": "good"}      # Adaptive Card colour names

# transient = worth retrying. NOT OSError: requests.HTTPError is one, and a 4xx (bad URL, revoked webhook) is permanent.
TRANSIENT = (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError, socket.gaierror, smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError)
def _post(url, payload):
    r = requests.post(url, json=payload, timeout=8)
    if r.status_code >= 500 or r.status_code == 429: raise requests.ConnectionError(f"endpoint busy (HTTP {r.status_code})")
    r.raise_for_status()          # other 4xx (bad URL, revoked webhook) are permanent: not retried

def _clean(s): return " ".join(str(s).split())          # no CR/LF in headers
class MailConfigError(Exception):
    """Email cannot be sent because it is not configured (or configured unsafely). The message never contains credentials."""
def _is_loopback(host): return host in ("localhost", "127.0.0.1", "::1")
def smtp_settings():
    """SMTP settings from the environment. Google shows App Passwords in groups of four with spaces; Gmail ignores them, so they are removed."""
    host = _env("DEVGUARD_SMTP_HOST"); pw = os.environ.get("DEVGUARD_SMTP_PASSWORD", "")
    if host.lower().endswith("gmail.com"): pw = pw.replace(" ", "")
    try: port = int(_env("DEVGUARD_SMTP_PORT") or 587)
    except ValueError: raise MailConfigError("DEVGUARD_SMTP_PORT must be a number")
    return dict(host=host, port=port, mode=(_env("DEVGUARD_SMTP_TLS") or "starttls").lower(), user=_env("DEVGUARD_SMTP_USER"), password=pw, sender=_clean(_env("DEVGUARD_SMTP_FROM")))
def _smtp_deliver(msg, strict=False):
    """The one place that talks SMTP (shared by incident alerts and OTP mail). strict=True (used for OTP mail, which carries a secret) refuses
    an unknown TLS mode and refuses unencrypted SMTP to a remote host in production, instead of silently sending in clear text."""
    c = smtp_settings(); host, port, mode = c["host"], c["port"], c["mode"]
    if strict:
        if mode not in ("starttls", "ssl", "none"): raise MailConfigError("DEVGUARD_SMTP_TLS must be starttls, ssl or none")
        import config
        if mode == "none" and config.is_production() and not _is_loopback(host): raise MailConfigError("unencrypted SMTP to a remote host is refused in production; use starttls or ssl")
    cls = smtplib.SMTP_SSL if mode == "ssl" else smtplib.SMTP
    kw = {"context": ssl.create_default_context()} if mode == "ssl" else {}
    with cls(host, port, timeout=10, **kw) as s:
        if mode == "starttls": s.starttls(context=ssl.create_default_context())
        # Credentials are only for a real, authenticating relay (Gmail etc.). They are never offered to the unauthenticated local dev mail
        # catcher (loopback + TLS "none"): it has no AUTH, and sending a password to it would be both useless and a needless exposure.
        if c["user"] and not (mode == "none" and _is_loopback(host)): s.login(c["user"], c["password"])
        s.send_message(msg)
def send_email(m):
    """Incident alert: goes to the configured alert recipients (DEVGUARD_SMTP_TO)."""
    msg = EmailMessage(); msg["Subject"] = _clean(f"[DevGuard] {m['title']}")[:200]; msg["From"] = _clean(_env("DEVGUARD_SMTP_FROM"))
    msg["To"] = ", ".join(_clean(a) for a in _env("DEVGUARD_SMTP_TO").split(",") if a.strip())
    msg.set_content(m["text"] + (f"\n\nOpen: {m['link']}" if m.get("link") else ""))
    _smtp_deliver(msg)

_ADDR = __import__("re").compile(r"^[^@\s,;<>\"]{1,64}@[^@\s,;<>\"]+\.[^@\s,;<>\"]{2,}$")
def direct_email_configured():
    """True when mail can be sent to an arbitrary recipient (needs only a host and a From address; no alert recipient)."""
    return bool(_env("DEVGUARD_SMTP_HOST") and _env("DEVGUARD_SMTP_FROM"))
def send_direct_email(to_addr, subject, text, html=None):
    """Send ONE message to ONE recipient chosen by the caller (used for OTP mail: the recipient is the person registering, not the alert
    list). Raises MailConfigError if not configured, ValueError for an unusable address; SMTP errors propagate for the caller to handle."""
    if not direct_email_configured(): raise MailConfigError("SMTP is not configured")
    to = str(to_addr or "").strip()
    if len(to) > 254 or not _ADDR.match(to): raise ValueError("invalid recipient address")
    msg = EmailMessage(); msg["Subject"] = _clean(subject)[:200]; msg["From"] = smtp_settings()["sender"]; msg["To"] = to
    msg.set_content(text)
    if html: msg.add_alternative(html, subtype="html")
    _smtp_deliver(msg, strict=True)
def send_slack(m):
    facts = "\n".join(f"*{k}:* {v}" for k, v in m["fields"].items())
    blocks = [{"type": "header", "text": {"type": "plain_text", "text": m["title"][:150]}}, {"type": "section", "text": {"type": "mrkdwn", "text": facts[:2900]}}]
    if m.get("link"): blocks.append({"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": "Open in DevGuard"}, "url": m["link"]}]})
    _post(_env("DEVGUARD_SLACK_WEBHOOK_URL"), {"text": m["text"], "blocks": blocks})
def send_teams(m):
    body = [{"type": "TextBlock", "size": "Medium", "weight": "Bolder", "text": m["title"], "wrap": True, "color": COLORS.get(m["severity"], "default").capitalize()},
            {"type": "FactSet", "facts": [{"title": k, "value": str(v)} for k, v in m["fields"].items()]}]
    card = {"type": "AdaptiveCard", "version": "1.4", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "body": body}
    if m.get("link"): card["actions"] = [{"type": "Action.OpenUrl", "title": "Open in DevGuard", "url": m["link"]}]
    _post(_env("DEVGUARD_TEAMS_WEBHOOK_URL"), {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}]})
def send_webhook(m): _post(_env("DEVGUARD_WEBHOOK_URL"), {"content": m["text"], "text": m["text"]})     # Discord / Slack-compatible
SENDERS = {"email": send_email, "slack": send_slack, "teams": send_teams, "webhook": send_webhook}

def build(kind, iid, severity, title, fields, owner=None):
    link = f"{public_url()}/#incidents/{iid}" if public_url() and iid else None
    text = f"{owner + ' ' if owner else ''}[{severity.upper()}] {title}" + "".join(f"\n{k}: {v}" for k, v in fields.items())
    return dict(kind=kind, incident_id=iid, severity=severity, title=title, fields=fields, text=text, link=link, owner=owner)

def _recent_success(key, minutes):
    if minutes <= 0 or not key: return False
    return bool(db.val("SELECT COUNT(*) FROM notifications_log WHERE dedupe_key=? AND status='sent' AND ts>=?", (key, time.time() - minutes * 60)))
def safe_detail(e):
    """A short failure reason that can never contain a URL, webhook token, host name or SMTP password."""
    if isinstance(e, requests.HTTPError) and getattr(e, "response", None) is not None: return f"HTTP {e.response.status_code} from the endpoint"
    if isinstance(e, requests.ConnectionError) and "busy (HTTP" in str(e): return str(e)[:60]
    if isinstance(e, smtplib.SMTPAuthenticationError): return "SMTP login refused"
    if isinstance(e, (requests.Timeout, TimeoutError)): return "timed out"
    if isinstance(e, (requests.ConnectionError, ConnectionError, OSError, smtplib.SMTPException)): return f"could not reach the server ({type(e).__name__})"
    return type(e).__name__
def _deliver(channel, m):
    """Try to send with retries. Returns (status, attempts, detail)."""
    n = [0]
    def once(): n[0] += 1; SENDERS[channel](m)
    transient = TRANSIENT
    try: retry.call(once, attempts=3, base=1, transient=transient); return "sent", n[0], ""
    except retry.RetryExhausted as e: return "failed", n[0], safe_detail(e.last)
    except Exception as e: return "failed", n[0], safe_detail(e)     # permanent error (bad URL, auth refused)
def _log(m, channel, status, attempts, detail, key):
    payload = json.dumps({k: m[k] for k in ("kind", "incident_id", "severity", "title", "fields", "text", "link", "owner")}) if status == "failed" else None
    return db.run("INSERT INTO notifications_log(ts,incident_id,kind,channel,status,attempts,dedupe_key,detail,payload) VALUES(?,?,?,?,?,?,?,?,?)",
                  (time.time(), m.get("incident_id"), m["kind"], channel, status, attempts, key, detail[:300], payload))

def dispatch(m, only=None, force=False):
    """Send message m to every configured channel. Returns a list of {channel,status,attempts,detail}."""
    out, minutes = [], settings_store.get("alert_dedupe_minutes")
    for ch, on in configured().items():
        if not on or (only and ch != only): continue
        key = f"{m['kind']}:{m.get('incident_id') or '-'}:{ch}"
        if not force and _recent_success(key, minutes): _log(m, ch, "suppressed", 0, f"identical alert sent within {minutes} min", key); out.append(dict(channel=ch, status="suppressed", attempts=0, detail="duplicate")); continue
        st, att, det = _deliver(ch, m); _log(m, ch, st, att, det, key); out.append(dict(channel=ch, status=st, attempts=att, detail=det))
    return out
def summarize(results):
    if not results: return "ALERT_SKIPPED: no notification channel configured"
    sent = [r["channel"] for r in results if r["status"] == "sent"]; bad = [f"{r['channel']}: {r['detail']}" for r in results if r["status"] == "failed"]
    if not sent and not bad: return "ALERT_SUPPRESSED: identical alert already sent recently"
    return ("ALERT_SENT via " + ", ".join(sent) if sent else "ALERT_FAILED") + (("; failed: " + "; ".join(bad)) if bad and sent else (": " + "; ".join(bad) if bad else ""))

def retry_failed(limit=10, max_age_s=3600, max_attempts=6):
    """Called from the monitor loop: re-send failed notifications later (exponential wait between rounds). Returns how many were retried."""
    now, n = time.time(), 0
    for r in db.rows("SELECT * FROM notifications_log WHERE status='failed' AND payload IS NOT NULL AND ts>=? AND attempts<? ORDER BY id LIMIT ?", (now - max_age_s, max_attempts, limit)):
        wait = 60 * 2 ** max(0, r["attempts"] // 3 - 1)
        if now - r["ts"] < wait or not configured().get(r["channel"]): continue
        if _recent_success(r["dedupe_key"], max(1, settings_store.get("alert_dedupe_minutes"))): db.run("UPDATE notifications_log SET status='suppressed', detail='delivered by a later attempt' WHERE id=?", (r["id"],)); continue
        m = json.loads(r["payload"]); st, att, det = _deliver(r["channel"], m); n += 1
        db.run("UPDATE notifications_log SET status=?, attempts=attempts+?, detail=?, ts=?, payload=? WHERE id=?", (st, att, det[:300], time.time(), None if st == "sent" else r["payload"], r["id"]))
    return n
def history(limit=100): return db.rows("SELECT id,ts,incident_id,kind,channel,status,attempts,detail FROM notifications_log ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 500)),))
