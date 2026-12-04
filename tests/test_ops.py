"""Backup / restore and production entry point."""
import os, sqlite3, subprocess, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import backup_db, restore_db
from database import db
from incidents import manager

REC = dict(error_type="KeyError", message="x", file="a.py", function="f", endpoint="/x")
def test_backup_is_consistent_rotated_and_private(tmp_path):
    iid, _ = manager.report(REC); paths = []; d = str(tmp_path / "bk")
    for _ in range(4): paths.append(backup_db.backup(d, keep=2)[0])          # all four land in the same second: names collide, age decides
    left = sorted(os.listdir(d)); assert len(left) == 2 and {os.path.basename(p) for p in paths[-2:]} == set(left)            # rotation keeps the NEWEST two
    if os.name == "posix": assert oct(os.stat(paths[-1]).st_mode)[-3:] == "600"      # owner-only; Windows has no POSIX modes (the file inherits its folder's ACL: keep backups in a protected folder)
    c = sqlite3.connect(paths[-1]); assert c.execute("SELECT id FROM incidents").fetchone()[0] == iid and c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"; c.close()
def test_restore_brings_back_deleted_data_and_keeps_the_old_file(tmp_path):
    iid, _ = manager.report(REC); b, _ = backup_db.backup(str(tmp_path / "b"))
    db.run("DELETE FROM incidents"); assert db.val("SELECT COUNT(*) FROM incidents") == 0
    import config; saved = restore_db.restore(b); assert saved and os.path.exists(saved) and config.db_path() == os.environ["DEVGUARD_DB"]
    assert db.val("SELECT COUNT(*) FROM incidents") == 1 and manager.get(iid)
def test_restore_refuses_bad_files(tmp_path):
    junk = tmp_path / "junk.db"; junk.write_bytes(b"not a database at all" * 50)
    other = tmp_path / "other.db"; c = sqlite3.connect(other); c.execute("CREATE TABLE t(x)"); c.commit(); c.close()
    for bad in (str(junk), str(other), str(tmp_path / "missing.db")):
        with pytest.raises((SystemExit, sqlite3.DatabaseError)): restore_db.restore(bad)
    assert db.val("SELECT COUNT(*) FROM users") == 0 and db.val("SELECT COUNT(*) FROM schema_migrations") == len(db.MIGRATIONS)        # current database untouched
def test_serve_module_imports_and_uses_waitress():
    out = subprocess.run([sys.executable, "-c", "import serve, waitress; print(callable(waitress.serve))"], capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(__file__)), env={**os.environ, "DEVGUARD_ENV": "development"})
    assert out.stdout.strip().splitlines()[-1] == "True", out.stderr[-300:]
