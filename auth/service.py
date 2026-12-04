"""Authentication logic: validation, password hashing, users, server-side sessions and rate limiting.
All SQL uses bound parameters. Nothing here knows about Flask, so it is easy to test."""
import hashlib, re, secrets, sqlite3, time
from werkzeug.security import check_password_hash, generate_password_hash
import config
from database import db
from auth.permissions import ROLES

PBKDF2_ITERATIONS = 600_000          # OWASP-recommended work factor for PBKDF2-HMAC-SHA256 (tests lower it for speed)
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
PUBLIC_COLS = "id, full_name, email, role, is_active, created_at, last_login, email_verified"   # password_hash is NEVER selected for output

class AuthError(Exception):
    status = 400
    def __init__(self, message, fields=None): super().__init__(message); self.message = message; self.fields = fields or {}
class ValidationError(AuthError): status = 400
class InvalidCredentials(AuthError): status = 401
class ForbiddenError(AuthError): status = 403
class NotFoundError(AuthError): status = 404
class ConflictError(AuthError): status = 409
class EmailNotVerified(AuthError):
    """Correct password, but the email address has not been verified yet (so no session is created)."""
    status = 403
    def __init__(self, uid): super().__init__("Please verify your email address before signing in."); self.uid = uid
class RateLimited(AuthError):
    status = 429
    def __init__(self, message, retry_after): super().__init__(message); self.retry_after = retry_after

# ---------- validation ----------
def clean_name(v):
    if not isinstance(v, str): raise ValidationError("Enter your full name.")
    s = " ".join(v.split())
    if len(s) < 2 or len(s) > 80: raise ValidationError("Full name must be 2 to 80 characters.")
    if any(ord(ch) < 32 for ch in s) or "<" in s or ">" in s: raise ValidationError("Full name contains characters that are not allowed.")
    return s
def clean_email(v):
    if not isinstance(v, str): raise ValidationError("Enter a valid email address.")
    s = v.strip().lower()
    if len(s) > 254 or not EMAIL_RE.match(s): raise ValidationError("Enter a valid email address.")
    return s
def check_password_rules(pw, email=None):
    if not isinstance(pw, str) or not pw: raise ValidationError("Enter a password.")
    if len(pw) < 8: raise ValidationError("Password must be at least 8 characters.")
    if len(pw) > 128: raise ValidationError("Password must be at most 128 characters.")
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw): raise ValidationError("Password must contain at least one letter and one number.")
    if email and pw.strip().lower() == email.strip().lower(): raise ValidationError("Password must not be the same as the email address.")
    return pw
def clean_role(v):
    if not isinstance(v, str) or v not in ROLES: raise ValidationError("Role must be one of: " + ", ".join(ROLES) + ".")
    return v
def _collect(**checks):
    """Run several validators and report every problem at once as {field: message}."""
    out, vals = {}, {}
    for field, fn in checks.items():
        try: vals[field] = fn()
        except ValidationError as e: out[field] = e.message
    if out: raise ValidationError("Please correct the highlighted fields.", out)
    return vals

# ---------- passwords ----------
def hash_password(pw): return generate_password_hash(pw, method=f"pbkdf2:sha256:{PBKDF2_ITERATIONS}")
_dummy = {}
def _dummy_hash():
    if "h" not in _dummy: _dummy["h"] = hash_password(secrets.token_hex(8))
    return _dummy["h"]

# ---------- users ----------
def public(row):
    if not row: return None
    d = {k: row[k] for k in ("id", "full_name", "email", "role", "created_at", "last_login")}; d["is_active"] = bool(row["is_active"])
    d["email_verified"] = bool(row["email_verified"]); return d
def get_user(uid):
    r = db.rows(f"SELECT {PUBLIC_COLS} FROM users WHERE id=?", (uid,)); return public(r[0]) if r else None
def get_by_email(email):
    r = db.rows("SELECT * FROM users WHERE email=?", (email,)); return r[0] if r else None
def count_active_admins(): return db.val("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1")
def _like(s): return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
def list_users(q="", role="", status=""):
    sql, args = f"SELECT {PUBLIC_COLS} FROM users WHERE 1=1", []
    q = (q or "").strip()[:100]
    if q:
        if q.isdigit(): sql += " AND (id=? OR full_name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\')"; args += [int(q), f"%{_like(q)}%", f"%{_like(q)}%"]
        else: sql += " AND (full_name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\')"; args += [f"%{_like(q)}%"] * 2
    if role:
        if role not in ROLES: raise ValidationError("Unknown role filter.")
        sql += " AND role=?"; args.append(role)
    if status:
        if status not in ("active", "inactive"): raise ValidationError("Unknown status filter.")
        sql += " AND is_active=?"; args.append(1 if status == "active" else 0)
    return [public(r) for r in db.rows(sql + " ORDER BY id", tuple(args))]

def _insert_user(name, email, pw_hash, role, active, verified=True):
    now = time.time()
    def tx(c):
        try:
            cur = c.execute("INSERT INTO users(full_name,email,password_hash,role,is_active,created_at,email_verified,email_verified_at) VALUES(?,?,?,?,?,?,?,?)",
                            (name, email, pw_hash, role, 1 if active else 0, now, 1 if verified else 0, now if verified else None))
        except sqlite3.IntegrityError: raise ConflictError("An account with this email address already exists.", {"email": "This email address is already registered."})
        return cur.lastrowid
    return get_user(db.transact(tx))
def create_user(name, email, password, role="viewer", active=True):
    """Account created by an administrator (or create_admin.py): the administrator vouches for it, so it is verified and keeps its role."""
    v = _collect(full_name=lambda: clean_name(name), email=lambda: clean_email(email), role=lambda: clean_role(role))
    check_password_rules(password, v["email"])
    return _insert_user(v["full_name"], v["email"], hash_password(password), v["role"], bool(active), verified=True)
PENDING_TTL = 24 * 3600          # an unverified self-registration is deleted after a day, so nobody can hold someone else's address hostage
def purge_stale_pending():
    """Delete self-registered accounts that never verified their email (and, through the foreign key, their OTP rows). Returns how many."""
    n = db.run_count("DELETE FROM users WHERE email_verified=0 AND role='viewer' AND created_at<?", (time.time() - PENDING_TTL,))
    db.run("DELETE FROM email_otps WHERE created_at<?", (time.time() - 86400,)); return n
def register(name, email, password, confirm, ip):
    """Public self-registration. The role is ALWAYS viewer (there is deliberately no role parameter) and the account starts UNVERIFIED.
    Returns {mode, uid, email, name} where mode is 'new', 'pending' (the same address had an unverified registration: its details are
    replaced, so the person who really owns the mailbox wins) or 'exists' (a verified account already has this address: NOTHING is changed
    and the caller must answer exactly as for a new registration, so the response never reveals whether an address is registered)."""
    _rate_check("register", ip, 10, 3600, "Too many registrations from this address. Try again later."); _rate_hit("register", ip)
    v = _collect(full_name=lambda: clean_name(name), email=lambda: clean_email(email), password=lambda: check_password_rules(password, email if isinstance(email, str) else None),
                 confirm_password=lambda: (_ for _ in ()).throw(ValidationError("Passwords do not match.")) if password != confirm else confirm)
    pw_hash = hash_password(password)           # always computed, so the work done does not depend on whether the address exists
    purge_stale_pending(); now = time.time()
    def tx(c):
        row = c.execute("SELECT id, role, is_active, email_verified FROM users WHERE email=?", (v["email"],)).fetchone()
        if row is None:
            return "new", c.execute("INSERT INTO users(full_name,email,password_hash,role,is_active,created_at,email_verified) VALUES(?,?,?,?,?,?,0)", (v["full_name"], v["email"], pw_hash, "viewer", 1, now)).lastrowid
        if not row["email_verified"] and row["role"] == "viewer" and row["is_active"]:
            c.execute("UPDATE users SET full_name=?, password_hash=?, created_at=? WHERE id=?", (v["full_name"], pw_hash, now, row["id"]))
            c.execute("UPDATE email_otps SET invalidated_at=? WHERE user_id=? AND used_at IS NULL AND invalidated_at IS NULL", (now, row["id"]))     # old codes die with the old credentials
            return "pending", row["id"]
        return "exists", row["id"]
    mode, uid = db.transact(tx)
    return dict(mode=mode, uid=uid, email=v["email"], name=v["full_name"])

def _guard_last_admin(c, u, new_role, new_active):
    if u["role"] == "admin" and u["is_active"] and not (new_role == "admin" and new_active):
        if c.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1 AND id!=?", (u["id"],)).fetchone()[0] == 0:
            raise ConflictError("This is the last active administrator. Create or activate another administrator first.")
def update_user(uid, actor_id, data):
    ch = {}
    if "full_name" in data: ch["full_name"] = clean_name(data["full_name"])
    if "email" in data: ch["email"] = clean_email(data["email"])
    if "role" in data: ch["role"] = clean_role(data["role"])
    if "is_active" in data:
        if not isinstance(data["is_active"], (bool, int)) or data["is_active"] not in (0, 1, True, False): raise ValidationError("is_active must be true or false.")
        ch["is_active"] = 1 if data["is_active"] else 0
    if data.get("password") not in (None, ""):
        check_password_rules(data["password"], ch.get("email")); ch["password_hash"] = hash_password(data["password"])
    if not ch: raise ValidationError("Nothing to update.")
    def tx(c):
        u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u: raise NotFoundError("User not found.")
        role, active = ch.get("role", u["role"]), ch.get("is_active", u["is_active"])
        if uid == actor_id and (role != u["role"] or active != u["is_active"]): raise ConflictError("You cannot change your own role or deactivate your own account. Ask another administrator.")
        _guard_last_admin(c, u, role, active)
        cols = list(ch)
        try: c.execute("UPDATE users SET " + ",".join(f"{k}=?" for k in cols) + " WHERE id=?", [ch[k] for k in cols] + [uid])
        except sqlite3.IntegrityError: raise ConflictError("An account with this email address already exists.", {"email": "This email address is already registered."})
        if not active or "password_hash" in ch or role != u["role"]: c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))   # force a fresh login
    db.transact(tx); return get_user(uid)
def delete_user(uid, actor_id):
    def tx(c):
        u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u: raise NotFoundError("User not found.")
        if uid == actor_id: raise ConflictError("You cannot delete your own account. Ask another administrator.")
        _guard_last_admin(c, u, None, 0)
        c.execute("DELETE FROM sessions WHERE user_id=?", (uid,)); c.execute("DELETE FROM email_otps WHERE user_id=?", (uid,)); c.execute("DELETE FROM users WHERE id=?", (uid,))
    db.transact(tx)
def update_own_name(uid, name):
    n = clean_name(name); db.run("UPDATE users SET full_name=? WHERE id=?", (n, uid)); return get_user(uid)
def change_own_password(uid, current, new, confirm, keep_token):
    _rate_check("pwchange", str(uid), 5, 900, "Too many attempts. Try again in a few minutes.")
    row = db.rows("SELECT * FROM users WHERE id=?", (uid,))[0]
    if not isinstance(current, str) or not check_password_hash(row["password_hash"], current):
        _rate_hit("pwchange", str(uid)); raise ValidationError("Please correct the highlighted fields.", {"current_password": "Current password is incorrect."})
    fields = {}
    try: check_password_rules(new, row["email"])
    except ValidationError as e: fields["new_password"] = e.message
    if new != confirm: fields["confirm_password"] = "Passwords do not match."
    if not fields and check_password_hash(row["password_hash"], new): fields["new_password"] = "New password must be different from the current one."
    if fields: raise ValidationError("Please correct the highlighted fields.", fields)
    db.run("UPDATE users SET password_hash=? WHERE id=?", (hash_password(new), uid)); end_user_sessions(uid, keep_token); _rate_clear("pwchange", str(uid))
def reset_account(email, password, name=None, role="admin"):
    """Used by create_admin.py --reset: set a password, role and active flag for an existing account."""
    email = clean_email(email); check_password_rules(password, email)
    def tx(c):
        n = c.execute("UPDATE users SET password_hash=?, role=?, is_active=1, email_verified=1, email_verified_at=COALESCE(email_verified_at, strftime('%s','now'))" + (", full_name=?" if name else "") + " WHERE email=?", [hash_password(password), role] + ([clean_name(name)] if name else []) + [email]).rowcount
        if not n: raise NotFoundError("User not found.")
        c.execute("DELETE FROM sessions WHERE user_id=(SELECT id FROM users WHERE email=?)", (email,))
    db.transact(tx)

# ---------- rate limiting (stored in SQLite, so it survives restarts) ----------
def _rate_wait(scope, key, limit, window):
    r = db.rows("SELECT COUNT(*) AS n, MIN(ts) AS first FROM rate_limits WHERE scope=? AND key=? AND ts>?", (scope, key, time.time() - window))[0]
    return int(r["first"] + window - time.time()) + 1 if r["n"] >= limit else 0
def _rate_check(scope, key, limit, window, msg):
    w = _rate_wait(scope, key, limit, window)
    if w: raise RateLimited(msg, w)
def _rate_hit(scope, key):
    now = time.time(); db.run("INSERT INTO rate_limits(scope,key,ts) VALUES(?,?,?)", (scope, key, now))
    if secrets.randbelow(20) == 0: db.run("DELETE FROM rate_limits WHERE ts<?", (now - 86400,))
def _rate_clear(scope, key): db.run("DELETE FROM rate_limits WHERE scope=? AND key=?", (scope, key))

def authenticate(email, password, ip):
    """Returns the public user dict, or raises InvalidCredentials / ForbiddenError / RateLimited."""
    if not isinstance(email, str) or not isinstance(password, str) or not email.strip() or not password:
        raise ValidationError("Enter your email address and password.", {k: "Required." for k, v in (("email", email), ("password", password)) if not v})
    e = email.strip().lower()[:254]; lim, win = config.login_max_attempts(), int(config.login_lockout_minutes() * 60); k = f"{e}|{ip}"
    wait = max(_rate_wait("login", k, lim, win), _rate_wait("login_ip", ip, lim * 6, win))
    if wait: raise RateLimited(f"Too many failed sign-in attempts. Try again in {max(1, (wait + 59) // 60)} minute(s).", wait)
    row = get_by_email(e)
    ok = check_password_hash(row["password_hash"] if row else _dummy_hash(), password) and row is not None     # same work whether or not the email exists
    if not ok: _rate_hit("login", k); _rate_hit("login_ip", ip); raise InvalidCredentials("Invalid email or password.")
    if not row["is_active"]: raise ForbiddenError("This account has been deactivated. Contact an administrator.")
    if not row["email_verified"]: _rate_clear("login", k); raise EmailNotVerified(row["id"])     # right password, unverified address: no session, no last_login
    _rate_clear("login", k); db.run("UPDATE users SET last_login=? WHERE id=?", (time.time(), row["id"]))
    return get_user(row["id"])

# ---------- server-side sessions: only a hash of the random token is stored ----------
def _h(token): return hashlib.sha256(token.encode()).hexdigest()
def create_session(uid, remember, ip, ua):
    now = time.time(); ttl = config.remember_days() * 86400 if remember else config.session_hours() * 3600; tok = secrets.token_urlsafe(32)
    db.run("INSERT INTO sessions(token_hash,user_id,created_at,expires_at,remember,ip,user_agent) VALUES(?,?,?,?,?,?,?)", (_h(tok), uid, now, now + ttl, 1 if remember else 0, ip, (ua or "")[:200]))
    db.run("DELETE FROM sessions WHERE expires_at<?", (now,)); return tok
def session_user(token):
    """The user for a valid, unexpired session whose account is still active; otherwise None."""
    r = db.rows("SELECT s.expires_at, u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?", (_h(token),))
    if not r: return None
    if r[0]["expires_at"] <= time.time(): end_session(token); return None
    return public(r[0]) if r[0]["is_active"] else None
def end_session(token): db.run("DELETE FROM sessions WHERE token_hash=?", (_h(token),))
def end_user_sessions(uid, keep_token=None):
    if keep_token: db.run("DELETE FROM sessions WHERE user_id=? AND token_hash!=?", (uid, _h(keep_token)))
    else: db.run("DELETE FROM sessions WHERE user_id=?", (uid,))

# ---------- Google sign-in: account linking ----------
class GoogleRejected(AuthError):
    """Google sign-in was refused. `code` is a fixed key (never text from Google or from the URL) that the login page maps to a safe message."""
    def __init__(self, code, status=403): super().__init__(code); self.code = code; self.status = status
def _google_name(info, email):
    raw = info.get("name") if isinstance(info.get("name"), str) else ""
    try: return clean_name(raw)
    except ValidationError: pass
    local = re.sub(r"[<>\x00-\x1f]", "", email.split("@")[0]).strip()[:80]
    return local if len(local) >= 2 else "Google User"
def google_sign_in(info, ip):
    """Turn VERIFIED Google claims (already signature-, issuer-, audience-, nonce- and expiry-checked by Authlib) into a DevGuard user.
    Returns (public user dict, mode) with mode 'login' | 'linked' | 'registered'. Rules, all enforced here and covered by tests:
      * the Google email must be present AND email_verified must be true, otherwise nothing happens;
      * a Google identity (the stable `sub`) that is already linked always signs in to ITS user, whatever the email is now;
      * otherwise an existing account with the same email gets the identity linked: its ROLE, name, password and data are never changed;
      * an account that already has a DIFFERENT Google identity is never re-linked (a recycled address must not inherit it);
      * a deactivated account can never sign in this way, and is not linked;
      * a pending (unverified self-registration) account that Google proves the owner of is verified and its password is replaced by an
        unusable one, so whoever started that registration cannot keep a password to an account they never owned;
      * no account for that email: a NEW Viewer is created (verified, unusable password). Google can never create or promote an Admin or Engineer."""
    _rate_check("google_login", ip, 30, 900, "Too many sign-in attempts. Try again in a few minutes."); _rate_hit("google_login", ip)
    if not isinstance(info, dict): raise GoogleRejected("failed")
    sub, ev = info.get("sub"), info.get("email_verified")
    if not isinstance(sub, str) or not sub.strip() or len(sub) > 255: raise GoogleRejected("failed")
    if not (ev is True or (isinstance(ev, str) and ev.strip().lower() == "true")): raise GoogleRejected("unverified")      # Google did not verify this address
    try: email = clean_email(info.get("email"))
    except ValidationError: raise GoogleRejected("unverified")
    name, now = _google_name(info, email), time.time()
    unusable = hash_password(secrets.token_urlsafe(48))          # random: nobody knows it, so password login to a Google-created account is impossible
    def tx(c):
        ident = c.execute("SELECT id, user_id FROM user_identities WHERE provider='google' AND subject=?", (sub,)).fetchone()
        if ident:
            row, mode = c.execute("SELECT * FROM users WHERE id=?", (ident["user_id"],)).fetchone(), "login"
        else:
            row = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if row is None:
                uid = c.execute("INSERT INTO users(full_name,email,password_hash,role,is_active,created_at,email_verified,email_verified_at,last_login) VALUES(?,?,?,?,?,?,1,?,?)",
                                (name, email, unusable, "viewer", 1, now, now, now)).lastrowid
                c.execute("INSERT INTO user_identities(user_id,provider,subject,email,created_at,last_login_at) VALUES(?,?,?,?,?,?)", (uid, "google", sub, email, now, now))
                return uid, "registered"
            if not row["is_active"]: raise GoogleRejected("inactive")
            if c.execute("SELECT 1 FROM user_identities WHERE user_id=? AND provider='google'", (row["id"],)).fetchone(): raise GoogleRejected("failed")
            c.execute("INSERT INTO user_identities(user_id,provider,subject,email,created_at,last_login_at) VALUES(?,?,?,?,?,?)", (row["id"], "google", sub, email, now, now))
            if not row["email_verified"]:
                c.execute("UPDATE users SET email_verified=1, email_verified_at=?, password_hash=? WHERE id=?", (now, unusable, row["id"]))
                c.execute("UPDATE email_otps SET invalidated_at=? WHERE user_id=? AND used_at IS NULL AND invalidated_at IS NULL", (now, row["id"]))
            mode = "linked"
        if row is None: raise GoogleRejected("failed")
        if not row["is_active"]: raise GoogleRejected("inactive")
        c.execute("UPDATE user_identities SET last_login_at=?, email=? WHERE provider='google' AND subject=?", (now, email, sub))
        c.execute("UPDATE users SET last_login=? WHERE id=?", (now, row["id"]))
        return row["id"], mode
    try: uid, mode = db.transact(tx)
    except db.DBError: raise GoogleRejected("failed")      # includes losing a race against a simultaneous first sign-in (unique email / identity): refuse cleanly, the retry then finds the account
    return get_user(uid), mode
def google_linked(uid): return bool(db.val("SELECT COUNT(*) FROM user_identities WHERE user_id=? AND provider='google'", (uid,)))
