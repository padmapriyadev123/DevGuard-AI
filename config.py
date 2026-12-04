import os
from dotenv import load_dotenv
load_dotenv()
BASE = os.path.dirname(os.path.abspath(__file__))
# Functions (not constants) so tests can change settings with environment variables.
def db_path(): return os.environ.get("DEVGUARD_DB", os.path.join(BASE, "devguard.db"))
def log_path(): return os.environ.get("DEVGUARD_LOG", os.path.join(BASE, "logs", "sample_app.log"))
def audit_log_path(): return os.environ.get("DEVGUARD_AUDIT_LOG", os.path.join(BASE, "logs", "devguard.log"))
def sample_url(): return os.environ.get("SAMPLE_APP_URL", "http://127.0.0.1:5001")
def interval():
    try:
        import settings_store        # an Admin may override the interval from the dashboard; otherwise the environment value is used
        return max(0.01, float(settings_store.get("monitor_interval_s")))
    except Exception: return 3.0   # bad value in .env (or a database problem) must not kill the monitor

# ---------- authentication / security settings (all read lazily so tests can change them) ----------
def _truthy(v): return str(v).strip().lower() in ("1", "true", "yes", "on")
def is_production(): return os.environ.get("DEVGUARD_ENV", "development").strip().lower() in ("production", "prod")
def secret_key():
    """Signing key for the session cookie. Production REQUIRES DEVGUARD_SECRET_KEY. In development a random key is
    created once and kept in .devguard_secret (git-ignored) so logins survive a restart."""
    k = os.environ.get("DEVGUARD_SECRET_KEY", "").strip()
    if k:
        if len(k) < 16: raise RuntimeError("DEVGUARD_SECRET_KEY is too short: use at least 16 random characters (32+ recommended).")
        return k
    if is_production(): raise RuntimeError("DEVGUARD_SECRET_KEY must be set when DEVGUARD_ENV=production. Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\"")
    path = os.path.join(BASE, ".devguard_secret")
    try:
        with open(path, encoding="utf-8") as f:
            k = f.read().strip()
        if len(k) >= 32: return k
    except OSError: pass
    import secrets
    k = secrets.token_hex(32)
    try:
        with open(path, "w", encoding="utf-8") as f: f.write(k)
        try: os.chmod(path, 0o600)
        except OSError: pass
    except OSError: pass          # read-only folder: fall back to a per-process key (sessions end on restart)
    return k
def _num(name, default, low, high):
    try: return min(high, max(low, float(os.environ.get(name, default))))
    except ValueError: return float(default)
def session_hours(): return _num("DEVGUARD_SESSION_HOURS", 8, 0.05, 72)          # normal login: session lifetime
def remember_days(): return _num("DEVGUARD_REMEMBER_DAYS", 14, 1, 90)            # "Remember me" lifetime
def cookie_secure(): return _truthy(os.environ["DEVGUARD_COOKIE_SECURE"]) if "DEVGUARD_COOKIE_SECURE" in os.environ else is_production()
def trust_proxy(): return _truthy(os.environ.get("DEVGUARD_TRUST_PROXY", "0"))   # only behind a reverse proxy you control
def login_max_attempts(): return int(_num("DEVGUARD_LOGIN_MAX_ATTEMPTS", 5, 1, 100))
def login_lockout_minutes(): return _num("DEVGUARD_LOGIN_LOCKOUT_MINUTES", 15, 1, 1440)
def force_https(): return _truthy(os.environ.get("DEVGUARD_FORCE_HTTPS", "0"))     # redirect http -> https (use behind a proxy that sets X-Forwarded-Proto)

# ---------- Google sign-in (OAuth 2.0 / OpenID Connect). Secrets come ONLY from the environment, never from code or the browser ----------
GOOGLE_METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"
def google_client_id(): return os.environ.get("GOOGLE_CLIENT_ID", "").strip()
def google_client_secret(): return os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
def google_redirect_uri(): return os.environ.get("GOOGLE_REDIRECT_URI", "").strip()      # empty: derived from the request (must still be registered in Google Cloud Console)
def google_enabled(): return bool(google_client_id() and google_client_secret())
def google_metadata_url():
    """Google's discovery document. DEVGUARD_GOOGLE_METADATA_URL exists only so the test-suite can point at a local OpenID provider; it is ignored in production."""
    o = os.environ.get("DEVGUARD_GOOGLE_METADATA_URL", "").strip()
    return o if o and not is_production() else GOOGLE_METADATA_URL
