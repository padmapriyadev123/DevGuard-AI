"""Login, registration, logout, sessions, CSRF, rate limiting."""
import time, re
import pytest
from helpers import PASSWORD, flask_app, make_user, login, csrf_from, client_for

def anon(): return flask_app().test_client()
@pytest.fixture(autouse=True)
def _smtp(mailbox):
    """Registration needs working email (it mails a verification code), so every test in this file runs with SMTP configured and captured."""
    return mailbox
def reg(c, **kw):
    d = dict(full_name="New Person", email="new@example.com", password="Secret123", confirm_password="Secret123"); d.update(kw)
    return c.post("/register", data={**d, "csrf_token": csrf_from(c)}, no_csrf=True)

# ---- unauthenticated access ----
def test_dashboard_redirects_to_login_and_shows_nothing_protected():
    r = anon().get("/"); assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert b"Live Monitoring" not in r.data
def test_api_returns_401_json_when_not_signed_in():
    c = anon()
    for m, u in (("get", "/api/metrics"), ("get", "/api/incidents"), ("get", "/api/settings"), ("get", "/api/users"), ("get", "/api/me"), ("post", "/api/monitor/start"), ("post", "/api/incidents/INC-AAAAAAAA/approve")):
        r = getattr(c, m)(u); assert r.status_code == 401 and r.is_json, (u, r.status_code)
def test_public_health_endpoint_leaks_nothing_sensitive():
    r = anon().get("/api/health"); assert r.status_code == 200 and set(r.json) == {"status", "monitoring"}
def test_login_and_register_pages_render_required_fields():
    c = anon(); t = c.get("/login").get_data(as_text=True)
    for w in ('name="email"', 'name="password"', 'name="remember"', "data-toggle-pw", 'href="/register"', 'name="csrf_token"'): assert w in t
    t = c.get("/register").get_data(as_text=True)
    for w in ('name="full_name"', 'name="email"', 'name="password"', 'name="confirm_password"', 'href="/login"'): assert w in t

# ---- login ----
def test_valid_login_redirects_and_opens_dashboard_with_user_details():
    make_user("engineer", name="Erin Engineer"); c = anon(); r = login(c, "engineer@example.com"); assert r.status_code == 303 and r.headers["Location"] == "/"
    page = c.get("/").get_data(as_text=True); assert "Erin Engineer" in page and "Engineer" in page and 'href="/profile"' in page and 'action="/logout"' in page
    assert c.get("/api/me").json["user"]["role"] == "engineer"
def test_invalid_login_gives_the_same_generic_message_for_wrong_password_and_unknown_email():
    make_user("viewer"); c = anon()
    a = login(c, "viewer@example.com", "wrong-Pass1"); b = login(c, "nobody@example.com", "wrong-Pass1")
    assert a.status_code == b.status_code == 401
    for r in (a, b): assert "Invalid email or password." in r.get_data(as_text=True)
    assert c.get("/api/me").status_code == 401
def test_empty_login_fields_are_rejected_400():
    c = anon(); r = c.post("/login", data={"email": "", "password": "", "csrf_token": csrf_from(c)}, no_csrf=True); assert r.status_code == 400 and "Enter your email" in r.get_data(as_text=True)
def test_email_is_case_insensitive_at_login():
    make_user("viewer"); assert login(anon(), "VIEWER@Example.COM").status_code == 303
def test_inactive_user_cannot_log_in():
    make_user("viewer", active=False); r = login(anon(), "viewer@example.com"); assert r.status_code == 403 and "deactivated" in r.get_data(as_text=True)
def test_deactivating_a_user_ends_their_existing_session_immediately():
    make_user("viewer"); admin = client_for("admin"); v = anon(); login(v, "viewer@example.com"); assert v.get("/api/metrics").status_code == 200
    uid = v.get("/api/me").json["user"]["id"]; assert admin.patch(f"/api/users/{uid}", json={"is_active": False}).status_code == 200
    assert v.get("/api/metrics").status_code == 401
def test_session_cookie_flags_and_remember_me():
    make_user("viewer"); c = anon(); r = login(c, "viewer@example.com"); ck = [h for h in r.headers.getlist("Set-Cookie") if h.startswith("devguard_session=")][0]
    assert "HttpOnly" in ck and "SameSite=Lax" in ck and "Expires" not in ck             # normal login = browser-session cookie
    c2 = anon(); r = login(c2, "viewer@example.com", remember=True); ck = [h for h in r.headers.getlist("Set-Cookie") if h.startswith("devguard_session=")][0]
    assert "Expires" in ck                                                              # remember me = persistent cookie
def test_secure_cookie_flag_in_production(monkeypatch):
    monkeypatch.setenv("DEVGUARD_COOKIE_SECURE", "1"); from auth import service
    app = flask_app(); app.config["SESSION_COOKIE_SECURE"] = True
    try:
        make_user("viewer"); r = login(app.test_client(), "viewer@example.com", follow=False)
        assert "Secure" in r.headers.getlist("Set-Cookie")[0] or any("Secure" in h for h in r.headers.getlist("Set-Cookie"))
    finally: app.config["SESSION_COOKIE_SECURE"] = False
def test_open_redirect_is_blocked():
    make_user("viewer")
    for evil in ("https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)"):
        c = anon(); tok = csrf_from(c)
        r = c.post("/login", data={"email": "viewer@example.com", "password": PASSWORD, "csrf_token": tok, "next": evil}, no_csrf=True); assert r.headers["Location"] == "/", evil
    c = anon(); tok = csrf_from(c); r = c.post("/login", data={"email": "viewer@example.com", "password": PASSWORD, "csrf_token": tok, "next": "/profile"}, no_csrf=True); assert r.headers["Location"] == "/profile"

# ---- passwords ----
def test_passwords_are_hashed_never_stored_in_plain_text():
    from database import db; make_user("viewer"); h = db.val("SELECT password_hash FROM users")
    assert h.startswith("pbkdf2:sha256:") and PASSWORD not in h and PASSWORD not in str(db.rows("SELECT * FROM users"))
def test_same_password_gets_different_hashes_salted():
    from database import db; make_user("viewer"); make_user("engineer"); a, b = [r["password_hash"] for r in db.rows("SELECT password_hash FROM users")]; assert a != b

# ---- registration ----
def test_registration_creates_a_viewer_and_login_works(mailbox):
    from database import db; c = anon(); r = reg(c); assert r.status_code == 303 and r.headers["Location"].endswith("/verify-email")
    u = db.rows("SELECT * FROM users")[0]; assert u["role"] == "viewer" and u["is_active"] == 1 and u["email"] == "new@example.com" and u["created_at"] and u["email_verified"] == 0   # created, but NOT yet usable
    other = anon(); lr = login(other, "new@example.com", "Secret123"); assert lr.status_code == 303 and lr.headers["Location"].endswith("/verify-email") and other.get("/api/metrics").status_code == 401   # right password, unverified: sent to verification, NOT signed in
    assert c.get("/api/metrics").status_code == 401                                                                       # registering does not sign anyone in
    v = c.post("/verify-email", data={"code": mailbox.code(), "csrf_token": csrf_from(c)}, no_csrf=True); assert v.status_code == 303 and "verified=1" in v.headers["Location"]
    assert "Email verified" in c.get(v.headers["Location"]).get_data(as_text=True); assert login(anon(), "new@example.com", "Secret123").status_code == 303        # and now sign-in works
def test_registration_can_never_create_an_admin_even_if_the_role_is_forged():
    from database import db; c = anon(); r = reg(c, role="admin", is_active="1"); assert r.status_code == 303
    assert db.val("SELECT role FROM users") == "viewer" and db.val("SELECT email_verified FROM users") == 0
def test_duplicate_email_is_case_insensitive_and_the_response_does_not_reveal_it():
    """CHANGED BEHAVIOUR (was: 409 'already registered'): answering that way tells a stranger which addresses have accounts. A duplicate now gets the
    same response as a new registration, no second account is created, and the owner is told by email. Details: tests/test_email_otp.py."""
    from database import db; make_user("viewer"); r = reg(anon(), email="VIEWER@example.com")
    assert r.status_code == 303 and r.headers["Location"].endswith("/verify-email") and db.val("SELECT COUNT(*) FROM users") == 1
def test_registration_validation_reports_each_problem():
    c = anon()
    for kw, msg in ((dict(full_name=""), "Full name"), (dict(email="not-an-email"), "valid email"), (dict(password="short1", confirm_password="short1"), "at least 8"),
                    (dict(password="onlyletters", confirm_password="onlyletters"), "letter and one number"), (dict(confirm_password="Different123"), "do not match")):
        r = reg(c, **kw); assert r.status_code == 400 and msg in r.get_data(as_text=True), kw
    from database import db; assert db.val("SELECT COUNT(*) FROM users") == 0
def test_registration_is_rate_limited_per_address():
    c = anon(); codes = [reg(c, email=f"u{i}@example.com").status_code for i in range(12)]; assert codes[:10] == [303] * 10 and codes[10] == 429

# ---- logout ----
def test_logout_invalidates_the_server_session_even_for_a_copied_cookie():
    from database import db; make_user("viewer"); c = anon(); login(c, "viewer@example.com")
    cookie = c.get_cookie("devguard_session").value; assert db.val("SELECT COUNT(*) FROM sessions") == 1
    r = c.post("/logout"); assert r.status_code == 303 and "/login" in r.headers["Location"] and db.val("SELECT COUNT(*) FROM sessions") == 0
    assert c.get("/api/metrics").status_code == 401 and c.get("/").status_code == 302
    replay = anon(); replay.set_cookie("devguard_session", cookie); assert replay.get("/api/metrics").status_code == 401      # stolen/copied cookie is dead
def test_logout_requires_csrf_and_get_does_not_log_out():
    make_user("viewer"); c = anon(); login(c, "viewer@example.com")
    assert c.post("/logout", no_csrf=True).status_code == 400 and c.get("/api/me").status_code == 200
    assert c.get("/logout").status_code == 302 and c.get("/api/me").status_code == 200
def test_protected_pages_are_never_cacheable():
    make_user("viewer"); c = anon(); login(c, "viewer@example.com")
    for u in ("/", "/api/metrics", "/profile", "/login"): assert "no-store" in c.get(u).headers["Cache-Control"], u

# ---- session expiry ----
def test_expired_session_is_rejected_and_removed():
    from database import db; make_user("viewer"); c = anon(); login(c, "viewer@example.com"); assert c.get("/api/me").status_code == 200
    db.run("UPDATE sessions SET expires_at=?", (time.time() - 1,)); assert c.get("/api/me").status_code == 401 and db.val("SELECT COUNT(*) FROM sessions") == 0
    assert c.get("/").status_code == 302
def test_session_lifetime_follows_configuration(monkeypatch):
    from database import db; make_user("viewer"); monkeypatch.setenv("DEVGUARD_SESSION_HOURS", "1"); c = anon(); login(c, "viewer@example.com")
    assert 3500 < db.val("SELECT expires_at-created_at FROM sessions") < 3700
    monkeypatch.setenv("DEVGUARD_REMEMBER_DAYS", "2"); c = anon(); login(c, "viewer@example.com", remember=True); assert abs(db.val("SELECT MAX(expires_at-created_at) FROM sessions") - 2 * 86400) < 5
def test_login_rotates_the_session_token_no_fixation():
    make_user("viewer"); c = anon(); c.get("/login"); before = c.get_cookie("devguard_session").value; login(c, "viewer@example.com"); assert c.get_cookie("devguard_session").value != before

# ---- CSRF ----
def test_login_form_without_csrf_token_is_rejected():
    make_user("viewer"); r = anon().post("/login", data={"email": "viewer@example.com", "password": PASSWORD}); assert r.status_code == 400
def test_state_changing_api_calls_need_the_csrf_header():
    c = client_for("admin")
    assert c.post("/api/monitor/stop", no_csrf=True).status_code == 400
    assert c.post("/api/monitor/stop", headers={"X-CSRF-Token": "forged"}, no_csrf=True).status_code == 400
    assert c.post("/api/monitor/stop").status_code == 200
    assert c.post("/api/users", json={"full_name": "X Y", "email": "x@y.zz", "password": "Abcdef12"}, no_csrf=True).status_code == 400
def test_a_csrf_token_from_another_session_does_not_work():
    a = client_for("admin"); b = anon(); tok_b = csrf_from(b)
    assert a.post("/api/monitor/stop", headers={"X-CSRF-Token": tok_b}, no_csrf=True).status_code == 400

# ---- brute-force protection ----
def test_repeated_failures_lock_out_even_the_correct_password(monkeypatch):
    make_user("viewer"); c = anon()
    codes = [login(c, "viewer@example.com", "wrong-Pass1").status_code for _ in range(5)]; assert codes == [401] * 5
    r = login(c, "viewer@example.com", PASSWORD); assert r.status_code == 429 and "Retry-After" in r.headers and "Too many" in r.get_data(as_text=True)
    other = anon(); assert login(other, "other@example.com", "x").status_code in (401, 429)
def test_successful_login_resets_the_failure_counter():
    make_user("viewer"); c = anon()
    for _ in range(4): login(c, "viewer@example.com", "wrong-Pass1")
    assert login(c, "viewer@example.com").status_code == 303; c2 = anon()
    for _ in range(4): assert login(c2, "viewer@example.com", "wrong-Pass1").status_code == 401

# ---- configuration safety ----
def test_production_refuses_to_start_without_a_secret_key(monkeypatch):
    import config; monkeypatch.setenv("DEVGUARD_ENV", "production"); monkeypatch.delenv("DEVGUARD_SECRET_KEY")
    with pytest.raises(RuntimeError): config.secret_key()
    monkeypatch.setenv("DEVGUARD_SECRET_KEY", "short");
    with pytest.raises(RuntimeError): config.secret_key()
    monkeypatch.setenv("DEVGUARD_SECRET_KEY", "x" * 40); assert config.secret_key() == "x" * 40 and config.cookie_secure() is True
def test_security_headers_present():
    h = anon().get("/login").headers
    assert h["X-Content-Type-Options"] == "nosniff" and h["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in h["Content-Security-Policy"] and "script-src 'self'" in h["Content-Security-Policy"]
def test_errors_do_not_leak_internals_on_auth_routes(monkeypatch):
    from database import db; c = anon(); monkeypatch.setattr(db, "rows", lambda *a, **k: (_ for _ in ()).throw(db.DBError("secret path C:\\x.db")))
    r = c.get("/api/me"); assert r.status_code in (401, 500) and "secret" not in r.get_data(as_text=True)

# ---- profile ----
def test_profile_page_and_password_change_ends_other_sessions():
    make_user("viewer"); a = anon(); b = anon(); login(a, "viewer@example.com"); login(b, "viewer@example.com")
    assert b"Viewer" in a.get("/profile").data
    r = a.post("/profile/password", data={"current_password": "bad", "new_password": "Brandnew123", "confirm_password": "Brandnew123", "csrf_token": csrf_from(a)}, no_csrf=True); assert r.status_code == 400
    with a.session_transaction() as s: tok = s["csrf"]
    r = a.post("/profile/password", data={"current_password": PASSWORD, "new_password": "Brandnew123", "confirm_password": "Brandnew123", "csrf_token": tok}, no_csrf=True); assert r.status_code == 303
    assert a.get("/api/me").status_code == 200 and b.get("/api/me").status_code == 401
    assert login(anon(), "viewer@example.com", PASSWORD).status_code == 401 and login(anon(), "viewer@example.com", "Brandnew123").status_code == 303
def test_profile_requires_login():
    assert anon().get("/profile").status_code == 302
