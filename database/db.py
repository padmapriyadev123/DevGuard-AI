import os, sqlite3, time
from contextlib import closing
import config
SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents(id TEXT PRIMARY KEY, fingerprint TEXT, error_type TEXT, message TEXT, file TEXT,
 function TEXT, endpoint TEXT, severity TEXT, status TEXT, occurrence_count INTEGER, retry_count INTEGER DEFAULT 0,
 created_at REAL, updated_at REAL, last_seen REAL, resolved_at REAL, verification TEXT, approved INTEGER DEFAULT 0, error_ts REAL);
CREATE TABLE IF NOT EXISTS incident_events(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT, ts REAL, event TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS diagnoses(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT, ts REAL, source TEXT,
 root_cause TEXT, solution TEXT, confidence REAL, severity TEXT);
CREATE TABLE IF NOT EXISTS proposed_fixes(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT, ts REAL, file TEXT,
 explanation TEXT, diff TEXT, old TEXT, new TEXT, keyword TEXT, endpoint TEXT);
CREATE TABLE IF NOT EXISTS test_results(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT, ts REAL, kind TEXT,
 passed INTEGER, duration REAL, output TEXT, category TEXT);
CREATE TABLE IF NOT EXISTS monitoring_events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT,
 status_code INTEGER, response_ms REAL, detail TEXT);
"""
# Versioned, additive migrations for authentication. They only ever CREATE new tables/indexes (never drop or alter the
# incident, diagnosis, test or monitoring tables), are idempotent, and are recorded in schema_migrations.
MIGRATIONS = [
 (1, "users table", """
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 full_name TEXT NOT NULL CHECK(length(full_name) BETWEEN 2 AND 80),
 email TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK(length(email) BETWEEN 3 AND 254),
 password_hash TEXT NOT NULL,
 role TEXT NOT NULL DEFAULT 'viewer' CHECK(role IN ('admin','engineer','viewer')),
 is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
 created_at REAL NOT NULL,
 last_login REAL);
CREATE INDEX IF NOT EXISTS idx_users_role_active ON users(role, is_active);
CREATE INDEX IF NOT EXISTS idx_users_created ON users(created_at);"""),
 (2, "server-side sessions", """
CREATE TABLE IF NOT EXISTS sessions(
 token_hash TEXT PRIMARY KEY,
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 created_at REAL NOT NULL,
 expires_at REAL NOT NULL,
 remember INTEGER NOT NULL DEFAULT 0,
 ip TEXT, user_agent TEXT);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);"""),
 (3, "login / registration rate limiting", """
CREATE TABLE IF NOT EXISTS rate_limits(id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, key TEXT NOT NULL, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_rate_limits ON rate_limits(scope, key, ts);"""),
]
# --- v4+: DevGuard feature upgrade (still additive: nothing is dropped or rewritten). The 4th element lists columns to add
# to existing tables; they are added only if missing, so a half-applied migration can be repeated safely.
MIGRATIONS += [
 (4, "applications registry, incident workflow columns, evidence columns", """
CREATE TABLE IF NOT EXISTS applications(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK(length(name) BETWEEN 2 AND 60),
 base_url TEXT NOT NULL, health_path TEXT NOT NULL DEFAULT '/health', metrics_path TEXT, log_path TEXT,
 is_default INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, updated_at REAL);
CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents(status);
CREATE INDEX IF NOT EXISTS idx_incidents_created ON incidents(created_at);
CREATE INDEX IF NOT EXISTS idx_events_incident ON incident_events(incident_id, id);
CREATE INDEX IF NOT EXISTS idx_monitoring_kind ON monitoring_events(kind, id);""", [
  ("incidents", "app_id", "INTEGER"), ("incidents", "assignee_id", "INTEGER"),
  ("incidents", "escalated", "INTEGER NOT NULL DEFAULT 0"), ("incidents", "escalated_at", "REAL"),
  ("incidents", "approval_status", "TEXT NOT NULL DEFAULT 'pending'"),
  ("incidents", "production_status", "TEXT NOT NULL DEFAULT 'not_verified'"), ("incidents", "production_verified_at", "REAL"),
  ("incidents", "traceback", "TEXT"), ("monitoring_events", "app_id", "INTEGER"),
  ("diagnoses", "evidence", "TEXT"), ("diagnoses", "explanation", "TEXT"), ("diagnoses", "confidence_note", "TEXT"),
  ("proposed_fixes", "source", "TEXT NOT NULL DEFAULT 'catalogue'"), ("proposed_fixes", "verified", "INTEGER NOT NULL DEFAULT 1"),
  ("test_results", "passed_count", "INTEGER"), ("test_results", "failed_count", "INTEGER"), ("test_results", "skipped_count", "INTEGER"),
  ("test_results", "tests_json", "TEXT")]),
 (5, "comments, approvals, audit log, notification log, metrics history, runtime settings", """
CREATE TABLE IF NOT EXISTS incident_comments(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL, user_id INTEGER, author TEXT NOT NULL, ts REAL NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_comments_incident ON incident_comments(incident_id, id);
CREATE TABLE IF NOT EXISTS approvals(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL, fix_id INTEGER, ts REAL NOT NULL, user_id INTEGER, reviewer TEXT NOT NULL, role TEXT,
 decision TEXT NOT NULL CHECK(decision IN ('approved','rejected','recommend_approve','recommend_reject')), note TEXT);
CREATE INDEX IF NOT EXISTS idx_approvals_incident ON approvals(incident_id, id);
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, user_id INTEGER, actor TEXT, role TEXT, action TEXT NOT NULL, target TEXT, detail TEXT, ip TEXT, status INTEGER);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
CREATE TABLE IF NOT EXISTS notifications_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, incident_id TEXT, kind TEXT NOT NULL, channel TEXT NOT NULL, status TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0, dedupe_key TEXT, detail TEXT, payload TEXT);
CREATE INDEX IF NOT EXISTS idx_notif_key ON notifications_log(dedupe_key, ts);
CREATE TABLE IF NOT EXISTS metrics_samples(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, app_id INTEGER, cpu_pct REAL, mem_pct REAL, mem_mb REAL,
 requests_total INTEGER, errors_total INTEGER, avg_latency_ms REAL, p95_latency_ms REAL, uptime_s REAL, db_ok INTEGER, pid INTEGER);
CREATE INDEX IF NOT EXISTS idx_metrics_app_ts ON metrics_samples(app_id, ts);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL, updated_by TEXT);""", []),
]
# --- v6: Gmail/SMTP OTP email verification. Every EXISTING account is marked verified by the backfill, so nobody (including the Admin)
# is locked out. The column's default is 0 (fail closed): a row inserted by code that forgets to say otherwise is NOT verified.
# OTP codes are never stored: only a keyed hash (HMAC) is, plus a hash of the browser-binding token. Rows are removed with their user.
MIGRATIONS += [
 (6, "email verification: users.email_verified and email_otps", """
CREATE TABLE IF NOT EXISTS email_otps(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 otp_hash TEXT NOT NULL, binding_hash TEXT NOT NULL,
 created_at REAL NOT NULL, expires_at REAL NOT NULL, sent_at REAL,
 attempts INTEGER NOT NULL DEFAULT 0, used_at REAL, invalidated_at REAL);
CREATE INDEX IF NOT EXISTS idx_email_otps_user ON email_otps(user_id, id);
CREATE INDEX IF NOT EXISTS idx_users_unverified ON users(created_at);""",
  [("users", "email_verified", "INTEGER NOT NULL DEFAULT 0"), ("users", "email_verified_at", "REAL")],
  "UPDATE users SET email_verified=1, email_verified_at=created_at WHERE email_verified=0"),
]
# --- v7: Google sign-in. ONE new table that links a Google identity (the stable `sub` claim) to an existing user. Nothing in `users`,
# incidents, approvals, audit or any other table is altered, so every account, role, password and record stays exactly as it was.
MIGRATIONS += [
 (7, "google identity linking: user_identities", """
CREATE TABLE IF NOT EXISTS user_identities(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 provider TEXT NOT NULL CHECK(provider IN ('google')),
 subject TEXT NOT NULL,
 email TEXT NOT NULL,
 created_at REAL NOT NULL,
 last_login_at REAL,
 UNIQUE(provider, subject),
 UNIQUE(user_id, provider));
CREATE INDEX IF NOT EXISTS idx_identities_user ON user_identities(user_id);"""),
]
class DBError(Exception): pass

def backup_dir():
    """Pre-migration backups: <project>/backups for the default database (same place as scripts/backup_db.py), otherwise next to the database file."""
    p = config.db_path(); d = os.path.dirname(os.path.abspath(p))
    return os.path.join(config.BASE, "backups") if os.path.abspath(p) == os.path.join(config.BASE, "devguard.db") else os.path.join(d, "backups")

def backup_before_migration():
    """If an EXISTING database holds data (users or incidents) and has migrations still to apply, take a verified online copy first (SQLite backup API, safe with WAL).
    Returns the backup path, or None when nothing needed backing up (new database, or already up to date). A failed backup stops the upgrade: data is never migrated without a copy."""
    path = config.db_path()
    if not os.path.exists(path) or os.path.getsize(path) == 0: return None
    src = sqlite3.connect(path)
    try:
        have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not (have & {"users", "incidents"}): return None          # nothing of value yet (also covers a brand-new empty file)
        done = {r[0] for r in src.execute("SELECT version FROM schema_migrations")} if "schema_migrations" in have else set()
        pending = [m[0] for m in MIGRATIONS if m[0] not in done]
        if not pending: return None
        d = backup_dir(); os.makedirs(d, exist_ok=True)
        dest = os.path.join(d, f"pre-migration-v{max(pending)}-" + time.strftime("%Y%m%d-%H%M%S") + ".db"); n = 1
        while os.path.exists(dest): dest = dest[:-3] + f"-{n}.db"; n += 1
        dst = sqlite3.connect(dest)
        try: src.backup(dst)
        finally: dst.close()
    finally: src.close()
    chk = sqlite3.connect(dest)
    try: ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
    finally: chk.close()
    if ok != "ok": os.remove(dest); raise DBError(f"pre-migration backup failed its integrity check ({ok}); the database was NOT migrated")
    try: os.chmod(dest, 0o600)
    except OSError: pass
    return dest

def _conn():
    c = sqlite3.connect(config.db_path(), timeout=10); c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON"); return c        # needed so deleting a user also deletes that user's sessions

def migrate(c):
    """Apply every migration that is not yet recorded. A migration is (version, name, create_sql[, columns[, after_sql]]).
    Tables are created with IF NOT EXISTS; columns are added only if missing; after_sql (for example a data backfill) runs once the
    columns exist. Column changes, after_sql and the 'applied' record are ONE transaction, so a crash can never leave a half-recorded
    migration, and re-running an unrecorded migration is safe."""
    c.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, name TEXT, applied_at REAL)")
    done = {r[0] for r in c.execute("SELECT version FROM schema_migrations")}
    for m in MIGRATIONS:
        version, name, sql = m[:3]; cols = m[3] if len(m) > 3 else []; after = m[4] if len(m) > 4 else None
        if version in done: continue
        c.executescript(sql)
        try:
            c.execute("BEGIN")
            for table, col, typ in cols:      # add each column only if it is missing (idempotent)
                if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]: c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            if after: c.execute(after)
            c.execute("INSERT INTO schema_migrations(version,name,applied_at) VALUES(?,?,strftime('%s','now'))", (version, name)); c.commit()
        except Exception: c.rollback(); raise

def init():
    os.makedirs(os.path.dirname(config.db_path()), exist_ok=True)
    backup_before_migration()
    with closing(_conn()) as c:
        c.executescript(SCHEMA); c.execute("PRAGMA journal_mode=WAL")      # WAL: readers do not block the monitor's writes
        for table, col, typ in (("incidents", "error_ts", "REAL"), ("test_results", "category", "TEXT")):   # upgrade old databases
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        c.commit(); migrate(c)

def run(sql, args=()):
    """INSERT/UPDATE with parameters (never string-formatting user data into SQL)."""
    try:
        with closing(_conn()) as c:
            cur = c.execute(sql, args); c.commit(); return cur.lastrowid
    except sqlite3.Error as e: raise DBError(str(e))

def transact(fn):
    """Run fn(connection) as ONE transaction: all writes are saved together or none are (rollback on any error)."""
    try:
        with closing(_conn()) as c:
            try:
                c.execute("BEGIN IMMEDIATE")       # take the write lock now, so check-then-write cannot interleave
                result = fn(c); c.commit(); return result
            except BaseException: c.rollback(); raise
    except sqlite3.Error as e: raise DBError(str(e))

def run_count(sql, args=()):
    """Like run() but returns how many rows changed (used for atomic compare-and-set updates)."""
    try:
        with closing(_conn()) as c:
            cur = c.execute(sql, args); c.commit(); return cur.rowcount
    except sqlite3.Error as e: raise DBError(str(e))

def rows(sql, args=()):
    try:
        with closing(_conn()) as c: return [dict(r) for r in c.execute(sql, args).fetchall()]
    except sqlite3.Error as e: raise DBError(str(e))

def val(sql, args=()):
    r = rows(sql, args); return list(r[0].values())[0] if r else None
