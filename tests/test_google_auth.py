"""Google sign-in: the real Authlib flow against a local OpenID provider (see fake_google.py), account linking, role safety, session safety."""
import re, time
from urllib.parse import parse_qs, urlparse
import pytest
from fake_google import CLIENT_ID, CLIENT_SECRET, FakeGoogle
from helpers import PASSWORD, flask_app, login, make_user
from auth import service
from database import db

@pytest.fixture(scope="module")
def provider():
    p = FakeGoogle(); yield p; p.stop()
@pytest.fixture(autouse=True)
def google_env(monkeypatch, provider):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID); monkeypatch.setenv("GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "http://127.0.0.1:8000/auth/google/callback"); monkeypatch.setenv("DEVGUARD_GOOGLE_METADATA_URL", provider.metadata_url)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1"); monkeypatch.setenv("no_proxy", "127.0.0.1")
    provider.token_requests.clear(); provider.fail_token = False
    from auth import google; google.reset_cache()

def start(client, path="/auth/google/login"):
    r = client.get(path); assert r.status_code == 302, r.status_code
    q = parse_qs(urlparse(r.headers["Location"]).query); return r, {k: v[0] for k, v in q.items()}
def google_login(provider, claims=None, client=None, sign_with=None, state=None, **over):
    """Runs the whole flow in a fresh browser (or `client`) and returns (client, callback response)."""
    c = client or flask_app().test_client(); _, q = start(c)
    code = provider.make_code(q["nonce"], claims, sign_with=sign_with, **over)
    return c, c.get("/auth/google/callback", query_string={"code": code, "state": state or q["state"]})
def signed_in(c): return c.get("/api/me").status_code == 200
def count_users(): return db.val("SELECT COUNT(*) FROM users")
def err(r): return parse_qs(urlparse(r.headers["Location"]).query).get("gerr", [None])[0]

# ---------------- the redirect to Google ----------------
def test_login_redirects_to_googles_consent_screen_with_state_nonce_and_no_secret(provider):
    r, q = start(flask_app().test_client()); u = urlparse(r.headers["Location"])
    assert u.netloc == urlparse(provider.base).netloc and u.path == "/authorize"
    assert q["client_id"] == CLIENT_ID and q["response_type"] == "code" and q["redirect_uri"] == "http://127.0.0.1:8000/auth/google/callback"
    assert set(q["scope"].split()) == {"openid", "email", "profile"} and len(q["state"]) >= 16 and len(q["nonce"]) >= 16 and q["prompt"] == "select_account"
    assert CLIENT_SECRET not in r.headers["Location"] and "client_secret" not in q
def test_the_client_secret_never_reaches_the_browser(provider):
    c = flask_app().test_client()
    for page in ("/login", "/register"):
        body = c.get(page).get_data(as_text=True); assert CLIENT_SECRET not in body and "client_secret" not in body.lower()
    import pathlib
    for f in list(pathlib.Path("static").rglob("*.js")) + list(pathlib.Path("templates").rglob("*.html")): assert CLIENT_SECRET not in f.read_text(encoding="utf-8")
def test_login_and_register_pages_offer_google():
    c = flask_app().test_client()
    assert "Continue with Google" in c.get("/login").get_data(as_text=True)
    assert "Sign up with Google" in c.get("/register").get_data(as_text=True)
def test_google_buttons_do_not_break_content_security_policy():
    r = flask_app().test_client().get("/login"); assert "<script>" not in r.get_data(as_text=True) and "onclick" not in r.get_data(as_text=True).lower()
def test_not_configured_is_reported_politely(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID"); monkeypatch.delenv("GOOGLE_CLIENT_SECRET"); c = flask_app().test_client()
    r = c.get("/auth/google/login"); assert r.status_code == 303 and err(r) == "unconfigured"
    assert "not set up" in c.get(r.headers["Location"]).get_data(as_text=True)
def test_an_unreachable_google_is_reported_politely(monkeypatch):
    monkeypatch.setenv("DEVGUARD_GOOGLE_METADATA_URL", "http://127.0.0.1:9/nothing"); from auth import google; google.reset_cache()
    r = flask_app().test_client().get("/auth/google/login"); assert r.status_code == 303 and err(r) == "failed"

# ---------------- successful sign-in / sign-up ----------------
def test_successful_google_login_creates_a_viewer_and_a_working_session(provider):
    c, r = google_login(provider, {"sub": "s-new", "email": "New.Person@Gmail.com", "name": "New Person"})
    assert r.status_code == 303 and r.headers["Location"] == "/"
    me = c.get("/api/me").json; assert me["user"]["role"] == "viewer" and me["user"]["email"] == "new.person@gmail.com" and me["user"]["email_verified"] is True and me["permissions"] == ["view"]
    assert c.get("/").status_code == 200
    assert db.val("SELECT COUNT(*) FROM user_identities WHERE subject='s-new' AND provider='google'") == 1
def test_the_server_exchanged_the_code_with_the_secret_and_the_right_client(provider):
    google_login(provider); t = provider.token_requests[-1]
    assert t["user"] == CLIENT_ID and t["secret"] == CLIENT_SECRET and t["form"]["grant_type"] == "authorization_code" and t["form"]["redirect_uri"] == "http://127.0.0.1:8000/auth/google/callback"
def test_second_google_login_signs_in_to_the_same_account_without_duplicates(provider):
    google_login(provider, {"sub": "s1", "email": "again@gmail.com"}); n = count_users(); c, r = google_login(provider, {"sub": "s1", "email": "again@gmail.com"})
    assert signed_in(c) and count_users() == n and db.val("SELECT COUNT(*) FROM user_identities") == 1
def test_signup_intent_works_the_same_and_still_means_viewer(provider):
    c = flask_app().test_client(); _, q = start(c, "/auth/google/login?intent=signup")
    r = c.get("/auth/google/callback", query_string={"code": provider.make_code(q["nonce"], {"sub": "su", "email": "su@gmail.com"}), "state": q["state"]})
    assert r.status_code == 303 and c.get("/api/me").json["user"]["role"] == "viewer"
def test_google_created_viewer_is_read_only_over_http(provider):
    c, _ = google_login(provider, {"sub": "ro", "email": "ro@gmail.com"})
    assert c.get("/api/incidents").status_code == 200
    for m, u in (("post", "/api/monitor/start"), ("post", "/api/monitor/stop"), ("get", "/api/users"), ("get", "/api/settings"), ("post", "/api/users")): assert getattr(c, m)(u, json={}).status_code == 403
def test_the_names_from_google_are_sanitised_and_have_a_fallback(provider):
    c, _ = google_login(provider, {"sub": "n1", "email": "weird@gmail.com", "name": "<script>alert(1)</script>"}); n = c.get("/api/me").json["user"]["full_name"]; assert "<" not in n and len(n) >= 2
    c, _ = google_login(provider, {"sub": "n2", "email": "noname@gmail.com", "name": None}); assert c.get("/api/me").json["user"]["full_name"] == "noname"
def test_a_google_account_has_no_usable_password(provider):
    google_login(provider, {"sub": "np", "email": "nopw@gmail.com"}); c = flask_app().test_client()
    for pw in ("", "password", "Passw0rd-test", "nopw@gmail.com"): assert login(c, "nopw@gmail.com", pw).status_code in (400, 401)
def test_google_login_records_audit_entries_without_tokens(provider):
    google_login(provider, {"sub": "au", "email": "audit@gmail.com"}); rows = db.rows("SELECT * FROM audit_log WHERE action LIKE 'auth.google%'")
    assert rows and rows[-1]["action"] == "auth.google_registered" and rows[-1]["actor"]
    dump = str(db.rows("SELECT * FROM audit_log"));  assert CLIENT_SECRET not in dump and "id_token" not in dump and "access_token" not in dump

# ---------------- cancelled / failed callbacks ----------------
def test_cancelled_authorization_returns_to_login_with_a_clear_message_and_creates_nothing(provider):
    c = flask_app().test_client(); _, q = start(c); n = count_users()
    r = c.get("/auth/google/callback", query_string={"error": "access_denied", "state": q["state"]})
    assert r.status_code == 303 and err(r) == "denied" and not signed_in(c) and count_users() == n
    page = c.get(r.headers["Location"]); assert "cancelled" in page.get_data(as_text=True) and page.status_code == 200
def test_other_google_errors_are_reported_without_echoing_them(provider):
    c = flask_app().test_client(); start(c); r = c.get("/auth/google/callback", query_string={"error": "<script>x</script>", "error_description": "evil"})
    assert err(r) == "failed"; body = c.get(r.headers["Location"]).get_data(as_text=True); assert "<script>x" not in body and "evil" not in body
def test_a_hand_crafted_gerr_value_is_not_echoed():
    body = flask_app().test_client().get("/login?gerr=<b>hacked</b>").get_data(as_text=True); assert "hacked" not in body
def test_callback_without_anything_fails_gracefully():
    r = flask_app().test_client().get("/auth/google/callback"); assert r.status_code == 303 and err(r) == "failed"
def test_token_endpoint_failure_fails_gracefully(provider):
    provider.fail_token = True; c, r = google_login(provider, {"sub": "tf", "email": "tf@gmail.com"}); assert err(r) == "failed" and not signed_in(c) and count_users() == 0
def test_a_user_that_is_already_signed_in_is_just_sent_to_the_dashboard(provider):
    c, _ = google_login(provider, {"sub": "x", "email": "x@gmail.com"}); assert c.get("/auth/google/login").headers["Location"] == "/"

# ---------------- state / token validation ----------------
def test_invalid_state_is_rejected_and_creates_nothing(provider):
    c, r = google_login(provider, {"sub": "bad", "email": "bad@gmail.com"}, state="forged-state-value"); assert err(r) == "failed" and not signed_in(c) and count_users() == 0
def test_missing_state_is_rejected(provider):
    c = flask_app().test_client(); _, q = start(c); r = c.get("/auth/google/callback", query_string={"code": provider.make_code(q["nonce"])}); assert err(r) == "failed" and not signed_in(c)
def test_a_state_from_another_browser_is_rejected(provider):
    """Login CSRF: an attacker's own authorization response must not sign a victim's browser in."""
    attacker = flask_app().test_client(); _, qa = start(attacker); code = provider.make_code(qa["nonce"], {"sub": "att", "email": "att@gmail.com"})
    victim = flask_app().test_client(); start(victim); r = victim.get("/auth/google/callback", query_string={"code": code, "state": qa["state"]})
    assert err(r) == "failed" and not signed_in(victim) and count_users() == 0
def test_a_callback_cannot_be_replayed(provider):
    c = flask_app().test_client(); _, q = start(c); code = provider.make_code(q["nonce"], {"sub": "rp", "email": "rp@gmail.com"})
    assert c.get("/auth/google/callback", query_string={"code": code, "state": q["state"]}).headers["Location"] == "/"
    c2 = flask_app().test_client(); r = c2.get("/auth/google/callback", query_string={"code": code, "state": q["state"]}); assert err(r) == "failed" and not signed_in(c2)
def test_wrong_nonce_is_rejected(provider):
    c, r = google_login(provider, {"sub": "nn", "email": "nn@gmail.com"}, nonce="not-the-nonce"); assert err(r) == "failed" and not signed_in(c) and count_users() == 0
def test_token_for_another_client_is_rejected(provider):
    c, r = google_login(provider, {"sub": "aud", "email": "aud@gmail.com"}, aud="someone-elses-client-id"); assert err(r) == "failed" and not signed_in(c) and count_users() == 0
def test_wrong_issuer_is_rejected(provider):
    c, r = google_login(provider, {"sub": "iss", "email": "iss@gmail.com"}, iss="https://evil.example.com"); assert err(r) == "failed" and not signed_in(c)
def test_expired_token_is_rejected(provider):
    c, r = google_login(provider, {"sub": "ex", "email": "ex@gmail.com"}, exp=int(time.time()) - 3600, iat=int(time.time()) - 7200); assert err(r) == "failed" and not signed_in(c) and count_users() == 0
def test_forged_signature_is_rejected(provider):
    c, r = google_login(provider, {"sub": "fg", "email": "fg@gmail.com"}, sign_with=provider.other_key); assert err(r) == "failed" and not signed_in(c) and count_users() == 0

# ---------------- email validation ----------------
@pytest.mark.parametrize("ev", [False, "false", "False", None, 0, "", "yes", 1])
def test_unverified_google_email_is_rejected(provider, ev):
    c, r = google_login(provider, {"sub": "uv", "email": "uv@gmail.com", "email_verified": ev}); assert err(r) == "unverified" and not signed_in(c) and count_users() == 0
def test_the_email_verified_claim_may_be_the_string_true(provider):
    c, r = google_login(provider, {"sub": "st", "email": "st@gmail.com", "email_verified": "true"}); assert signed_in(c)
@pytest.mark.parametrize("email", [None, "", "not-an-email", "a b@c.com", 12345, ["x@y.com"]])
def test_missing_or_invalid_google_email_is_rejected(provider, email):
    c, r = google_login(provider, {"sub": "iv", "email": email}); assert err(r) == "unverified" and not signed_in(c) and count_users() == 0
def test_missing_subject_is_rejected(provider):
    c, r = google_login(provider, {"email": "nosub@gmail.com"}, sub=None); assert not signed_in(c) and count_users() == 0

# ---------------- linking existing accounts, roles, duplicates ----------------
ACCOUNTS = {"admin": "padmapriyakv01@gmail.com", "engineer": "padmapriya1ga23is099@gmail.com", "viewer": "priyapriya97967@gmail.com"}
@pytest.fixture
def three():
    out = {}
    for role, email in ACCOUNTS.items(): out[role] = make_user(role, email=email, name=f"Padma {role}")
    return out
@pytest.mark.parametrize("role", ["admin", "engineer", "viewer"])
def test_existing_account_is_linked_and_keeps_its_role_name_and_password(provider, three, role):
    before, n = three[role], count_users()
    c, r = google_login(provider, {"sub": f"g-{role}", "email": ACCOUNTS[role], "name": "Totally Different Name"}); assert r.status_code == 303 and signed_in(c)
    me = c.get("/api/me").json["user"]; assert me["id"] == before["id"] and me["role"] == role and me["full_name"] == before["full_name"]
    assert count_users() == n and db.val("SELECT user_id FROM user_identities WHERE subject=?", (f"g-{role}",)) == before["id"]
    assert login(flask_app().test_client(), ACCOUNTS[role]).status_code == 303          # the password still works: nothing was reset
def test_all_three_roles_keep_exactly_their_permissions_after_google_login(provider, three):
    for role in ACCOUNTS:
        c, _ = google_login(provider, {"sub": f"p-{role}", "email": ACCOUNTS[role]}); perms = set(c.get("/api/me").json["permissions"])
        from auth.permissions import permissions_for; assert perms == set(permissions_for(role))
    admin, _ = google_login(provider, {"sub": "p-admin", "email": ACCOUNTS["admin"]}); eng, _ = google_login(provider, {"sub": "p-engineer", "email": ACCOUNTS["engineer"]}); view, _ = google_login(provider, {"sub": "p-viewer", "email": ACCOUNTS["viewer"]})
    assert admin.get("/api/users").status_code == 200 and admin.get("/api/settings").status_code == 200
    assert eng.get("/api/users").status_code == 403 and eng.get("/api/settings").status_code == 403
    assert view.get("/api/users").status_code == 403 and view.post("/api/monitor/start").status_code == 403
def test_email_matching_ignores_case(provider, three):
    c, _ = google_login(provider, {"sub": "case", "email": ACCOUNTS["engineer"].upper()}); assert c.get("/api/me").json["user"]["role"] == "engineer" and count_users() == 3
def test_google_can_never_promote_or_change_a_role_even_with_claims_that_say_so(provider, three):
    c, _ = google_login(provider, {"sub": "esc", "email": ACCOUNTS["viewer"], "role": "admin", "roles": ["admin"], "is_admin": True, "hd": "homingo.com"})
    assert c.get("/api/me").json["user"]["role"] == "viewer" and c.get("/api/users").status_code == 403
    assert db.val("SELECT role FROM users WHERE id=?", (three["viewer"]["id"],)) == "viewer"
def test_a_new_google_user_never_becomes_admin_or_engineer(provider, three):
    c, _ = google_login(provider, {"sub": "n", "email": "stranger@gmail.com", "role": "admin"}); assert c.get("/api/me").json["user"]["role"] == "viewer"
    assert db.val("SELECT COUNT(*) FROM users WHERE role='admin'") == 1
def test_a_second_google_identity_cannot_take_over_an_account_that_is_already_linked(provider, three):
    google_login(provider, {"sub": "owner", "email": ACCOUNTS["admin"]}); c, r = google_login(provider, {"sub": "someone-else", "email": ACCOUNTS["admin"]})
    assert err(r) == "failed" and not signed_in(c) and db.val("SELECT COUNT(*) FROM user_identities") == 1
def test_a_linked_identity_always_signs_in_to_its_own_user_even_if_the_google_email_changes(provider, three):
    google_login(provider, {"sub": "keep", "email": ACCOUNTS["engineer"]}); c, _ = google_login(provider, {"sub": "keep", "email": "renamed@gmail.com"})
    assert c.get("/api/me").json["user"]["id"] == three["engineer"]["id"] and count_users() == 3
def test_two_different_google_subjects_never_create_two_accounts_for_one_email(provider):
    google_login(provider, {"sub": "a", "email": "dup@gmail.com"}); c, r = google_login(provider, {"sub": "b", "email": "dup@gmail.com"})
    assert not signed_in(c) and db.val("SELECT COUNT(*) FROM users WHERE email='dup@gmail.com'") == 1
def test_google_signup_for_an_address_registered_by_password_links_instead_of_duplicating(provider):
    make_user("viewer", email="pw@gmail.com"); c, _ = google_login(provider, {"sub": "pw", "email": "pw@gmail.com"}); assert signed_in(c) and db.val("SELECT COUNT(*) FROM users WHERE email='pw@gmail.com'") == 1
def test_deactivated_accounts_cannot_sign_in_with_google_and_are_not_linked(provider):
    make_user("engineer", email="off@gmail.com", active=False); c, r = google_login(provider, {"sub": "off", "email": "off@gmail.com"})
    assert err(r) == "inactive" and not signed_in(c) and db.val("SELECT COUNT(*) FROM user_identities") == 0
def test_an_account_deactivated_after_linking_is_refused_and_its_sessions_end(provider):
    u = make_user("viewer", email="later@gmail.com"); c, _ = google_login(provider, {"sub": "later", "email": "later@gmail.com"}); assert signed_in(c)
    db.run("UPDATE users SET is_active=0 WHERE id=?", (u["id"],)); assert not signed_in(c)
    c2, r = google_login(provider, {"sub": "later", "email": "later@gmail.com"}); assert err(r) == "inactive" and not signed_in(c2)
def test_google_ownership_of_a_pending_registration_removes_the_registrants_password(provider, mailbox):
    """Someone registered victim@gmail.com with a password they chose but never verified it. The real owner arrives via Google: the account is theirs, the old password is dead."""
    c = flask_app().test_client(); tok = c.get("/register") and c.get("/login") and None
    service.register("Attacker", "victim@gmail.com", "Attacker-pw1", "Attacker-pw1", "1.2.3.4")
    google_login(provider, {"sub": "v", "email": "victim@gmail.com", "name": "Victim"})
    row = service.get_by_email("victim@gmail.com"); assert row["email_verified"] == 1
    assert login(flask_app().test_client(), "victim@gmail.com", "Attacker-pw1").status_code in (400, 401)
def test_deleting_a_user_removes_their_google_link(provider):
    google_login(provider, {"sub": "del", "email": "del@gmail.com"}); admin = make_user("admin", email="boss@example.com"); uid = service.get_by_email("del@gmail.com")["id"]
    service.delete_user(uid, admin["id"]); assert db.val("SELECT COUNT(*) FROM user_identities") == 0

# ---------------- sessions, redirects, logout, rate limits ----------------
def test_google_login_replaces_the_session_so_a_planted_one_is_useless(provider):
    c = flask_app().test_client(); c.get("/login")
    with c.session_transaction() as s: old_csrf = s["csrf"]; s["planted"] = "attacker-controlled"
    _, q = start(c); r = c.get("/auth/google/callback", query_string={"code": provider.make_code(q["nonce"], {"sub": "fx", "email": "fx@gmail.com"}), "state": q["state"]})
    with c.session_transaction() as s: assert s["csrf"] != old_csrf and "planted" not in s and s.get("sid")
def test_session_cookie_is_httponly_and_samesite():
    c = flask_app().test_client(); r = c.get("/login"); ck = r.headers.get("Set-Cookie", ""); assert "HttpOnly" in ck and "SameSite=Lax" in ck
def test_cookie_is_secure_in_production(monkeypatch, provider):
    monkeypatch.setenv("DEVGUARD_ENV", "production"); assert __import__("config").cookie_secure() is True
def test_after_google_login_you_land_where_you_were_going_but_never_off_site(provider):
    c = flask_app().test_client(); _, q = start(c, "/auth/google/login?next=/profile")
    assert c.get("/auth/google/callback", query_string={"code": provider.make_code(q["nonce"], {"sub": "nx", "email": "nx@gmail.com"}), "state": q["state"]}).headers["Location"] == "/profile"
    for evil in ("//evil.com", "https://evil.com", "/\\evil.com", "/auth/google/login"):
        c = flask_app().test_client(); _, q = start(c, "/auth/google/login?next=" + evil)
        assert c.get("/auth/google/callback", query_string={"code": provider.make_code(q["nonce"], {"sub": "nx", "email": "nx@gmail.com"}), "state": q["state"]}).headers["Location"] == "/", evil
def test_logout_after_google_login_ends_the_session_server_side(provider):
    c, _ = google_login(provider, {"sub": "lo", "email": "lo@gmail.com"})
    with c.session_transaction() as s: cookie_sid = s["sid"]
    assert c.post("/logout").status_code == 303 and not signed_in(c) and db.val("SELECT COUNT(*) FROM sessions") == 0
    c2 = flask_app().test_client()
    with c2.session_transaction() as s: s["sid"] = cookie_sid
    assert not signed_in(c2)                                  # a copied cookie is useless after logout
def test_logout_needs_a_csrf_token(provider):
    c, _ = google_login(provider, {"sub": "lc", "email": "lc@gmail.com"}); assert c.post("/logout", no_csrf=True).status_code == 400 and signed_in(c)
def test_google_login_is_rate_limited(provider, monkeypatch):
    for i in range(30): service._rate_hit("google_login", "127.0.0.1")
    c, r = google_login(provider, {"sub": "rl", "email": "rl@gmail.com"}); assert err(r) == "rate" and not signed_in(c)
def test_starting_google_login_is_rate_limited():
    for i in range(30): service._rate_hit("google_start", "127.0.0.1")
    assert err(flask_app().test_client().get("/auth/google/login")) == "rate"

# ---------------- existing password login is untouched ----------------
def test_password_login_and_logout_still_work_for_all_roles(provider, three):
    for role, email in ACCOUNTS.items():
        c = flask_app().test_client(); assert login(c, email).status_code == 303 and c.get("/api/me").json["user"]["role"] == role
        assert c.post("/logout").status_code == 303 and not signed_in(c)
def test_wrong_password_message_is_unchanged_and_does_not_reveal_google_accounts(provider):
    google_login(provider, {"sub": "e", "email": "g-user@gmail.com"}); c = flask_app().test_client()
    a = login(c, "g-user@gmail.com", "Wrong-pass1"); b = login(c, "nobody@gmail.com", "Wrong-pass1"); assert a.status_code == b.status_code == 401
    norm = lambda r: re.sub(r'csrf_token" value="[^"]+"|value="[^"]*"', "", r.get_data(as_text=True)); assert norm(a) == norm(b)
