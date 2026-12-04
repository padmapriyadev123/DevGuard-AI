"""DevGuard AI authentication: server-side sessions, CSRF protection, role-based access control, security headers."""
import hmac, secrets
from datetime import timedelta
from flask import flash, g, jsonify, make_response, redirect, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix
import audit, config, ratelimit
from database import db
from auth import service
from auth.decorators import login_required, permission_required, role_required, wants_json   # re-exported for app.py
from auth.permissions import ROLE_LABELS, permissions_for

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"

CSRF_FORMS = ("auth.login", "auth.register", "auth.verify_submit", "auth.verify_resend")      # forms used before sign-in: CSRF applies even without a session user
def csrf_token():
    t = session.get("csrf")
    if not t: t = session["csrf"] = secrets.token_urlsafe(32)
    return t
def _csrf_ok():
    sent, want = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or "", session.get("csrf")
    return bool(want and sent and hmac.compare_digest(sent, want))
def boot_payload():
    u = g.user; return {"user": {"id": u["id"], "name": u["full_name"], "email": u["email"], "role": u["role"]}, "permissions": sorted(permissions_for(u["role"]))}
def admin_exists(): return bool(service.count_active_admins())

def init_app(app):
    app.secret_key = config.secret_key()
    app.config.update(SESSION_COOKIE_NAME="devguard_session", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=config.cookie_secure(), SESSION_REFRESH_EACH_REQUEST=False,
                      PERMANENT_SESSION_LIFETIME=timedelta(days=config.remember_days() + 1), MAX_CONTENT_LENGTH=64 * 1024)
    if config.trust_proxy(): app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    from auth.routes import bp
    app.register_blueprint(bp)

    @app.before_request
    def _gate():
        g.user = None
        if request.endpoint == "static": return None
        tok = session.get("sid")
        if isinstance(tok, str):
            g.user = service.session_user(tok)
            if not g.user: session.pop("sid", None)          # expired, logged out elsewhere, deactivated or deleted
        if config.force_https() and not request.is_secure and request.path != "/api/health":          # opt-in HTTP -> HTTPS redirect
            return make_response("", 301, {"Location": request.url.replace("http://", "https://", 1)})
        if request.path.startswith("/api/"):             # per-user (or per-address) API rate limit; login has its own persistent limit
            wait = ratelimit.check(f"u{g.user['id']}" if g.user else f"ip{request.remote_addr}", request.method in UNSAFE)
            if wait: return jsonify(error="Too many requests. Please slow down.", retry_after=wait), 429, {"Retry-After": str(wait)}
        # CSRF applies to every state-changing request from a signed-in user, and to the login / register forms.
        if request.method in UNSAFE and (g.user or request.endpoint in CSRF_FORMS) and not _csrf_ok():
            msg = "Security check failed (CSRF token missing or invalid). Reload the page and try again."
            if wants_json(): return jsonify(error=msg), 400
            if request.endpoint in ("auth.verify_submit", "auth.verify_resend"):      # the verification forms: go back to the page, which brings a fresh token
                flash(msg, "error"); session.pop("csrf", None); return redirect("/verify-email", 303)
            if request.endpoint in ("auth.login", "auth.register"):
                ctx = dict(error=msg, fields={}, notice=None, next="", email="", form={"full_name": "", "email": ""})
                session.pop("csrf", None); return render_template(request.endpoint.split(".")[1] + ".html", **ctx), 400
            return make_response("<h1>400</h1><p>" + msg + "</p>", 400)
        return None

    @app.after_request
    def _audit_writes(resp):
        """Every state-changing API call by a signed-in user (and every refusal) is recorded: who, what, when, outcome."""
        try:
            if request.method in UNSAFE and request.path.startswith("/api/") and g.get("user") and resp.status_code != 429:
                rule = request.url_rule.rule if request.url_rule else request.path
                audit.record(f"{request.method} {rule}", target=",".join(str(v) for v in (request.view_args or {}).values()) or None, detail=g.get("audit_detail"), status=resp.status_code)
        except Exception: pass
        return resp

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff"); resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin"); resp.headers.setdefault("Content-Security-Policy", CSP)
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.endpoint != "static": resp.headers.setdefault("Cache-Control", "no-store")   # protected pages are never cached: Back after logout shows nothing
        if config.is_production() and config.cookie_secure(): resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp

    @app.errorhandler(service.AuthError)
    def _auth_error(e):
        body = {"error": e.message}
        if e.fields: body["fields"] = e.fields
        r = jsonify(**body); r.status_code = e.status
        if isinstance(e, service.RateLimited): r.headers["Retry-After"] = str(e.retry_after)
        return r

    @app.context_processor
    def _ctx(): return dict(google_enabled=config.google_enabled(), csrf_token=csrf_token, current_user=g.get("user"), role_labels=ROLE_LABELS, can=lambda p: bool(g.get("user")) and p in permissions_for(g.user["role"]))
