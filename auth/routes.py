"""Login, registration, logout, profile and the admin user-management API."""
import secrets, time
from urllib.parse import urlparse
from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, session, url_for
import audit, config
from auth import google as google_auth, otp, service
from auth.decorators import login_required, permission_required
from auth.permissions import PERMISSION_TEXT, ROLE_LABELS, permissions_for

bp = Blueprint("auth", __name__)
NOTICES = {"registered": "Account created. You can sign in now.", "logged_out": "You have been signed out.",
           "expired": "Your session has ended. Please sign in again.", "verified": "Email verified. You can sign in now."}        # fixed texts only: nothing from the URL is ever echoed

GOOGLE_ERRORS = {"denied": "Google sign-in was cancelled. You can try again or sign in with your email and password.",
                 "failed": "Google sign-in could not be completed. Please try again.",
                 "unverified": "Google could not confirm that email address, so it cannot be used to sign in.",
                 "inactive": "This account has been deactivated. Contact an administrator.",
                 "unconfigured": "Google sign-in is not set up on this server. Use your email and password, or ask an administrator.",
                 "rate": "Too many sign-in attempts. Try again in a few minutes."}        # fixed texts only: nothing from Google or from the URL is ever echoed
def client_ip(): return request.remote_addr or "unknown"
def safe_next(n=None):
    n = request.values.get("next", "") if n is None else n
    p = urlparse(n)
    if n.startswith("/") and not n.startswith("//") and "\\" not in n and not p.scheme and not p.netloc and not n.startswith(("/login", "/register", "/logout", "/verify-email", "/auth/")): return n
    return url_for("index")
def start_session(user, remember):
    old = session.get("sid")
    if old: service.end_session(old)
    session.clear()                                           # new cookie contents on every login (prevents session fixation)
    session["sid"] = service.create_session(user["id"], remember, client_ip(), request.headers.get("User-Agent"))
    session["csrf"] = secrets.token_urlsafe(32); session.permanent = bool(remember)
def _page(tpl, status=200, **ctx):
    ctx.setdefault("google_enabled", config.google_enabled())
    return render_template(tpl, **ctx), status
def _json_body():
    d = request.get_json(silent=True)
    if not isinstance(d, dict): raise service.ValidationError("Request body must be a JSON object.")
    return d

# ---------- pages ----------
@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user and request.method == "GET": return redirect(safe_next())
    ctx = dict(notice=next((t for k, t in NOTICES.items() if request.args.get(k)), None), next=request.values.get("next", ""), google_enabled=config.google_enabled())
    if request.method == "GET" and request.args.get("gerr") in GOOGLE_ERRORS: return _page("login.html", error=GOOGLE_ERRORS[request.args["gerr"]], email="", fields={}, **ctx)
    if request.method == "POST":
        email, pw = request.form.get("email", ""), request.form.get("password", "")
        try: user = service.authenticate(email, pw, client_ip())
        except service.RateLimited as e:
            audit.record("auth.login_locked", target=email[:120], user={"actor": email[:120]}); body, st = _page("login.html", 429, error=e.message, email=email, fields={}, **ctx); return body, st, {"Retry-After": str(e.retry_after)}
        except service.EmailNotVerified as e:                       # the password was right but the address is unverified: NO session; continue to verification
            audit.record("auth.login_unverified", target=email[:120], user={"actor": email[:120]}, status=403); return _resume_verification(e.uid)
        except service.AuthError as e: audit.record("auth.login_failed", target=email[:120], user={"actor": email[:120]}, status=e.status); return _page("login.html", e.status, error=e.message, email=email, fields=e.fields, **ctx)
        audit.record("auth.login", target=user["email"], user=user)
        start_session(user, request.form.get("remember") == "on")
        return redirect(safe_next(), 303)
    return _page("login.html", error=None, email="", fields={}, **ctx)

@bp.after_request
def _no_store_for_verification(resp):
    if request.path.startswith("/verify-email"): resp.headers["Cache-Control"] = "no-store"        # a page about a one-time code is never cached (also covers its 3xx/4xx answers)
    return resp
PENDING = "ov"        # the browser's pending-verification state (signed session cookie): {u: user id or 0, b: binding token, m: masked email, t: started, n/c: only for u=0}
def _set_pending(uid, email, bind):
    session[PENDING] = {"u": uid, "b": bind, "m": otp.mask_email(email), "t": time.time(), "n": 0, "c": 0}
def _verify_ctx():
    ov = session[PENDING]; now = time.time()
    if ov["u"]: st = otp.status(ov["u"])
    else: st = dict(expires_in=max(0, int(ov["t"] + otp.TTL - now)), attempts_left=otp.MAX_ATTEMPTS - ov.get("n", 0), cooldown=max(0, int(ov.get("c", 0) - now)))     # 'exists' case: same page, nothing real behind it
    return dict(masked=ov["m"], expires_in=st["expires_in"], cooldown=st["cooldown"], attempts_left=st["attempts_left"], ttl_minutes=otp.TTL // 60)
def _flash_err(e): flash(e.message, "error")
def _resume_verification(uid):
    """Unverified account, right password (login) : start a verification for THIS browser and send a fresh code if the cooldown allows."""
    u = service.get_user(uid); bind = otp.new_binding(); _set_pending(uid, u["email"], bind)
    if not otp.available(): flash("Email verification is not available right now. Please contact an administrator.", "error")
    else:
        try: otp.issue(uid, u["email"], u["full_name"], bind, client_ip()); audit.record("auth.otp_sent", target=u["email"], user={"actor": u["email"]})
        except (otp.OtpCooldown, service.RateLimited, otp.MailUnavailable) as e: _flash_err(e)
    return redirect(url_for("auth.verify_page"), 303)

@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user and request.method == "GET": return redirect(url_for("index"))
    form = {"full_name": "", "email": ""}
    if request.method == "POST":
        form = {"full_name": request.form.get("full_name", ""), "email": request.form.get("email", "")}
        if not otp.available():           # without SMTP no code can be delivered, so self-registration is closed (administrators can still create accounts)
            return _page("register.html", 503, error="Self-registration is unavailable right now because email verification is not set up. Please ask an administrator to create your account.", form=form, fields={})
        try: r = service.register(form["full_name"], form["email"], request.form.get("password", ""), request.form.get("confirm_password", ""), client_ip())
        except service.RateLimited as e:
            body, st = _page("register.html", 429, error=e.message, form=form, fields={}); return body, st, {"Retry-After": str(e.retry_after)}
        except service.AuthError as e: return _page("register.html", e.status, error=e.message, form=form, fields=e.fields)
        bind = otp.new_binding(); audit.record("auth.register", target=r["email"], detail=r["mode"], user={"actor": r["email"]})
        if r["mode"] == "exists":         # IDENTICAL response to a new registration: nothing tells the visitor that the address is already taken
            otp.send_notice(r["email"], r["name"], client_ip()); _set_pending(0, r["email"], bind); session[PENDING]["c"] = time.time() + otp.COOLDOWN       # same 60 s resend countdown as a real code
        else:
            _set_pending(r["uid"], r["email"], bind)
            try: otp.issue(r["uid"], r["email"], r["name"], bind, client_ip()); audit.record("auth.otp_sent", target=r["email"], user={"actor": r["email"]})
            except (otp.OtpCooldown, service.RateLimited, otp.MailUnavailable) as e: _flash_err(e)      # the account is pending; the verify page offers Resend
        return redirect(url_for("auth.verify_page"), 303)
    return _page("register.html", error=None, form=form, fields={})

# ---------- Google sign-in ----------
def _google_fail(code, **audit_kw):
    audit.record("auth.google_failed", target=code, status=audit_kw.get("status", 403), user={"actor": "google"})
    return redirect(url_for("auth.login", gerr=code), 303)
def _clear_oauth_state():
    for k in [k for k in session if k.startswith("_state_google_")]: session.pop(k, None)
@bp.get("/auth/google/login")
def google_login():
    """Starts the flow: remember where to go afterwards, then send the browser to Google's own consent screen (Authlib adds state + nonce)."""
    if g.user: return redirect(url_for("index"))
    if not config.google_enabled(): return _google_fail("unconfigured")
    try: service._rate_check("google_start", client_ip(), 30, 900, "limit"); service._rate_hit("google_start", client_ip())
    except service.RateLimited: return _google_fail("rate", status=429)
    session["g_next"] = safe_next(); session["g_intent"] = "signup" if request.args.get("intent") == "signup" else "login"
    try: return google_auth.client().authorize_redirect(google_auth.redirect_uri() or url_for("auth.google_callback", _external=True), prompt="select_account")
    except Exception as e:                      # Google unreachable, bad configuration ...: a fixed message, details only in the server log (class name, never the secret)
        google_auth.log.error("Google authorization could not start (%s)", type(e).__name__); return _google_fail("failed", status=502)
@bp.get("/auth/google/callback")
def google_callback():
    if g.user: return redirect(url_for("index"))
    nxt, intent = safe_next(session.pop("g_next", "/")), session.pop("g_intent", "login")
    if not config.google_enabled(): _clear_oauth_state(); return _google_fail("unconfigured")
    if request.args.get("error"):               # the person pressed Cancel / denied access (or Google reported a problem): nothing is created
        _clear_oauth_state(); return _google_fail("denied" if request.args.get("error") == "access_denied" else "failed")
    try:
        token = google_auth.client().authorize_access_token()      # checks state + nonce, swaps the code on the server, verifies the ID token signature / issuer / audience / expiry
        info = token.get("userinfo") if isinstance(token, dict) else None
    except Exception as e:                      # mismatching / missing state (CSRF or expired), bad code, invalid token, network error
        _clear_oauth_state(); google_auth.log.warning("Google callback rejected (%s)", type(e).__name__); return _google_fail("failed", status=400)
    try: user, mode = service.google_sign_in(info, client_ip())
    except service.RateLimited: return _google_fail("rate", status=429)
    except service.GoogleRejected as e: return _google_fail(e.code)
    audit.record({"login": "auth.google_login", "linked": "auth.google_linked", "registered": "auth.google_registered"}[mode], target=user["email"], detail=f"{intent}; role={user['role']}", user=user)
    start_session(user, False)                  # fresh session + CSRF token (no session fixation); Google sign-in never uses "remember me"
    return redirect(nxt, 303)

# ---------- email verification ----------
def _pending_or_none():
    """The pending state for this browser, or None (also clears it if the account vanished or is already verified)."""
    ov = session.get(PENDING)
    if not ov: return None
    if ov["u"]:
        u = service.get_user(ov["u"])
        if not u or u["email_verified"]: session.pop(PENDING, None); return None
    return ov
@bp.get("/verify-email")
def verify_page():
    if g.user: return redirect(url_for("index"))
    if not _pending_or_none(): return redirect(url_for("auth.login"))
    return _page("verify_email.html", error=None, **_verify_ctx())
@bp.post("/verify-email")
def verify_submit():
    ov = _pending_or_none()
    if g.user or not ov: return redirect(url_for("auth.login"), 303)
    code, ip = request.form.get("code", ""), client_ip()
    try:
        if ov["u"]: otp.verify(ov["u"], code, ov["b"], ip)
        else:                             # no real code exists behind this page (see register): behave like a wrong guess, with the same counter and lock
            service._rate_check("otp_verify_ip", ip, otp.VERIFY_PER_15MIN_IP, 900, "Too many attempts. Try again in a few minutes."); service._rate_hit("otp_verify_ip", ip)
            ov["n"] = ov.get("n", 0) + 1; session[PENDING] = ov; session.modified = True
            if ov["n"] >= otp.MAX_ATTEMPTS: raise otp.OtpLocked("Too many incorrect attempts. Request a new code.")
            raise otp.OtpInvalid(f"That code is not correct. {otp.MAX_ATTEMPTS - ov['n']} attempt{'s' if otp.MAX_ATTEMPTS - ov['n'] != 1 else ''} left.")
    except service.RateLimited as e:
        body, st = _page("verify_email.html", 429, error=e.message, **_verify_ctx()); return body, st, {"Retry-After": str(e.retry_after)}
    except otp.OtpError as e:
        audit.record("auth.otp_failed", target=otp.mask_email(service.get_user(ov["u"])["email"]) if ov["u"] else ov["m"], user={"actor": ov["m"]}, status=e.status)
        return _page("verify_email.html", e.status, error=e.message, **_verify_ctx())
    u = service.get_user(ov["u"]); session.pop(PENDING, None); audit.record("auth.email_verified", target=u["email"], user=u)
    return redirect(url_for("auth.login", verified=1), 303)
@bp.post("/verify-email/resend")
def verify_resend():
    ov = _pending_or_none()
    if g.user or not ov: return redirect(url_for("auth.login"), 303)
    ip = client_ip()
    if not otp.available(): flash("Email verification is not available right now. Please contact an administrator.", "error")
    elif ov["u"]:
        u = service.get_user(ov["u"])
        try: otp.issue(ov["u"], u["email"], u["full_name"], ov["b"], ip); audit.record("auth.otp_sent", target=u["email"], user={"actor": u["email"]}); flash(f"A new code has been sent to {ov['m']}.", "ok")
        except (otp.OtpCooldown, service.RateLimited, otp.MailUnavailable) as e: _flash_err(e)
    else:                                 # 'exists' case: same cooldown and same message as the real thing
        now = time.time()
        if ov.get("c", 0) > now: flash(f"Please wait {int(ov['c'] - now) + 1} seconds before requesting another code.", "error")
        else: ov["c"] = now + otp.COOLDOWN; ov["t"] = now; ov["n"] = 0; session[PENDING] = ov; session.modified = True; flash(f"A new code has been sent to {ov['m']}.", "ok")
    return redirect(url_for("auth.verify_page"), 303)

@bp.post("/logout")
def logout():
    tok = session.get("sid")
    if g.get("user"): audit.record("auth.logout", target=g.user["email"])
    if tok: service.end_session(tok)                           # server-side invalidation: a copied cookie is useless afterwards
    session.clear()
    return redirect(url_for("auth.login", logged_out=1), 303)
@bp.get("/logout")
def logout_get(): return redirect(url_for("index"))            # logging out needs a POST with a CSRF token

@bp.get("/profile")
@login_required
def profile(): return _page("profile.html", fields={}, perms=[t for k, t in PERMISSION_TEXT.items() if k in permissions_for(g.user["role"])], role_label=ROLE_LABELS[g.user["role"]], form_name=g.user["full_name"])
@bp.post("/profile/name")
@login_required
def profile_name():
    try: service.update_own_name(g.user["id"], request.form.get("full_name", "")); flash("Your name was updated.", "ok")
    except service.AuthError as e: return _page("profile.html", e.status, fields={"full_name": e.message}, perms=[t for k, t in PERMISSION_TEXT.items() if k in permissions_for(g.user["role"])], role_label=ROLE_LABELS[g.user["role"]], form_name=request.form.get("full_name", ""))
    return redirect(url_for("auth.profile"), 303)
@bp.post("/profile/password")
@login_required
def profile_password():
    try: service.change_own_password(g.user["id"], request.form.get("current_password", ""), request.form.get("new_password", ""), request.form.get("confirm_password", ""), session.get("sid")); flash("Password changed. Your other sessions were signed out.", "ok")
    except service.AuthError as e: return _page("profile.html", e.status, fields=e.fields or {"current_password": e.message}, perms=[t for k, t in PERMISSION_TEXT.items() if k in permissions_for(g.user["role"])], role_label=ROLE_LABELS[g.user["role"]], form_name=g.user["full_name"])
    return redirect(url_for("auth.profile"), 303)

# ---------- API ----------
@bp.get("/api/me")
@login_required
def me(): return jsonify(user=g.user, permissions=sorted(permissions_for(g.user["role"])))

@bp.get("/api/users")
@permission_required("users.manage")
def users_list(): return jsonify(users=service.list_users(request.args.get("q", ""), request.args.get("role", ""), request.args.get("status", "")))
@bp.post("/api/users")
@permission_required("users.manage")
def users_create():
    d = _json_body(); u = service.create_user(d.get("full_name"), d.get("email"), d.get("password"), d.get("role", "viewer"), d.get("is_active", True))
    return jsonify(user=u), 201
@bp.get("/api/users/<int:uid>")
@permission_required("users.manage")
def users_get(uid):
    u = service.get_user(uid)
    if not u: raise service.NotFoundError("User not found.")
    return jsonify(user=u)
@bp.patch("/api/users/<int:uid>")
@permission_required("users.manage")
def users_update(uid): return jsonify(user=service.update_user(uid, g.user["id"], _json_body()))
@bp.delete("/api/users/<int:uid>")
@permission_required("users.manage")
def users_delete(uid): service.delete_user(uid, g.user["id"]); return jsonify(deleted=True)
