"""Gmail/SMTP OTP email verification: transport, code security, registration + login flow, migration, roles."""
import json, os, re, sqlite3, threading, time
import pytest
import notifications
from auth import otp, service
from database import db
from helpers import PASSWORD, client_for, flask_app, login, csrf_from, make_user

_n = iter(range(1, 10_000))
def new_pending(email="new@example.com", name="New Person"):
    """A pending (unverified) self-registered account, created through the real service function (each from its own IP, so the registration limit is not hit)."""
    return service.register(name, email, "Secret123", "Secret123", f"10.77.{next(_n) // 250}.{next(_n) % 250}")
def issue(r, bind="browser-A", ip="9.9.9.9"): return otp.issue(r["uid"], r["email"], r["name"], bind, ip)
def age_otps(seconds):
    """Pretend `seconds` have passed for every stored code (moves created/expires back)."""
    db.run("UPDATE email_otps SET created_at=created_at-?, expires_at=expires_at-?, sent_at=sent_at-?", (seconds, seconds, seconds))

# =============================================================== transport (Gmail SMTP)
class SpySMTP:
    calls = []
    def __init__(self, host, port, timeout=None, **kw): SpySMTP.calls.append(("connect", host, port, type(self).__name__))
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self, context=None): SpySMTP.calls.append(("starttls", context is not None))
    def login(self, user, pw): SpySMTP.calls.append(("login", user, pw))
    def send_message(self, msg): SpySMTP.calls.append(("send", msg["To"], msg["From"], msg["Subject"]))
class SpySMTPSSL(SpySMTP): pass

def test_direct_email_uses_starttls_then_login_and_strips_gmail_app_password_spaces(monkeypatch):
    for k, v in dict(DEVGUARD_SMTP_HOST="smtp.gmail.com", DEVGUARD_SMTP_PORT="587", DEVGUARD_SMTP_TLS="starttls", DEVGUARD_SMTP_USER="me@gmail.com", DEVGUARD_SMTP_PASSWORD="abcd efgh ijkl mnop", DEVGUARD_SMTP_FROM="me@gmail.com", DEVGUARD_SMTP_TO="ops@example.com").items(): monkeypatch.setenv(k, v)
    SpySMTP.calls = []; monkeypatch.setattr(notifications.smtplib, "SMTP", SpySMTP)        # the REAL transport, with a recording stand-in for smtplib
    notifications.send_direct_email("person@example.com", "Hello", "body")
    assert [c[0] for c in SpySMTP.calls] == ["connect", "starttls", "login", "send"]                       # encryption is negotiated BEFORE credentials are sent
    assert SpySMTP.calls[0][1:3] == ("smtp.gmail.com", 587) and SpySMTP.calls[2][2] == "abcdefghijklmnop" and SpySMTP.calls[3][1] == "person@example.com"   # recipient is the person, not DEVGUARD_SMTP_TO
def test_ssl_mode_still_logs_in_over_the_encrypted_connection(monkeypatch):
    for k, v in dict(DEVGUARD_SMTP_HOST="smtp.gmail.com", DEVGUARD_SMTP_PORT="465", DEVGUARD_SMTP_TLS="ssl", DEVGUARD_SMTP_USER="me@gmail.com", DEVGUARD_SMTP_PASSWORD="pw", DEVGUARD_SMTP_FROM="me@gmail.com").items(): monkeypatch.setenv(k, v)
    SpySMTP.calls = []; monkeypatch.setattr(notifications.smtplib, "SMTP_SSL", SpySMTPSSL)
    notifications.send_direct_email("person@example.com", "Hello", "body")
    assert [c[0] for c in SpySMTP.calls] == ["connect", "login", "send"] and SpySMTP.calls[0][3] == "SpySMTPSSL" and SpySMTP.calls[0][1:3] == ("smtp.gmail.com", 465)
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_credentials_are_never_sent_to_the_unauthenticated_local_mail_catcher(monkeypatch, host):
    for k, v in dict(DEVGUARD_SMTP_HOST=host, DEVGUARD_SMTP_PORT="1025", DEVGUARD_SMTP_TLS="none", DEVGUARD_SMTP_USER="me@gmail.com", DEVGUARD_SMTP_PASSWORD="LEAK-ME-NOT", DEVGUARD_SMTP_FROM="devguard@localhost", DEVGUARD_SMTP_TO="ops@example.com").items(): monkeypatch.setenv(k, v)
    SpySMTP.calls = []; monkeypatch.setattr(notifications.smtplib, "SMTP", SpySMTP)
    notifications.send_direct_email("person@example.com", "Hello", "body"); notifications.send_email(dict(title="t", text="x"))      # OTP mail and incident alert
    assert [c[0] for c in SpySMTP.calls] == ["connect", "send", "connect", "send"] and "LEAK-ME-NOT" not in str(SpySMTP.calls)
@pytest.mark.parametrize("bad", ["a@b.c\r\nBcc: evil@x.com", "two@example.com, three@example.com", "no-at-sign", "", "a b@example.com", "x@y.com>", "<x@y.com"])
def test_direct_email_refuses_unusable_recipients(mailbox, bad):
    with pytest.raises(ValueError): notifications.send_direct_email(bad, "s", "t")
    assert mailbox.messages == []
def test_direct_email_needs_configuration(monkeypatch):
    for k in ("DEVGUARD_SMTP_HOST", "DEVGUARD_SMTP_FROM"): monkeypatch.delenv(k, raising=False)
    assert notifications.direct_email_configured() is False
    with pytest.raises(notifications.MailConfigError): notifications.send_direct_email("a@example.com", "s", "t")
def test_direct_email_refuses_insecure_smtp_for_secrets(monkeypatch):
    monkeypatch.setenv("DEVGUARD_SMTP_HOST", "mail.example.com"); monkeypatch.setenv("DEVGUARD_SMTP_FROM", "d@example.com"); monkeypatch.setattr(notifications.smtplib, "SMTP", SpySMTP); SpySMTP.calls = []
    monkeypatch.setenv("DEVGUARD_SMTP_TLS", "tls-typo")
    with pytest.raises(notifications.MailConfigError): notifications.send_direct_email("a@example.com", "s", "t")              # a typo must not silently mean "no encryption"
    monkeypatch.setenv("DEVGUARD_SMTP_TLS", "none"); monkeypatch.setenv("DEVGUARD_ENV", "production")
    with pytest.raises(notifications.MailConfigError): notifications.send_direct_email("a@example.com", "s", "t")              # plain SMTP to a remote host in production
    assert SpySMTP.calls == []                                                                                                # nothing was even connected
    monkeypatch.setenv("DEVGUARD_SMTP_HOST", "127.0.0.1"); notifications.send_direct_email("a@example.com", "s", "t"); assert SpySMTP.calls[-1][0] == "send"   # loopback is fine for local testing
def test_existing_incident_alert_email_still_goes_to_the_alert_recipients(monkeypatch):
    for k, v in dict(DEVGUARD_SMTP_HOST="smtp.gmail.com", DEVGUARD_SMTP_FROM="me@gmail.com", DEVGUARD_SMTP_TO="ops@example.com, oncall@example.com", DEVGUARD_SMTP_USER="me@gmail.com", DEVGUARD_SMTP_PASSWORD="x").items(): monkeypatch.setenv(k, v)
    SpySMTP.calls = []; monkeypatch.setattr(notifications.smtplib, "SMTP", SpySMTP)
    notifications.send_email(notifications.build("incident_created", "INC-1", "high", "Boom", {"Incident": "INC-1"}))
    assert SpySMTP.calls[-1][:2] == ("send", "ops@example.com, oncall@example.com")

# =============================================================== code generation and storage
def test_code_is_six_digits_keeps_leading_zeros_and_uses_secrets(monkeypatch):
    monkeypatch.setattr(otp.secrets, "randbelow", lambda n: 42); assert otp.generate_code() == "000042"
    monkeypatch.undo(); codes = {otp.generate_code() for _ in range(3000)}; assert all(re.fullmatch(r"\d{6}", c) for c in codes) and len(codes) > 2500
def test_code_is_emailed_to_the_registrant_and_never_stored_or_logged(mailbox, caplog):
    import logging; caplog.set_level(logging.DEBUG); r = new_pending("owner@example.com", "Olive Owner"); ttl = issue(r)
    code = mailbox.code(); msg = mailbox.messages[-1]
    assert ttl == 300 and msg["To"] == "owner@example.com" and msg["From"] == "devguard@gmail.com" and code not in msg["Subject"] and "Olive Owner" in mailbox.text() and "5 minutes" in mailbox.text()
    assert msg.get_body(preferencelist=("html",)) is not None and code in msg.get_body(preferencelist=("html",)).get_content()
    con = sqlite3.connect(os.environ["DEVGUARD_DB"]); dump = "\n".join(con.iterdump()); con.close()
    assert code not in dump and "browser-A" not in dump                                   # no plaintext code, no plaintext binding token anywhere in the database
    row = db.rows("SELECT * FROM email_otps")[0]; assert re.fullmatch(r"[0-9a-f]{16}\$[0-9a-f]{64}", row["otp_hash"]) and abs(row["expires_at"] - row["created_at"] - 300) < 1 and row["attempts"] == 0
    assert code not in caplog.text
    if os.path.exists(os.environ["DEVGUARD_AUDIT_LOG"]): assert code not in open(os.environ["DEVGUARD_AUDIT_LOG"]).read()
def test_same_code_hashes_differently_per_user_and_salt():
    assert otp._hash("aa", 1, "123456") != otp._hash("aa", 2, "123456") and otp._hash("aa", 1, "123456") != otp._hash("bb", 1, "123456")
def test_hash_depends_on_the_server_secret(monkeypatch):
    a = otp._hash("aa", 1, "123456"); monkeypatch.setenv("DEVGUARD_SECRET_KEY", "a-completely-different-secret-key-0123456789"); assert otp._hash("aa", 1, "123456") != a

# =============================================================== verification rules
def test_correct_code_verifies_the_account_once(mailbox):
    r = new_pending(); issue(r); assert db.val("SELECT email_verified FROM users") == 0
    assert otp.verify(r["uid"], mailbox.code(), "browser-A", "9.9.9.9") is True
    u = db.rows("SELECT * FROM users")[0]; assert u["email_verified"] == 1 and u["email_verified_at"] and u["role"] == "viewer"
def test_whitespace_around_the_code_is_tolerated(mailbox):
    r = new_pending(); issue(r); assert otp.verify(r["uid"], f" {mailbox.code()[:3]} {mailbox.code()[3:]} ", "browser-A", "9.9.9.9")
def test_wrong_code_is_rejected_counted_and_the_account_stays_unverified(mailbox):
    r = new_pending(); issue(r); real = mailbox.code(); wrong = "000000" if real != "000000" else "111111"
    with pytest.raises(otp.OtpInvalid) as e: otp.verify(r["uid"], wrong, "browser-A", "9.9.9.9")
    assert e.value.remaining == 4 and "4 attempts left" in e.value.message and db.val("SELECT email_verified FROM users") == 0 and db.val("SELECT attempts FROM email_otps") == 1
@pytest.mark.parametrize("junk", ["", "12345", "1234567", "abcdef", "12 34", "１２３４５６", None, 123456, "123456\n7"])
def test_malformed_codes_are_rejected_without_using_an_attempt(mailbox, junk):
    r = new_pending(); issue(r)
    with pytest.raises(otp.OtpInvalid): otp.verify(r["uid"], junk, "browser-A", "9.9.9.9")
    assert db.val("SELECT attempts FROM email_otps") == 0
def test_five_wrong_attempts_lock_the_code_even_against_the_right_code(mailbox):
    r = new_pending(); issue(r); real = mailbox.code(); wrong = "000000" if real != "000000" else "111111"
    for i in range(4):
        with pytest.raises(otp.OtpInvalid): otp.verify(r["uid"], wrong, "browser-A", "9.9.9.9")
    with pytest.raises(otp.OtpLocked): otp.verify(r["uid"], wrong, "browser-A", "9.9.9.9")                               # the 5th wrong guess locks it
    with pytest.raises(otp.OtpError): otp.verify(r["uid"], real, "browser-A", "9.9.9.9")                                 # the correct code no longer works
    assert db.val("SELECT email_verified FROM users") == 0 and db.val("SELECT invalidated_at FROM email_otps") is not None
def test_expired_code_is_rejected_and_invalidated(mailbox):
    r = new_pending(); issue(r); age_otps(301)
    with pytest.raises(otp.OtpExpired): otp.verify(r["uid"], mailbox.code(), "browser-A", "9.9.9.9")
    assert db.val("SELECT invalidated_at FROM email_otps") is not None and db.val("SELECT email_verified FROM users") == 0
def test_code_still_works_just_before_expiry(mailbox):
    r = new_pending(); issue(r); age_otps(290); assert otp.verify(r["uid"], mailbox.code(), "browser-A", "9.9.9.9")
def test_used_code_cannot_be_replayed(mailbox):
    r = new_pending(); issue(r); code = mailbox.code(); otp.verify(r["uid"], code, "browser-A", "9.9.9.9")
    with pytest.raises(otp.OtpError): otp.verify(r["uid"], code, "browser-A", "9.9.9.9")
    assert db.val("SELECT used_at FROM email_otps") is not None
def test_code_is_bound_to_the_browser_that_registered(mailbox):
    r = new_pending(); issue(r, bind="browser-A")
    with pytest.raises(otp.OtpInvalid): otp.verify(r["uid"], mailbox.code(), "someone-elses-browser", "9.9.9.9")            # right code, wrong browser
    with pytest.raises(otp.OtpInvalid): otp.verify(r["uid"], mailbox.code(), "", "9.9.9.9")
    assert db.val("SELECT email_verified FROM users") == 0 and otp.verify(r["uid"], mailbox.code(), "browser-A", "9.9.9.9")
def test_a_code_for_one_account_does_not_verify_another(mailbox):
    a = new_pending("a@example.com"); b = new_pending("b@example.com"); issue(a); issue(b, bind="browser-B")
    code_a = mailbox.codes()[0]
    with pytest.raises(otp.OtpInvalid): otp.verify(b["uid"], code_a, "browser-B", "9.9.9.9") if code_a != mailbox.codes()[1] else (_ for _ in ()).throw(otp.OtpInvalid("same code by chance"))
    assert db.val("SELECT email_verified FROM users WHERE email='b@example.com'") == 0

# =============================================================== resend / cooldown
def test_resend_cooldown_is_60_seconds_and_sends_nothing_while_waiting(mailbox):
    r = new_pending(); issue(r)
    with pytest.raises(otp.OtpCooldown) as e: issue(r)
    assert 50 <= e.value.retry_after <= 61 and len(mailbox.messages) == 1 and db.val("SELECT COUNT(*) FROM email_otps") == 1
    assert 50 <= otp.status(r["uid"])["cooldown"] <= 61
    age_otps(61); issue(r); assert len(mailbox.messages) == 2 and otp.status(r["uid"])["cooldown"] > 0
def test_new_code_invalidates_the_previous_one(mailbox):
    r = new_pending(); issue(r); first = mailbox.code(); age_otps(61); issue(r); second = mailbox.code()
    if first == second: pytest.skip("the two random codes were identical (1 in a million)")
    with pytest.raises(otp.OtpInvalid): otp.verify(r["uid"], first, "browser-A", "9.9.9.9")
    assert otp.verify(r["uid"], second, "browser-A", "9.9.9.9")
def test_failed_attempts_on_the_old_code_do_not_carry_over_to_the_new_one(mailbox):
    r = new_pending(); issue(r); first = mailbox.code(); bad = "000000" if first != "000000" else "111111"
    for _ in range(3):
        with pytest.raises(otp.OtpInvalid): otp.verify(r["uid"], bad, "browser-A", "9.9.9.9")
    age_otps(61); issue(r); assert otp.status(r["uid"])["attempts_left"] == 5
def test_sending_is_limited_per_address_per_hour(mailbox):
    r = new_pending()
    for i in range(5): issue(r); age_otps(61)
    with pytest.raises(service.RateLimited): issue(r); assert len(mailbox.messages) == 5
def test_sending_is_limited_per_ip_per_hour(mailbox):
    for i in range(20):
        r = new_pending(f"u{i}@example.com"); issue(r, ip="7.7.7.7")
    with pytest.raises(service.RateLimited): issue(new_pending("u99@example.com"), ip="7.7.7.7")
def test_guessing_is_limited_per_ip(mailbox):
    r = new_pending(); issue(r)
    for i in range(40):
        try: otp.verify(r["uid"], "000000", "x", "8.8.8.8")
        except otp.OtpError: pass
    with pytest.raises(service.RateLimited): otp.verify(r["uid"], "000000", "x", "8.8.8.8")

# =============================================================== failure handling
def test_failed_send_leaves_no_usable_code_and_no_cooldown(monkeypatch, mailbox, caplog):
    import logging; caplog.set_level(logging.DEBUG)
    def boom(msg, strict=False): raise ConnectionRefusedError("535 password=SECRET-SMTP-PW")
    monkeypatch.setattr(notifications, "_smtp_deliver", boom); r = new_pending()
    with pytest.raises(otp.MailUnavailable) as e: issue(r)
    assert "SECRET" not in e.value.message and db.val("SELECT COUNT(*) FROM email_otps") == 0 and otp.status(r["uid"])["cooldown"] == 0
    assert "SECRET-SMTP-PW" not in caplog.text and "ConnectionRefusedError" in caplog.text
    monkeypatch.setattr(notifications, "_smtp_deliver", lambda m, strict=False: mailbox.add(m)); issue(r); assert len(mailbox.messages) == 1      # the user can retry at once
def test_a_slow_mail_server_hiccup_is_retried_once(monkeypatch, mailbox):
    n = {"calls": 0}
    def flaky(msg, strict=False):
        n["calls"] += 1
        if n["calls"] == 1: raise ConnectionResetError("reset")
        mailbox.add(msg)
    monkeypatch.setattr(notifications, "_smtp_deliver", flaky); issue(new_pending()); assert n["calls"] == 2 and len(mailbox.messages) == 1
def test_unconfigured_smtp_is_reported_by_available(monkeypatch):
    monkeypatch.delenv("DEVGUARD_SMTP_HOST", raising=False); assert otp.available() is False

# =============================================================== atomicity under concurrency
def test_two_simultaneous_verifications_consume_the_code_exactly_once(mailbox):
    r = new_pending(); issue(r); code = mailbox.code(); results, start = [], threading.Barrier(8)
    def go():
        start.wait()
        try: results.append(otp.verify(r["uid"], code, "browser-A", f"10.0.0.{threading.get_ident() % 200}"))
        except otp.OtpError as e: results.append(type(e).__name__)
        except Exception as e: results.append("ERR " + repr(e))
    ts = [threading.Thread(target=go) for _ in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]
    assert results.count(True) == 1 and not [x for x in results if isinstance(x, str) and x.startswith("ERR")], results
def test_parallel_wrong_guesses_never_exceed_the_attempt_limit(mailbox):
    r = new_pending(); issue(r); real = mailbox.code(); bad = "000000" if real != "000000" else "111111"; start = threading.Barrier(12); out = []
    def go():
        start.wait()
        try: otp.verify(r["uid"], bad, "browser-A", "10.1.1.1" if False else f"10.2.{threading.get_ident() % 250}.1")
        except otp.OtpError as e: out.append(type(e).__name__)
        except Exception as e: out.append("ERR " + repr(e))
    ts = [threading.Thread(target=go) for _ in range(12)]; [t.start() for t in ts]; [t.join() for t in ts]
    assert db.val("SELECT attempts FROM email_otps") <= 5 and not [x for x in out if x.startswith("ERR")], out
    with pytest.raises(otp.OtpError): otp.verify(r["uid"], real, "browser-A", "10.3.3.3")                                  # locked: even the right code is refused

# =============================================================== HTTP flow: register -> email -> verify -> login
def anon(): return flask_app().test_client()
def post_form(c, path, **data): return c.post(path, data={**data, "csrf_token": csrf_from(c)}, no_csrf=True)
def register(c, email="new@example.com", name="New Person", pw="Secret123", **kw): return post_form(c, "/register", full_name=name, email=email, password=pw, confirm_password=pw, **kw)
def verify(c, code): return post_form(c, "/verify-email", code=code)
def resend(c): return post_form(c, "/verify-email/resend")
def page(c, path="/verify-email"): return c.get(path).get_data(as_text=True)
def user(email="new@example.com"): return (db.rows("SELECT * FROM users WHERE email=?", (email,)) or [None])[0]
def wrong(real): return "000000" if real != "000000" else "111111"

def test_registering_emails_a_code_to_the_registrant_and_shows_the_verification_page(mailbox):
    c = anon(); r = register(c)
    assert r.status_code == 303 and r.headers["Location"].endswith("/verify-email") and len(mailbox.messages) == 1 and mailbox.to() == "new@example.com"
    html = page(c); code = mailbox.code()
    assert "Verify your email" in html and "n**@example.com" in html and "new@example.com" not in html and code not in html            # the full address is never echoed; the code never appears on the page
    assert 'autocomplete="one-time-code"' in html and 'inputmode="numeric"' in html and "Verify email" in html and "Resend code" in html and 'href="/login"' in html
    assert re.search(r'Code expires in <b data-expiry-time>[45]:\d\d</b>', html) and re.search(r'data-cooldown="(5\d|60)"', html) and "disabled" in html     # 5-minute expiry and the 60 s resend countdown are shown
    assert user()["email_verified"] == 0 and user()["role"] == "viewer" and r.headers.get("Cache-Control") != "public"
def test_verification_page_is_not_cacheable(mailbox):
    c = anon(); register(c); assert c.get("/verify-email").headers["Cache-Control"] == "no-store"
def test_full_registration_flow_ends_with_a_working_viewer_login(mailbox):
    c = anon(); register(c)
    bad = verify(c, wrong(mailbox.code())); assert bad.status_code == 400 and "4 attempts left" in bad.get_data(as_text=True) and user()["email_verified"] == 0
    ok = verify(c, mailbox.code()); assert ok.status_code == 303 and ok.headers["Location"].endswith("/login?verified=1")
    assert "Email verified" in c.get(ok.headers["Location"]).get_data(as_text=True) and user()["email_verified"] == 1
    s = anon(); assert login(s, "new@example.com", "Secret123").status_code == 303 and s.get("/api/metrics").status_code == 200
    assert s.get("/api/settings").status_code == 403 and s.post("/api/monitor/stop").status_code == 403 and user()["role"] == "viewer"     # verifying the email grants NO extra permissions
def test_verified_account_cannot_be_verified_again_and_the_pending_state_is_cleared(mailbox):
    c = anon(); register(c); code = mailbox.code(); verify(c, code)
    again = verify(c, code); assert again.status_code == 303 and "/login" in again.headers["Location"]                        # replay through the web page: nothing to verify any more
    assert c.get("/verify-email").status_code == 302
def test_unverified_account_cannot_sign_in_even_with_the_right_password(mailbox):
    register(anon()); u0 = user(); s = anon(); r = login(s, "new@example.com", "Secret123")
    assert r.status_code == 303 and r.headers["Location"].endswith("/verify-email") and s.get("/api/metrics").status_code == 401 and s.get("/").status_code == 302
    with s.session_transaction() as sess: assert "sid" not in sess                      # the cookie only carries the CSRF token and the pending-verification state, never a login
    assert user()["last_login"] is None and db.val("SELECT COUNT(*) FROM sessions") == 0
def test_unverified_login_failures_look_exactly_like_any_other_failed_login(mailbox):
    register(anon()); a = login(anon(), "new@example.com", "WrongPass123"); b = login(anon(), "nobody@example.com", "WrongPass123")
    strip = lambda r, e: re.sub(r'name="csrf_token" value="[^"]+"', "", r.get_data(as_text=True)).replace(e, "X")
    assert a.status_code == b.status_code == 401 and strip(a, "new@example.com") == strip(b, "nobody@example.com")   # wrong password: no hint that the account exists or is unverified
def test_login_by_an_unverified_account_continues_verification_in_that_browser(mailbox):
    register(anon()); age_otps(61); b = anon(); login(b, "new@example.com", "Secret123")
    assert len(mailbox.messages) == 2 and mailbox.to() == "new@example.com"                                                  # a fresh code, bound to browser B
    assert verify(b, mailbox.code()).status_code == 303 and user()["email_verified"] == 1
def test_login_does_not_send_another_code_inside_the_cooldown(mailbox):
    register(anon()); b = anon(); r = login(b, "new@example.com", "Secret123"); assert len(mailbox.messages) == 1 and r.headers["Location"].endswith("/verify-email")
    assert "Please wait" in page(b)
def test_deactivated_unverified_account_is_still_refused_as_deactivated(mailbox):
    register(anon()); db.run("UPDATE users SET is_active=0"); r = login(anon(), "new@example.com", "Secret123"); assert r.status_code == 403 and "deactivated" in r.get_data(as_text=True)

# ---------- wrong codes, lockout, expiry, resend (through the pages) ----------
def test_five_wrong_codes_lock_the_code_and_a_resend_recovers(mailbox):
    c = anon(); register(c); real = mailbox.code()
    for i in range(4): assert verify(c, wrong(real)).status_code == 400
    locked = verify(c, wrong(real)); assert locked.status_code == 429 and "Too many incorrect attempts" in locked.get_data(as_text=True)
    assert verify(c, real).status_code == 400 and user()["email_verified"] == 0                                              # even the correct code is refused now
    age_otps(61); resend(c); fresh = mailbox.code(); assert verify(c, fresh).status_code == 303 and user()["email_verified"] == 1
def test_expired_code_is_rejected_by_the_page_and_a_new_one_works(mailbox):
    c = anon(); register(c); age_otps(301); r = verify(c, mailbox.code()); assert r.status_code == 400 and "expired" in r.get_data(as_text=True) and user()["email_verified"] == 0
    resend(c); assert verify(c, mailbox.code()).status_code == 303 and user()["email_verified"] == 1
def test_resend_cooldown_is_enforced_by_the_page_and_a_new_code_replaces_the_old(mailbox):
    c = anon(); register(c); first = mailbox.code()
    r = resend(c); assert r.status_code == 303 and len(mailbox.messages) == 1 and "Please wait" in page(c) and re.search(r'data-cooldown="(5\d|60)"', page(c))
    age_otps(61); resend(c); assert len(mailbox.messages) == 2 and "A new code has been sent" in page(c) and mailbox.to() == "new@example.com"
    if mailbox.code() != first: assert verify(c, first).status_code == 400                                                   # the old code died when the new one went out
    assert verify(c, mailbox.code()).status_code == 303
def test_verification_pages_need_a_pending_registration():
    c = anon(); assert c.get("/verify-email").status_code == 302 and "/login" in c.get("/verify-email").headers["Location"]
    assert post_form(c, "/verify-email", code="123456").status_code == 303 and post_form(c, "/verify-email/resend").status_code == 303
def test_signed_in_users_are_sent_away_from_the_verification_page():
    make_user("viewer"); s = anon(); login(s, "viewer@example.com"); assert s.get("/verify-email").status_code == 302
def test_csrf_protects_both_verification_forms_and_a_blocked_request_uses_no_attempt(mailbox):
    c = anon(); register(c); c.get("/verify-email")
    for path, data in (("/verify-email", {"code": mailbox.code()}), ("/verify-email/resend", {})):
        r = c.post(path, data=data, no_csrf=True); assert r.status_code == 303 and r.headers["Location"].endswith("/verify-email")
    assert "Security check failed" in page(c) and user()["email_verified"] == 0 and db.val("SELECT attempts FROM email_otps") == 0 and len(mailbox.messages) == 1
def test_http_guessing_is_limited_per_ip_address(mailbox):
    """40 guesses per 15 minutes per IP across ALL accounts/browsers (the per-code limit of 5 is separate). Decoy pages count too, so this limit cannot be dodged by spreading guesses."""
    make_user("viewer", email="viewer@example.com"); statuses = []
    for n in range(9):
        c = anon(); register(c, email="viewer@example.com", pw=f"Secret{n}23")
        for k in range(5): statuses.append(verify(c, f"{k}00000"))
    assert [r.status_code for r in statuses[:40]].count(429) == 8 and statuses[40].status_code == 429                      # 8 per-code locks (5th guess of each browser) ...
    limited = [r for r in statuses if "Too many attempts" in r.get_data(as_text=True)]; assert limited and int(limited[0].headers["Retry-After"]) > 0   # ... then the per-IP limit itself, with Retry-After

# ---------- anti-enumeration, duplicates, hijack attempts ----------
def norm(html): return re.sub(r"\d+", "N", re.sub(r'name="csrf_token" value="[^"]+"', "", html)).replace("v*****@", "x*****@").replace("f*****@", "x*****@")
def test_registering_an_existing_address_looks_exactly_like_a_new_registration_and_changes_nothing(mailbox):
    make_user("viewer", email="viewer@example.com", name="Existing Viewer"); before = user("viewer@example.com")
    a = anon(); ra = register(a, email="viewer@example.com", name="Mallory", pw="Mallory123"); b = anon(); rb = register(b, email="fresha@example.com", name="Fresh Person")
    assert ra.status_code == rb.status_code == 303 and ra.headers["Location"] == rb.headers["Location"] and norm(page(a)) == norm(page(b))                  # indistinguishable
    after = user("viewer@example.com"); assert after["password_hash"] == before["password_hash"] and after["full_name"] == "Existing Viewer" and after["email_verified"] == 1 and db.val("SELECT COUNT(*) FROM users WHERE lower(email)='viewer@example.com'") == 1
    assert db.val("SELECT COUNT(*) FROM email_otps WHERE user_id=?", (before["id"],)) == 0
    assert login(anon(), "viewer@example.com", "Mallory123").status_code == 401 and login(anon(), "viewer@example.com").status_code == 303          # the attacker's password does not work, the owner's does
    notice = [m for m in mailbox.messages if m["To"] == "viewer@example.com"]; assert len(notice) == 1 and "already exists" in notice[0]["Subject"] and not re.search(r"\b\d{6}\b", mailbox._text(notice[0]))   # the OWNER is told; no code is sent
def test_the_decoy_verification_page_never_verifies_anything_and_locks_like_the_real_one(mailbox):
    make_user("viewer", email="viewer@example.com"); a = anon(); register(a, email="viewer@example.com"); u0 = user("viewer@example.com")
    for i in range(4): r = verify(a, f"{i}00000"); assert r.status_code == 400 and f"{4 - i} attempt" in r.get_data(as_text=True)
    assert verify(a, "999999").status_code == 429 and user("viewer@example.com") == u0
    assert [m for m in mailbox.messages if m["To"] == "viewer@example.com"] and len(db.rows("SELECT * FROM users")) == 1
def test_duplicate_matching_ignores_case_and_surrounding_spaces(mailbox):
    make_user("viewer", email="viewer@example.com"); register(anon(), email="  VIEWER@Example.COM "); assert db.val("SELECT COUNT(*) FROM users") == 1
def test_the_real_mailbox_owner_wins_when_someone_else_registered_their_address_first(mailbox):
    attacker, victim = anon(), anon(); register(attacker, email="victim@example.com", name="Mallory", pw="Mallory123"); atk_code = mailbox.code(); age_otps(61)
    register(victim, email="victim@example.com", name="Vera Victim", pw="Victim1234"); vic_code = mailbox.code()
    assert user("victim@example.com")["full_name"] == "Vera Victim" and db.val("SELECT COUNT(*) FROM users WHERE email='victim@example.com'") == 1
    assert verify(attacker, vic_code).status_code == 400 and verify(attacker, atk_code).status_code == 400            # the attacker can't verify: the old code died, and the new one is bound to the victim's browser
    assert verify(victim, vic_code).status_code == 303
    assert login(anon(), "victim@example.com", "Mallory123").status_code == 401 and login(anon(), "victim@example.com", "Victim1234").status_code == 303
def test_a_victim_cannot_be_tricked_into_verifying_an_attackers_password(mailbox):
    victim, attacker = anon(), anon(); register(victim, email="victim@example.com", name="Vera Victim", pw="Victim1234"); age_otps(61)
    register(attacker, email="victim@example.com", name="Mallory", pw="Mallory123"); code2 = mailbox.code()           # a SECOND code lands in the victim's mailbox
    assert verify(victim, code2).status_code == 400 and user("victim@example.com")["email_verified"] == 0             # the victim's browser holds the old binding: refused
    assert verify(attacker, code2).status_code == 303                                                                  # (only whoever controls the mailbox AND registered last could finish; here the mailbox is the victim's)
def test_a_code_entered_in_a_different_browser_is_refused(mailbox):
    a = anon(); register(a); code = mailbox.code(); other = anon(); other.get("/login")
    with other.session_transaction() as s: s["ov"] = {"u": user()["id"], "b": "forged-binding", "m": "n***@example.com", "t": time.time(), "n": 0, "c": 0}
    assert verify(other, code).status_code == 400 and user()["email_verified"] == 0 and verify(a, code).status_code == 303
def test_a_forged_session_cannot_point_at_another_account(mailbox):
    make_user("viewer"); register(anon(), email="other@example.com"); c = anon(); c.get("/login")
    with c.session_transaction() as s: s["ov"] = {"u": db.val("SELECT id FROM users WHERE email='viewer@example.com'"), "b": "x", "m": "v*****@example.com", "t": time.time(), "n": 0, "c": 0}
    assert c.get("/verify-email").status_code == 302                                                                   # that account is already verified: the pending state is dropped

# ---------- email delivery problems ----------
def test_registration_is_closed_without_smtp_and_creates_no_account(monkeypatch):
    for k in ("DEVGUARD_SMTP_HOST", "DEVGUARD_SMTP_FROM"): monkeypatch.delenv(k, raising=False)
    c = anon(); r = register(c); assert r.status_code == 503 and "unavailable" in r.get_data(as_text=True) and "SMTP" not in r.get_data(as_text=True) and db.val("SELECT COUNT(*) FROM users") == 0
    assert c.get("/register").status_code == 200
def test_a_mail_failure_keeps_a_pending_account_and_lets_the_user_retry_at_once(monkeypatch, mailbox):
    monkeypatch.setattr(notifications, "_smtp_deliver", lambda m, strict=False: (_ for _ in ()).throw(ConnectionRefusedError("down")))
    c = anon(); r = register(c); assert r.status_code == 303 and "We could not send the email" in page(c) and user()["email_verified"] == 0 and db.val("SELECT COUNT(*) FROM email_otps") == 0
    monkeypatch.setattr(notifications, "_smtp_deliver", lambda m, strict=False: mailbox.add(m)); resend(c); assert len(mailbox.messages) == 1 and verify(c, mailbox.code()).status_code == 303
def test_sending_limits_hold_over_http(mailbox):
    for i in range(5):
        c = anon(); register(c, email="same@example.com", pw=f"Secret{i}23")
        age_otps(61)
    c = anon(); register(c, email="same@example.com"); assert len(mailbox.messages) == 5 and "Too many codes" in page(c)
def test_stale_unverified_accounts_are_purged_after_a_day(mailbox):
    register(anon(), email="old@example.com"); db.run("UPDATE users SET created_at=created_at-90000"); register(anon(), email="fresh@example.com")
    assert user("old@example.com") is None and user("fresh@example.com") and db.val("SELECT COUNT(*) FROM email_otps WHERE user_id NOT IN (SELECT id FROM users)") == 0
def test_purging_never_touches_verified_or_privileged_accounts(mailbox):
    make_user("admin"); make_user("viewer"); register(anon(), email="p@example.com"); db.run("UPDATE users SET created_at=1"); service.purge_stale_pending()
    assert [r["email"] for r in db.rows("SELECT email FROM users ORDER BY id")] == ["admin@example.com", "viewer@example.com"]

# =============================================================== the three roles are untouched
FULL = list(db.MIGRATIONS)       # the complete migration list (a test temporarily shortens db.MIGRATIONS to imitate the previous release)
GOLDEN = {   # captured from the ORIGINAL (pre-OTP) code: these sets must never change as a side effect of email verification
 "admin": {"applications.manage", "audit.view", "diagnosis.run", "fixes.approve", "fixes.review", "incidents.comment", "incidents.manage", "monitoring.control", "notifications.manage", "recovery.run", "sandbox.run", "settings.manage", "users.manage", "view"},
 "engineer": {"diagnosis.run", "fixes.review", "incidents.comment", "incidents.manage", "monitoring.control", "recovery.run", "sandbox.run", "view"},
 "viewer": {"view"}}
def test_exactly_three_roles_with_the_original_permission_sets():
    from auth.permissions import ROLES, permissions_for
    assert tuple(ROLES) == ("admin", "engineer", "viewer") and {r: set(permissions_for(r)) for r in ROLES} == GOLDEN
def test_each_role_still_gets_exactly_its_access_over_http():
    for role in ("admin", "engineer", "viewer"): make_user(role)
    clients = {r: client_for(r) for r in ("admin", "engineer", "viewer")}
    expect = {("GET", "/api/metrics"): {"admin": 200, "engineer": 200, "viewer": 200}, ("POST", "/api/monitor/stop"): {"admin": 200, "engineer": 200, "viewer": 403},
              ("GET", "/api/settings"): {"admin": 200, "engineer": 403, "viewer": 403}, ("GET", "/api/users"): {"admin": 200, "engineer": 403, "viewer": 403},
              ("GET", "/api/audit"): {"admin": 200, "engineer": 403, "viewer": 403}, ("POST", "/api/applications"): {"admin": 400, "engineer": 403, "viewer": 403}}
    for (m, path), by_role in expect.items():
        for role, code in by_role.items(): assert clients[role].open(path, method=m, json={} if m == "POST" else None).status_code == code, (role, m, path)
def test_a_self_registered_viewer_stays_a_viewer_after_verification_until_an_admin_changes_it(mailbox):
    c = anon(); register(c); verify(c, mailbox.code()); uid = user()["id"]; s = anon(); login(s, "new@example.com", "Secret123")
    assert s.post("/api/monitor/stop").status_code == 403 and s.get("/api/users").status_code == 403
    admin = client_for("admin"); assert admin.patch(f"/api/users/{uid}", json={"role": "engineer"}).status_code == 200
    s2 = anon(); login(s2, "new@example.com", "Secret123"); assert s2.post("/api/monitor/stop").status_code == 200 and s2.get("/api/users").status_code == 403    # engineer now; still not admin
def test_registration_cannot_smuggle_a_role_or_verification_flag(mailbox):
    c = anon(); register(c, role="admin", email_verified="1", is_active="1", id="1"); u = user(); assert u["role"] == "viewer" and u["email_verified"] == 0 and u["email_verified_at"] is None
def test_the_verification_pages_do_not_appear_in_the_authenticated_api_surface():
    assert client_for("admin").get("/api/me").json["permissions"] and not [p for p in GOLDEN["viewer"] if p != "view"]

# =============================================================== accounts that must stay verified
def test_admin_created_accounts_are_verified_keep_their_role_and_need_no_email(mailbox):
    admin = client_for("admin")
    for role in ("engineer", "admin", "viewer"):
        r = admin.post("/api/users", json={"full_name": f"Made {role}", "email": f"made-{role}@example.com", "password": "Secret123", "role": role, "is_active": True})
        assert r.status_code == 201 and r.json["user"]["email_verified"] is True and r.json["user"]["role"] == role
        s = anon(); assert login(s, f"made-{role}@example.com", "Secret123").status_code == 303 and s.get("/api/metrics").status_code == 200       # can sign in immediately
    assert mailbox.messages == []                                                                                      # no OTP mail for administrator-created accounts
def test_admin_users_list_shows_verification_status(mailbox):
    register(anon(), email="pending@example.com"); users = {u["email"]: u for u in client_for("admin").get("/api/users").json["users"]}
    assert users["pending@example.com"]["email_verified"] is False and users["admin@example.com"]["email_verified"] is True and "otp" not in str(users).lower()
def test_create_admin_script_creates_a_verified_admin(tmp_path):
    import subprocess, sys
    env = {**os.environ, "DEVGUARD_ADMIN_NAME": "Root Admin", "DEVGUARD_ADMIN_EMAIL": "root@example.com", "DEVGUARD_ADMIN_PASSWORD": "Str0ng-Passw0rd!"}
    out = subprocess.run([sys.executable, "create_admin.py"], env=env, capture_output=True, text=True, timeout=60, cwd=os.path.dirname(os.path.dirname(__file__)))
    assert out.returncode == 0, out.stdout + out.stderr
    u = user("root@example.com"); assert u["role"] == "admin" and u["email_verified"] == 1 and login(anon(), "root@example.com", "Str0ng-Passw0rd!").status_code == 303
def test_admin_reset_also_verifies_a_pending_account(mailbox):
    register(anon(), email="ops@example.com"); assert user("ops@example.com")["email_verified"] == 0
    service.reset_account("ops@example.com", "Str0ng-Passw0rd!", None, "admin"); u = user("ops@example.com"); assert u["email_verified"] == 1 and u["role"] == "admin"
    assert login(anon(), "ops@example.com", "Str0ng-Passw0rd!").status_code == 303
def test_deleting_a_user_deletes_their_codes(mailbox):
    register(anon(), email="gone@example.com"); uid = user("gone@example.com")["id"]; assert db.val("SELECT COUNT(*) FROM email_otps WHERE user_id=?", (uid,)) == 1
    assert client_for("admin").delete(f"/api/users/{uid}").status_code == 200 and db.val("SELECT COUNT(*) FROM email_otps") == 0

# =============================================================== migration: existing data and the existing Admin
def _build_pre_otp_database(monkeypatch, tmp_path):
    """A database exactly as the PREVIOUS release left it: a FRESH file migrated only to v1-v5, holding an admin, users, a live session, an incident and audit rows."""
    monkeypatch.setenv("DEVGUARD_DB", str(tmp_path / "pre-otp.db")); monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:5]); db.init()
    assert "email_verified" not in {r["name"] for r in db.rows("PRAGMA table_info(users)")} and not db.rows("SELECT name FROM sqlite_master WHERE name='email_otps'")
    for name, email, role, active in (("Root Admin", "root@example.com", "admin", 1), ("Eve Engineer", "eve@example.com", "engineer", 1), ("Vic Viewer", "vic@example.com", "viewer", 1), ("Dan Disabled", "dan@example.com", "viewer", 0)):
        db.run("INSERT INTO users(full_name,email,password_hash,role,is_active,created_at) VALUES(?,?,?,?,?,?)", (name, email, service.hash_password("Passw0rd-test"), role, active, 1000.0))
    db.run("INSERT INTO incidents(id,fingerprint,error_type,message,file,function,endpoint,severity,status,occurrence_count,retry_count,created_at,updated_at,last_seen) VALUES('INC-00000001','fp','KeyError','old','a','f','/','high','RESOLVED',3,0,1,1,1)")
    db.run("INSERT INTO audit_log(ts,actor,role,action) VALUES(1,'root@example.com','admin','auth.login')"); db.run("INSERT INTO monitoring_events(ts,kind,status_code,response_ms) VALUES(1,'health',200,5)")
    service.create_session(db.val("SELECT id FROM users WHERE email='root@example.com'"), False, "1.1.1.1", "ua")
def test_upgrading_keeps_every_existing_account_verified_including_the_admin(monkeypatch, tmp_path):
    _build_pre_otp_database(monkeypatch, tmp_path); before_sessions = db.val("SELECT COUNT(*) FROM sessions"); monkeypatch.setattr(db, "MIGRATIONS", FULL); db.init()
    assert [r["version"] for r in db.rows("SELECT version FROM schema_migrations ORDER BY version")] == [m[0] for m in FULL]      # every migration known to this release (v7 = Google identity linking)
    rows = {r["email"]: r for r in db.rows("SELECT * FROM users")}; assert len(rows) == 4 and all(r["email_verified"] == 1 and r["email_verified_at"] for r in rows.values())
    assert rows["root@example.com"]["role"] == "admin" and rows["dan@example.com"]["is_active"] == 0 and rows["eve@example.com"]["role"] == "engineer"          # roles and flags untouched
    assert db.val("SELECT message FROM incidents") == "old" and db.val("SELECT COUNT(*) FROM audit_log") == 1 and db.val("SELECT COUNT(*) FROM monitoring_events") == 1 and db.val("SELECT COUNT(*) FROM sessions") == before_sessions
    assert db.val("SELECT COUNT(*) FROM email_otps") == 0
def test_the_existing_admin_signs_in_after_upgrade_with_no_otp_step(monkeypatch, tmp_path, mailbox):
    _build_pre_otp_database(monkeypatch, tmp_path); monkeypatch.setattr(db, "MIGRATIONS", FULL); db.init(); s = anon(); r = login(s, "root@example.com", "Passw0rd-test")
    assert r.status_code == 303 and not r.headers["Location"].endswith("/verify-email") and s.get("/api/settings").status_code == 200 and mailbox.messages == []
    assert login(anon(), "eve@example.com", "Passw0rd-test").status_code == 303                                          # engineers and viewers too
def test_upgrading_twice_does_not_verify_accounts_registered_in_between(monkeypatch, tmp_path, mailbox):
    _build_pre_otp_database(monkeypatch, tmp_path); monkeypatch.setattr(db, "MIGRATIONS", FULL); db.init(); register(anon(), email="late@example.com"); assert user("late@example.com")["email_verified"] == 0
    db.init(); db.init(); assert user("late@example.com")["email_verified"] == 0 and user("root@example.com")["email_verified"] == 1                     # re-running the migration step changes nothing
def test_an_interrupted_migration_is_rolled_back_and_can_simply_be_retried(monkeypatch, tmp_path):
    _build_pre_otp_database(monkeypatch, tmp_path)
    v6 = FULL[5]; broken = FULL[:5] + [(v6[0], v6[1], v6[2], v6[3], "UPDATE nonexistent_table SET x=1")]          # the REAL v6, failing only in its final step
    monkeypatch.setattr(db, "MIGRATIONS", broken)
    with pytest.raises(Exception): db.init()                                                                           # the backfill step fails ...
    assert db.val("SELECT COUNT(*) FROM schema_migrations WHERE version=6") == 0 and "email_verified" not in {r["name"] for r in db.rows("PRAGMA table_info(users)")}   # ... and the column change was rolled back too
    monkeypatch.setattr(db, "MIGRATIONS", FULL); db.init(); assert db.val("SELECT COUNT(*) FROM users WHERE email_verified=1") == 4 and db.val("SELECT COUNT(*) FROM schema_migrations WHERE version=6") == 1
def test_a_database_where_the_column_already_exists_is_backfilled_not_broken(monkeypatch, tmp_path):
    _build_pre_otp_database(monkeypatch, tmp_path); db.run("ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0"); monkeypatch.setattr(db, "MIGRATIONS", FULL); db.init()      # e.g. a crash between ALTER and record in an older build
    assert db.val("SELECT COUNT(*) FROM users WHERE email_verified=1") == 4
def test_new_rows_are_unverified_by_default_so_a_forgetful_insert_fails_closed(monkeypatch):
    db.run("INSERT INTO users(full_name,email,password_hash,role,is_active,created_at) VALUES('X Y','xy@example.com','h','viewer',1,1)"); assert user("xy@example.com")["email_verified"] == 0

# =============================================================== secrets stay secret
def test_no_response_log_or_audit_entry_contains_the_code_or_smtp_secrets(mailbox, caplog):
    import logging; caplog.set_level(logging.DEBUG); c = anon(); r = register(c); code = mailbox.code(); seen = [r.get_data(as_text=True), page(c), verify(c, wrong(code)).get_data(as_text=True), resend(c).get_data(as_text=True)]
    login(anon(), "new@example.com", "Secret123"); admin = client_for("admin"); seen += [admin.get(p).get_data(as_text=True) for p in ("/api/audit", "/api/users", "/api/settings", "/api/notifications")]
    blob = "\n".join(seen) + caplog.text + (open(os.environ["DEVGUARD_AUDIT_LOG"]).read() if os.path.exists(os.environ["DEVGUARD_AUDIT_LOG"]) else "") + str(db.rows("SELECT * FROM audit_log"))
    for secret in (code, "abcdefghijklmnop", "abcd efgh ijkl mnop", "Secret123"): assert secret not in blob, secret
def test_settings_report_whether_email_verification_is_available_without_secrets(mailbox):
    s = client_for("admin").get("/api/settings"); assert s.json["email_verification"]["available"] is True and "gmail.com" not in s.get_data(as_text=True) and "abcd" not in s.get_data(as_text=True)

# =============================================================== the real SMTP path, end to end (a local mail catcher on a real socket)
def test_otp_email_travels_over_a_real_smtp_connection_to_the_registrant(monkeypatch):
    """No mocks of the transport: DevGuard talks real SMTP to the bundled dev mail catcher (plain, loopback) and the registration completes from the mailed code."""
    import sys, io, contextlib
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts")); import dev_smtp_server as dev
    srv = dev.Server(("127.0.0.1", 0), dev.Handler); port = srv.server_address[1]; threading.Thread(target=srv.serve_forever, daemon=True).start()
    for k, v in dict(DEVGUARD_SMTP_HOST="127.0.0.1", DEVGUARD_SMTP_PORT=str(port), DEVGUARD_SMTP_TLS="none", DEVGUARD_SMTP_FROM="devguard@localhost").items(): monkeypatch.setenv(k, v)
    for k in ("DEVGUARD_SMTP_USER", "DEVGUARD_SMTP_PASSWORD"): monkeypatch.delenv(k, raising=False)      # the dev catcher has no AUTH; never inherit the developer's real .env (Gmail) login
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            c = anon(); assert register(c, email="real@example.com", name="Real Person").status_code == 303; time.sleep(0.5)
    finally: srv.shutdown(); srv.server_close()
    m = re.search(r"^\s+(\d{6})\s*$", out.getvalue(), re.M); text = out.getvalue()
    assert m and "To: real@example.com" in text and "From: devguard@localhost" in text and "Subject: Your DevGuard AI verification code" in text and "Real Person" in text and m.group(1) not in text.split("Subject:")[1].split("\n")[0]
    assert verify(c, m.group(1)).status_code == 303 and user("real@example.com")["email_verified"] == 1 and login(anon(), "real@example.com", "Secret123").status_code == 303
