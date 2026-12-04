"""Registry of monitored applications.
The DEFAULT application always mirrors the environment (SAMPLE_APP_URL and the sample log path), so the original single-app
setup keeps working unchanged. Admins can register more applications (health URL + optional metrics endpoint + optional JSON log)."""
import os, re, time
from urllib.parse import urlparse
import config
from database import db

class AppError(ValueError):
    def __init__(self, message, fields=None): super().__init__(message); self.message = message; self.fields = fields or {}
class NotFound(Exception): pass

COLS = "id,name,base_url,health_path,metrics_path,log_path,is_default,is_active,created_at,updated_at"
PATH_RE = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/\-]{0,199}$")

def ensure_default():
    """Create or refresh the default application row from the environment (cheap; called by every reader)."""
    name = (os.environ.get("DEVGUARD_DEFAULT_APP_NAME") or "Sample App").strip()[:60] or "Sample App"
    url, log = config.sample_url().rstrip("/"), config.log_path(); now = time.time()
    r = db.rows("SELECT id,base_url,log_path FROM applications WHERE is_default=1")
    if not r:
        other = db.rows("SELECT id FROM applications WHERE name=?", (name,))
        if other: name = name + " (default)"
        db.run("INSERT INTO applications(name,base_url,health_path,metrics_path,log_path,is_default,is_active,created_at,updated_at) VALUES(?,?,?,?,?,1,1,?,?)",
               (name, url, "/health", "/metrics", log, now, now))
    elif r[0]["base_url"] != url or r[0]["log_path"] != log:
        db.run("UPDATE applications SET base_url=?, log_path=?, updated_at=? WHERE id=?", (url, log, now, r[0]["id"]))
def default_id():
    ensure_default(); return db.val("SELECT id FROM applications WHERE is_default=1")
def list_apps(active_only=False):
    ensure_default()
    return db.rows(f"SELECT {COLS} FROM applications" + (" WHERE is_active=1" if active_only else "") + " ORDER BY is_default DESC, id")
def get(app_id):
    ensure_default(); r = db.rows(f"SELECT {COLS} FROM applications WHERE id=?", (app_id,)); return r[0] if r else None
def url_for(app, path): return app["base_url"].rstrip("/") + path

def _url(v):
    v = str(v or "").strip()
    p = urlparse(v)
    if p.scheme not in ("http", "https") or not p.hostname: raise AppError("Enter a full URL such as https://app.example.com", {"base_url": "must be an http(s) URL"})
    if p.username or p.password: raise AppError("Do not put credentials in the URL.", {"base_url": "credentials are not allowed"})
    if p.query or p.fragment or len(v) > 300: raise AppError("The URL must not contain a query string or fragment.", {"base_url": "no query string or fragment"})
    if p.hostname.startswith("169.254."): raise AppError("Link-local addresses are not allowed.", {"base_url": "address not allowed"})
    return v.rstrip("/")
def _path(v, field, default=None, optional=False):
    v = (v if v not in (None, "") else default)
    if v in (None, ""):
        if optional: return None
        raise AppError(f"{field} is required.", {field: "required"})
    v = str(v).strip()
    if not PATH_RE.match(v) or ".." in v or "//" in v: raise AppError(f"{field} must be a path like /health.", {field: "invalid path"})
    return v
def _log_path(v):
    v = str(v or "").strip()
    if not v: return None
    if len(v) > 300 or "\x00" in v or not os.path.isabs(v): raise AppError("Log file must be an absolute path.", {"log_path": "absolute path required"})
    return v
def _name(v):
    v = re.sub(r"\s+", " ", str(v or "")).strip()
    if not 2 <= len(v) <= 60: raise AppError("Name must be 2-60 characters.", {"name": "2-60 characters"})
    return v

def create(d):
    ensure_default(); now = time.time()
    name, url = _name(d.get("name")), _url(d.get("base_url"))
    hp, mp, lp = _path(d.get("health_path"), "health_path", "/health"), _path(d.get("metrics_path"), "metrics_path", optional=True), _log_path(d.get("log_path"))
    if db.rows("SELECT 1 FROM applications WHERE name=?", (name,)): raise AppError("An application with this name already exists.", {"name": "already exists"})
    aid = db.run("INSERT INTO applications(name,base_url,health_path,metrics_path,log_path,is_default,is_active,created_at,updated_at) VALUES(?,?,?,?,?,0,?,?,?)",
                 (name, url, hp, mp, lp, 0 if d.get("is_active") is False else 1, now, now))
    return get(aid)
def update(app_id, d):
    a = get(app_id)
    if not a: raise NotFound()
    sets, vals = [], []
    if a["is_default"] and any(k in d for k in ("base_url", "health_path", "metrics_path", "log_path")):
        raise AppError("The default application's address is set by the environment (SAMPLE_APP_URL); change it there.")
    if "name" in d: sets.append("name=?"); vals.append(_name(d["name"]))
    if "is_active" in d:
        if not isinstance(d["is_active"], bool): raise AppError("is_active must be true or false.", {"is_active": "true/false"})
        sets.append("is_active=?"); vals.append(int(d["is_active"]))
    if not a["is_default"]:      # the default application is controlled by the environment, so its address cannot be edited here
        if "base_url" in d: sets.append("base_url=?"); vals.append(_url(d["base_url"]))
        if "health_path" in d: sets.append("health_path=?"); vals.append(_path(d["health_path"], "health_path", "/health"))
        if "metrics_path" in d: sets.append("metrics_path=?"); vals.append(_path(d["metrics_path"], "metrics_path", optional=True))
        if "log_path" in d: sets.append("log_path=?"); vals.append(_log_path(d["log_path"]))
    if not sets: raise AppError("Nothing to update.")
    try: db.run(f"UPDATE applications SET {','.join(sets)}, updated_at=? WHERE id=?", (*vals, time.time(), app_id))
    except db.DBError: raise AppError("An application with this name already exists.", {"name": "already exists"})
    return get(app_id)
def delete(app_id):
    a = get(app_id)
    if not a: raise NotFound()
    if a["is_default"]: raise AppError("The default application cannot be deleted. Deactivate it instead.")
    open_inc = db.val("SELECT COUNT(*) FROM incidents WHERE app_id=? AND status NOT IN ('RESOLVED')", (app_id,))
    if open_inc: raise AppError(f"This application has {open_inc} unresolved incident(s). Deactivate it instead.")
    db.run("DELETE FROM applications WHERE id=?", (app_id,))
