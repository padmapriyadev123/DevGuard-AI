"""Safe database migration (old databases keep their data) and the create_admin.py command."""
import pytest, os, sqlite3, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def _old_db(path):
    """A database created by the ORIGINAL (pre-authentication) version, with real data in it."""
    c = sqlite3.connect(path)
    c.executescript("""CREATE TABLE incidents(id TEXT PRIMARY KEY, fingerprint TEXT, error_type TEXT, message TEXT, file TEXT, function TEXT, endpoint TEXT, severity TEXT, status TEXT, occurrence_count INTEGER, retry_count INTEGER DEFAULT 0, created_at REAL, updated_at REAL, last_seen REAL, resolved_at REAL, verification TEXT, approved INTEGER DEFAULT 0, error_ts REAL);
    CREATE TABLE monitoring_events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, status_code INTEGER, response_ms REAL, detail TEXT);
    INSERT INTO incidents(id,fingerprint,error_type,message,status,occurrence_count,created_at,last_seen,severity) VALUES('INC-00000001','fp','KeyError','old incident','RESOLVED',3,1.0,2.0,'high');
    INSERT INTO monitoring_events(ts,kind,status_code,response_ms) VALUES(5.0,'health',200,12.5);""")
    c.commit(); c.close()
def test_migration_preserves_existing_data_and_is_idempotent(tmp_path, monkeypatch):
    p = str(tmp_path / "old.db"); _old_db(p); monkeypatch.setenv("DEVGUARD_DB", p)
    from database import db; db.init(); db.init()                                          # twice: must be harmless
    inc = db.rows("SELECT * FROM incidents"); assert len(inc) == 1 and inc[0]["message"] == "old incident" and inc[0]["occurrence_count"] == 3 and inc[0]["status"] == "RESOLVED"
    assert db.val("SELECT response_ms FROM monitoring_events") == 12.5
    tables = {r["name"] for r in db.rows("SELECT name FROM sqlite_master WHERE type='table'")}; assert {"users", "sessions", "rate_limits", "schema_migrations", "diagnoses", "proposed_fixes", "test_results", "incident_events"} <= tables
    assert [r["version"] for r in db.rows("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4, 5, 6, 7]      # v4/v5 = feature upgrade, v6 = email verification, v7 = Google identity linking (all additive)
    assert inc[0]["approval_status"] == "pending" and inc[0]["production_status"] == "not_verified" and inc[0]["escalated"] == 0 and inc[0]["traceback"] is None
    cols = {r["name"] for r in db.rows("PRAGMA table_info(users)")}; assert cols == {"id", "full_name", "email", "password_hash", "role", "is_active", "created_at", "last_login", "email_verified", "email_verified_at"}
    idx = {r["name"] for r in db.rows("PRAGMA index_list(users)")}; assert "idx_users_role_active" in idx and any(i.startswith("sqlite_autoindex") for i in idx)   # unique email index
def test_database_constraints_reject_bad_rows():
    from database import db; import pytest
    ins = lambda role, email="a@b.cc", active=1: db.run("INSERT INTO users(full_name,email,password_hash,role,is_active,created_at) VALUES('Abc',?,'h',?,?,1)", (email, role, active))
    with pytest.raises(db.DBError): ins("root")
    with pytest.raises(db.DBError): ins("viewer", active=5)
    ins("viewer"); 
    with pytest.raises(db.DBError): ins("viewer", email="A@B.CC")                           # unique, case-insensitive
def test_foreign_key_cascade_removes_sessions_with_the_user():
    from database import db; from auth import service; from helpers import make_user
    u = make_user("viewer"); service.create_session(u["id"], False, "1.1.1.1", "ua"); assert db.val("SELECT COUNT(*) FROM sessions") == 1
    db.run("DELETE FROM users WHERE id=?", (u["id"],)); assert db.val("SELECT COUNT(*) FROM sessions") == 0

def _cli(tmp_path, *args, env=None, stdin=""):
    e = {**os.environ, "DEVGUARD_DB": str(tmp_path / "cli.db"), "PYTHONPATH": ROOT}
    for k in ("DEVGUARD_ADMIN_NAME", "DEVGUARD_ADMIN_EMAIL", "DEVGUARD_ADMIN_PASSWORD"): e.pop(k, None)
    e.update(env or {}); return subprocess.run([sys.executable, os.path.join(ROOT, "create_admin.py"), *args], capture_output=True, text=True, env=e, input=stdin, timeout=60, cwd=ROOT)
def test_create_admin_via_environment_variables(tmp_path):
    r = _cli(tmp_path, env={"DEVGUARD_ADMIN_NAME": "Root Admin", "DEVGUARD_ADMIN_EMAIL": "root@example.com", "DEVGUARD_ADMIN_PASSWORD": "Str0ngPass99"}); assert r.returncode == 0, r.stdout + r.stderr
    assert "Str0ngPass99" not in r.stdout + r.stderr
    c = sqlite3.connect(tmp_path / "cli.db"); role, h = c.execute("SELECT role, password_hash FROM users WHERE email='root@example.com'").fetchone(); assert role == "admin" and h.startswith("pbkdf2:") and "Str0ngPass99" not in h
def test_create_admin_refuses_duplicates_weak_passwords_and_missing_input(tmp_path):
    env = {"DEVGUARD_ADMIN_NAME": "Root Admin", "DEVGUARD_ADMIN_EMAIL": "root@example.com", "DEVGUARD_ADMIN_PASSWORD": "Str0ngPass99"}; assert _cli(tmp_path, env=env).returncode == 0
    r = _cli(tmp_path, env=env); assert r.returncode == 1 and "already exists" in r.stdout
    assert _cli(tmp_path, env={**env, "DEVGUARD_ADMIN_EMAIL": "x@example.com", "DEVGUARD_ADMIN_PASSWORD": "weak"}).returncode == 1
    assert _cli(tmp_path, env={"DEVGUARD_ADMIN_NAME": "N N", "DEVGUARD_ADMIN_EMAIL": "n@example.com"}, stdin="").returncode == 1     # no password available: aborts, nothing hardcoded
def test_create_admin_reset_promotes_existing_account_and_ends_sessions(tmp_path):
    _cli(tmp_path, env={"DEVGUARD_ADMIN_NAME": "Root Admin", "DEVGUARD_ADMIN_EMAIL": "root@example.com", "DEVGUARD_ADMIN_PASSWORD": "Str0ngPass99"})
    c = sqlite3.connect(tmp_path / "cli.db"); c.execute("UPDATE users SET role='viewer', is_active=0 WHERE email='root@example.com'"); c.commit(); c.close()
    r = _cli(tmp_path, "--reset", env={"DEVGUARD_ADMIN_NAME": "x", "DEVGUARD_ADMIN_EMAIL": "root@example.com", "DEVGUARD_ADMIN_PASSWORD": "NewStr0ng123"}); assert r.returncode == 0, r.stdout
    c = sqlite3.connect(tmp_path / "cli.db"); assert c.execute("SELECT role, is_active FROM users").fetchone() == ("admin", 1)
def test_no_admin_credentials_are_hardcoded_or_exposed_in_frontend_code():
    for f in ("static/script.js", "static/auth.js", "templates/index.html", "templates/login.html", "templates/register.html"):
        t = open(os.path.join(ROOT, f), encoding="utf-8").read().lower(); assert "admin@" not in t and "password123" not in t and "admin123" not in t, f

def test_create_admin_never_calls_getpass_when_input_is_piped(monkeypatch):
    """Regression (found on Windows): getpass ignores stdin there and blocks on the console. Piped input must be read from stdin."""
    import io, getpass, create_admin
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: (_ for _ in ()).throw(AssertionError("getpass was called for piped input")))
    monkeypatch.setattr("sys.stdin", io.StringIO("Secret-Pass-1\r\n")); assert create_admin.ask("Password: ", secret=True) == "Secret-Pass-1"
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    with pytest.raises(SystemExit) as e: create_admin.ask("Password: ", secret=True)
    assert e.value.code == 1
