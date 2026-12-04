"""Restore a DevGuard database from a backup made by backup_db.py.
Usage:  python scripts/restore_db.py BACKUP.db [--yes]      STOP DevGuard first.
The backup is integrity-checked, the current database is saved aside as <name>.before-restore-<time>, then replaced."""
import argparse, os, shutil, sqlite3, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

def restore(backup, target=None):
    target = target or config.db_path()
    if not os.path.isfile(backup): raise SystemExit(f"backup not found: {backup}")
    c = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    try:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok": raise SystemExit("the backup file is damaged; nothing was changed")
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally: c.close()
    if not {"incidents", "users", "schema_migrations"} <= tables: raise SystemExit("this does not look like a DevGuard database; nothing was changed")
    saved = None
    if os.path.exists(target): saved = f"{target}.before-restore-{time.strftime('%Y%m%d-%H%M%S')}"; shutil.copy2(target, saved)
    for ext in ("-wal", "-shm"):
        if os.path.exists(target + ext): os.remove(target + ext)          # stale WAL files from the old database must not be replayed onto the restored one
    shutil.copy2(backup, target); os.chmod(target, 0o600); return saved
if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0]); ap.add_argument("backup"); ap.add_argument("--yes", action="store_true", help="do not ask for confirmation"); a = ap.parse_args()
    if not a.yes and input(f"Replace {config.db_path()} with {a.backup}? DevGuard must be stopped. Type 'yes': ").strip().lower() != "yes": raise SystemExit("cancelled")
    saved = restore(a.backup); print("restored." + (f" Previous database kept at {saved}" if saved else "")); print("Start DevGuard again; migrations run automatically if the backup is older.")
