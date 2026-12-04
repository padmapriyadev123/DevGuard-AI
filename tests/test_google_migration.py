"""Database safety for the Google upgrade: additive migration v7, backup first, nothing lost, safe to rerun."""
import glob, os, sqlite3, time
import pytest
from database import db
import config

THREE = [("Padmapriya Admin", "padmapriyakv01@gmail.com", "admin"), ("Padmapriya Engineer", "padmapriya1ga23is099@gmail.com", "engineer"), ("Priya Viewer", "priyapriya97967@gmail.com", "viewer")]
def build_v6(monkeypatch, tmp_path):
    """A database exactly as the previous release (schema v6) leaves it, holding the three real-looking accounts and project data.
    (A new file: the autouse fixture's database is already fully migrated.)"""
    monkeypatch.setenv("DEVGUARD_DB", str(tmp_path / "legacy" / "devguard.db"))
    full = list(db.MIGRATIONS); monkeypatch.setattr(db, "MIGRATIONS", [m for m in full if m[0] <= 6]); db.init(); monkeypatch.setattr(db, "MIGRATIONS", full)
    now = time.time(); c = sqlite3.connect(config.db_path())
    for n, e, r in THREE: c.execute("INSERT INTO users(full_name,email,password_hash,role,is_active,created_at,email_verified,email_verified_at,last_login) VALUES(?,?,?,?,1,?,1,?,?)", (n, e, "pbkdf2:sha256:600000$salt$" + e, r, now, now, now))
    c.execute("INSERT INTO sessions(token_hash,user_id,created_at,expires_at,remember) VALUES('h1',1,?,?,0)", (now, now + 3600))
    c.execute("INSERT INTO incidents(id,error_type,message,status,occurrence_count,created_at) VALUES('INC-00000001','ZeroDivisionError','division by zero','RESOLVED',3,?)", (now,))
    c.execute("INSERT INTO diagnoses(incident_id,ts,source,root_cause) VALUES('INC-00000001',?,'ai','empty list')", (now,))
    c.execute("INSERT INTO approvals(incident_id,ts,user_id,reviewer,role,decision) VALUES('INC-00000001',?,1,'Padmapriya Admin','admin','approved')", (now,))
    c.execute("INSERT INTO audit_log(ts,user_id,actor,role,action) VALUES(?,1,'padmapriyakv01@gmail.com','admin','auth.login')", (now,))
    c.execute("INSERT INTO incident_comments(incident_id,user_id,author,ts,body) VALUES('INC-00000001',2,'Padmapriya Engineer',?,'checked the logs')", (now,)); c.commit(); c.close()
def snapshot():
    c = sqlite3.connect(config.db_path()); c.row_factory = sqlite3.Row
    try: return {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in ("users", "sessions", "incidents", "diagnoses", "approvals", "audit_log", "incident_comments")}
    finally: c.close()
def backups(): return sorted(glob.glob(os.path.join(db.backup_dir(), "pre-migration-*.db")))

def test_upgrade_adds_the_identity_table_and_changes_nothing_else(monkeypatch, tmp_path):
    build_v6(monkeypatch, tmp_path); before = snapshot(); db.init(); after = snapshot()
    assert after == before                                                       # every user, role, password hash, session, incident, approval, audit and comment row is byte-identical
    assert db.val("SELECT COUNT(*) FROM user_identities") == 0 and db.val("SELECT MAX(version) FROM schema_migrations") == 7
    assert [r["name"] for r in db.rows("PRAGMA table_info(users)")] == ["id", "full_name", "email", "password_hash", "role", "is_active", "created_at", "last_login", "email_verified", "email_verified_at"]   # users: no new column
def test_the_three_accounts_and_their_roles_survive_the_upgrade(monkeypatch, tmp_path):
    build_v6(monkeypatch, tmp_path); db.init()
    assert [(r["email"], r["role"]) for r in db.rows("SELECT email, role FROM users ORDER BY id")] == [(e, r) for _, e, r in THREE]
def test_a_verified_backup_is_taken_before_migrating_and_holds_the_old_data(monkeypatch, tmp_path):
    build_v6(monkeypatch, tmp_path); before = snapshot(); db.init(); b = backups(); assert len(b) == 1 and "v7" in b[0]
    c = sqlite3.connect(b[0]); try_tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "user_identities" not in try_tables                                   # it is the PRE-migration copy
    assert [tuple(r) for r in c.execute("SELECT * FROM users ORDER BY id")] == before["users"] and c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"; c.close()
def test_rerunning_is_a_safe_noop_and_makes_no_second_backup(monkeypatch, tmp_path):
    build_v6(monkeypatch, tmp_path); db.init(); snap = snapshot(); db.init(); db.init()
    assert snapshot() == snap and len(backups()) == 1 and db.val("SELECT COUNT(*) FROM schema_migrations WHERE version=7") == 1
def test_a_fresh_database_needs_no_backup(): assert backups() == []        # the autouse fixture already created a brand-new database
def test_an_old_database_with_only_incident_data_is_backed_up_too(monkeypatch, tmp_path):
    path = str(tmp_path / "old" / "old.db"); os.makedirs(os.path.dirname(path)); monkeypatch.setenv("DEVGUARD_DB", path); c = sqlite3.connect(path); c.executescript(db.SCHEMA); c.execute("INSERT INTO incidents(id,error_type,message,status,occurrence_count,created_at) VALUES('INC-0000000A','E','m','RESOLVED',1,1)"); c.commit(); c.close()
    db.init(); assert len(backups()) == 1 and db.val("SELECT COUNT(*) FROM incidents") == 1
def test_if_the_backup_cannot_be_made_the_database_is_not_migrated(monkeypatch, tmp_path):
    build_v6(monkeypatch, tmp_path); before = snapshot()
    blocker = tmp_path / "not_a_folder"; blocker.write_text("a regular file")
    bad_dir = str(blocker / "backups")        # a directory UNDER A FILE can never be created: deterministic on Windows, Linux and macOS, whatever the user's privileges
    monkeypatch.setattr(db, "backup_dir", lambda: bad_dir)
    with pytest.raises(OSError): db.init()
    c = sqlite3.connect(config.db_path())
    try:
        assert c.execute("SELECT COUNT(*) FROM schema_migrations WHERE version=7").fetchone()[0] == 0          # schema version 7 was NOT applied
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='user_identities'").fetchone()           # and its table was NOT created
    finally: c.close()
    assert snapshot() == before and blocker.read_text() == "a regular file" and glob.glob(str(tmp_path / "**" / "pre-migration-*.db"), recursive=True) == []   # data untouched, no partial backup left behind
def test_after_a_failed_backup_the_upgrade_succeeds_once_backups_work(monkeypatch, tmp_path):
    build_v6(monkeypatch, tmp_path); before = snapshot(); blocker = tmp_path / "not_a_folder"; blocker.write_text("x"); good = db.backup_dir()
    monkeypatch.setattr(db, "backup_dir", lambda: str(blocker / "backups"))
    with pytest.raises(OSError): db.init()
    monkeypatch.setattr(db, "backup_dir", lambda: good); db.init()                                              # retry with a working backup location
    assert len(backups()) == 1 and db.val("SELECT COUNT(*) FROM schema_migrations WHERE version=7") == 1 and db.val("SELECT COUNT(*) FROM sqlite_master WHERE name='user_identities'") == 1
    assert {t: rows for t, rows in snapshot().items() if t != "audit_log"} == {t: rows for t, rows in before.items() if t != "audit_log"}
def test_a_failing_migration_rolls_back_and_the_backup_remains(monkeypatch, tmp_path):
    build_v6(monkeypatch, tmp_path); before = snapshot(); real = db.MIGRATIONS; bad = real[:-1] + [(7, "broken", "CREATE TABLE IF NOT EXISTS user_identities(id INTEGER PRIMARY KEY);", [("users", "x", "INTEGER")], "SELECT * FROM table_that_does_not_exist")]
    monkeypatch.setattr(db, "MIGRATIONS", bad)
    with pytest.raises(sqlite3.Error): db.init()
    assert backups() and snapshot() == before and db.val("SELECT COUNT(*) FROM schema_migrations WHERE version=7") == 0
def test_identity_rules_are_enforced_by_the_database_itself():
    from helpers import make_user; u = make_user("viewer", email="c@example.com"); v = make_user("viewer", email="d@example.com")
    db.run("INSERT INTO user_identities(user_id,provider,subject,email,created_at) VALUES(?,?,?,?,1)", (u["id"], "google", "s", "c@example.com"))
    for uid, sub in ((v["id"], "s"), (u["id"], "other")):            # same Google account on two users / two Google accounts on one user
        with pytest.raises(db.DBError): db.run("INSERT INTO user_identities(user_id,provider,subject,email,created_at) VALUES(?,?,?,?,1)", (uid, "google", sub, "x@y.com"))
    with pytest.raises(db.DBError): db.run("INSERT INTO user_identities(user_id,provider,subject,email,created_at) VALUES(?,?,?,?,1)", (v["id"], "github", "z", "x@y.com"))
def test_existing_password_login_works_on_an_upgraded_database(monkeypatch, tmp_path):
    from auth import service; monkeypatch.setattr(service, "PBKDF2_ITERATIONS", 1000); build_v6(monkeypatch, tmp_path)
    c = sqlite3.connect(config.db_path()); c.execute("UPDATE users SET password_hash=? WHERE email=?", (service.hash_password("Passw0rd-test"), THREE[0][1])); c.commit(); c.close(); db.init()
    from helpers import flask_app, login; cl = flask_app().test_client(); assert login(cl, THREE[0][1]).status_code == 303 and cl.get("/api/me").json["user"]["role"] == "admin"
