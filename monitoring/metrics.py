"""Application metrics: collected from the monitored app's JSON metrics endpoint, stored as history, summarised for the dashboard.
Expected JSON (every field optional): uptime_s, pid, requests_total, errors_total, avg_latency_ms, p95_latency_ms, cpu_pct, mem_pct, mem_mb, db_ok.
Nothing is invented: a field the app does not report is stored as NULL and shown as 'not reported'."""
import os, time
import requests
from database import db
from monitoring import apps

FIELDS = ("cpu_pct", "mem_pct", "mem_mb", "requests_total", "errors_total", "avg_latency_ms", "p95_latency_ms", "uptime_s", "pid")
def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) < 1e15 else None

def fetch(app, timeout=2.0):
    """Return a validated metrics dict, or None when the app has no metrics endpoint / it is unreachable / the reply is not usable."""
    if not app.get("metrics_path"): return None
    try:
        r = requests.get(apps.url_for(app, app["metrics_path"]), timeout=timeout)
        if r.status_code != 200: return None
        d = r.json()
    except Exception: return None          # unreachable, not JSON, or any odd reply: the health check reports real outages
    if not isinstance(d, dict): return None
    m = {k: _num(d.get(k)) for k in FIELDS}
    m["db_ok"] = None if d.get("db_ok") is None else int(bool(d.get("db_ok")))
    return m if any(v is not None for v in m.values()) else None

def store(app_id, m, now=None):
    db.run("INSERT INTO metrics_samples(ts,app_id,cpu_pct,mem_pct,mem_mb,requests_total,errors_total,avg_latency_ms,p95_latency_ms,uptime_s,db_ok,pid) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
           (now or time.time(), app_id, m["cpu_pct"], m["mem_pct"], m["mem_mb"],
            None if m["requests_total"] is None else int(m["requests_total"]), None if m["errors_total"] is None else int(m["errors_total"]),
            m["avg_latency_ms"], m["p95_latency_ms"], m["uptime_s"], m["db_ok"], None if m["pid"] is None else int(m["pid"])))
def collect(app):
    m = fetch(app)
    if m: store(app["id"], m)
    return m

def _scope(app_id):     # legacy rows (no app id) belong to the default application
    return ("COALESCE(app_id,?)=?", (apps.default_id(), app_id)) if app_id else ("1=1", ())

def latest(app_id):
    w, a = _scope(app_id); r = db.rows(f"SELECT * FROM metrics_samples WHERE {w} ORDER BY id DESC LIMIT 1", a); return r[0] if r else None
def series(app_id, since, limit=500):
    w, a = _scope(app_id)
    r = db.rows(f"SELECT ts,cpu_pct,mem_pct,mem_mb,requests_total,errors_total,avg_latency_ms,p95_latency_ms,uptime_s,db_ok FROM metrics_samples WHERE {w} AND ts>=? ORDER BY id DESC LIMIT ?", (*a, since, limit))
    return r[::-1]
def totals(app_id, since):
    """Requests and HTTP 5xx responses seen by the app in the window. Counter resets (app restart) are handled."""
    w, a = _scope(app_id)
    rows = db.rows(f"SELECT requests_total r, errors_total e, pid FROM metrics_samples WHERE {w} AND ts>=? AND requests_total IS NOT NULL ORDER BY id", (*a, since))
    req = err = 0; prev = None
    for x in rows:
        if prev is not None:
            if x["r"] >= prev["r"] and x["pid"] == prev["pid"]: req += x["r"] - prev["r"]; err += max(0, (x["e"] or 0) - (prev["e"] or 0))
            else: req += x["r"]; err += (x["e"] or 0)           # restarted: the new counters started from zero
        prev = x
    return dict(requests=req, errors=err, error_rate_pct=round(100 * err / req, 2) if req else None, samples=len(rows))
def prune(days):
    cutoff = time.time() - days * 86400
    n = db.run_count("DELETE FROM metrics_samples WHERE ts<?", (cutoff,))
    n += db.run_count("DELETE FROM monitoring_events WHERE ts<? AND kind IN ('health','health_up','health_down','retry','retry_recovered','retry_exhausted','malformed_logs')", (cutoff,))
    return n
def system_health():
    """DevGuard's own health: database, monitoring thread, process resources (when psutil is installed)."""
    import config
    t0 = time.time(); ok = True
    try: db.val("SELECT 1")
    except Exception: ok = False
    out = dict(db_ok=ok, db_latency_ms=round((time.time() - t0) * 1000, 2), db_file=os.path.basename(config.db_path()),
               db_size_kb=round(os.path.getsize(config.db_path()) / 1024, 1) if os.path.exists(config.db_path()) else None)
    try:
        import psutil; p = psutil.Process()
        out.update(cpu_pct=psutil.cpu_percent(interval=None), mem_pct=round(psutil.virtual_memory().percent, 1), process_mem_mb=round(p.memory_info().rss / 1048576, 1))
    except Exception: out.update(cpu_pct=None, mem_pct=None, process_mem_mb=None)
    return out
