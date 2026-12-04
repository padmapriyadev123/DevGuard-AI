"""Consistent online backup of the DevGuard SQLite database (safe while the app is running), with rotation and verification.
Usage:  python scripts/backup_db.py [--dir backups] [--keep 14]
Uses SQLite's backup API (a plain file copy of a live WAL database can be corrupt). Each backup is integrity-checked before it is kept."""
import argparse, os, sqlite3, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

def backup(dest_dir, keep=14, source=None):
    source = source or config.db_path()
    if not os.path.exists(source): raise SystemExit(f"database not found: {source}")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, "devguard-" + time.strftime("%Y%m%d-%H%M%S") + ".db"); n = 1
    while os.path.exists(dest): dest = dest[:-3] + f"-{n}.db"; n += 1
    src = sqlite3.connect(source); dst = sqlite3.connect(dest)
    try: src.backup(dst)
    finally: dst.close(); src.close()
    chk = sqlite3.connect(dest)
    try: result = chk.execute("PRAGMA integrity_check").fetchone()[0]
    finally: chk.close()
    if result != "ok": os.remove(dest); raise SystemExit(f"backup failed its integrity check ({result}); it was deleted")
    os.chmod(dest, 0o600)                                    # contains password hashes: owner-only on Linux/macOS. Windows ignores this: store backups in a folder only admins can read
    mine = sorted((f for f in os.listdir(dest_dir) if f.startswith("devguard-") and f.endswith(".db")), key=lambda f: (os.stat(os.path.join(dest_dir, f)).st_mtime_ns, f))   # by age, not by name
    old = mine[:-keep] if keep > 0 else []
    for f in old: os.remove(os.path.join(dest_dir, f))
    return dest, len(old)
if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0]); ap.add_argument("--dir", default=os.path.join(config.BASE, "backups")); ap.add_argument("--keep", type=int, default=14)
    a = ap.parse_args(); path, removed = backup(a.dir, a.keep); print(f"backup written: {path}  (rotated out {removed} old backup(s), keeping {a.keep})")
