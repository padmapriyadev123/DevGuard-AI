"""Runtime settings. Each has a default, an environment variable, and (for Admins) a dashboard override stored in the
`settings` table. Order of precedence: dashboard override > environment variable > built-in default.
Secrets (API keys, SMTP password, webhook URLs) are NEVER stored here; they stay in environment variables."""
import os, time
from database import db

DEFS = {
    "monitor_interval_s":      dict(env="MONITOR_INTERVAL", default=3.0, lo=1, hi=3600, type=float, label="Monitoring interval (seconds)"),
    "escalate_after_occurrences": dict(env="DEVGUARD_ESCALATE_AFTER", default=10, lo=2, hi=100000, type=int, label="Escalate a High incident to Critical after N occurrences"),
    "escalate_unacked_minutes": dict(env="DEVGUARD_ESCALATE_MINUTES", default=15, lo=1, hi=10080, type=int, label="Re-alert a Critical incident still in DETECTED after N minutes"),
    "alert_dedupe_minutes":    dict(env="DEVGUARD_ALERT_DEDUPE_MINUTES", default=30, lo=0, hi=10080, type=int, label="Suppress an identical alert for N minutes"),
    "retention_days":          dict(env="DEVGUARD_RETENTION_DAYS", default=30, lo=1, hi=3650, type=int, label="Keep monitoring history for N days"),
    "auto_assign":             dict(env="DEVGUARD_AUTO_ASSIGN", default=True, type=bool, label="Auto-assign new incidents to the least-loaded Engineer"),
    "auto_recover":            dict(env="DEVGUARD_AUTO_RECOVER", default=True, type=bool, label="Auto-close 'application unavailable' incidents when health checks succeed again"),
}
class SettingError(ValueError): pass
def _cast(d, raw):
    if d["type"] is bool:
        if isinstance(raw, bool): return raw
        t = str(raw).strip().lower()
        if t in ("1", "true", "yes", "on"): return True
        if t in ("0", "false", "no", "off"): return False
        raise SettingError("must be true or false")
    try: v = d["type"](float(raw)) if d["type"] is int else d["type"](raw)
    except (TypeError, ValueError): raise SettingError("must be a number")
    if isinstance(raw, bool): raise SettingError("must be a number")
    if v < d["lo"] or v > d["hi"]: raise SettingError(f"must be between {d['lo']} and {d['hi']}")
    return v
def _env_value(d):
    raw = os.environ.get(d["env"])
    if raw is None or raw == "": return d["default"], "default"
    try: return _cast(d, raw) if d["env"] != "MONITOR_INTERVAL" else max(0.01, float(raw)), "environment"
    except (SettingError, ValueError): return d["default"], "default"      # a bad value in .env is ignored, never fatal
def get(key):
    d = DEFS[key]
    try:
        r = db.rows("SELECT value FROM settings WHERE key=?", (key,))
        if r: return _cast(d, r[0]["value"])
    except Exception: pass
    return _env_value(d)[0]
def describe():
    try: over = {r["key"]: r for r in db.rows("SELECT key,value,updated_at,updated_by FROM settings")}
    except Exception: over = {}
    out = []
    for k, d in DEFS.items():
        ev, esrc = _env_value(d)
        try: v, src = (_cast(d, over[k]["value"]), "dashboard") if k in over else (ev, esrc)
        except SettingError: v, src = ev, esrc
        out.append(dict(key=k, label=d["label"], value=v, default=d["default"], source=src, kind="bool" if d["type"] is bool else "number",
                        min=d.get("lo"), max=d.get("hi"), updated_at=over.get(k, {}).get("updated_at"), updated_by=over.get(k, {}).get("updated_by")))
    return out
def update(values, actor):
    """Validate every value first, then save all of them (all or nothing). Returns the cleaned values."""
    clean, errors = {}, {}
    for k, raw in values.items():
        if k not in DEFS: errors[k] = "unknown setting"; continue
        try: clean[k] = _cast(DEFS[k], raw)
        except SettingError as e: errors[k] = str(e)
    if errors: raise SettingError(errors)
    now = time.time()
    def tx(c):
        for k, v in clean.items():
            c.execute("INSERT INTO settings(key,value,updated_at,updated_by) VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at,updated_by=excluded.updated_by", (k, str(v), now, actor))
    db.transact(tx); return clean
def reset(key):
    if key not in DEFS: raise SettingError("unknown setting")
    db.run("DELETE FROM settings WHERE key=?", (key,))
