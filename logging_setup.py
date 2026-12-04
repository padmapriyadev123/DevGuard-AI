"""Structured (JSON-lines) application logging with a request id on every request. Files: logs/devguard_app.log (rotating)."""
import json, logging, os, time, uuid
from logging.handlers import RotatingFileHandler
from flask import g, request
import config
class JsonFormatter(logging.Formatter):
    def format(self, r):
        d = {"ts": round(r.created, 3), "level": r.levelname, "logger": r.name, "msg": r.getMessage()}
        for k in ("request_id", "method", "path", "status", "ms", "user"):
            if hasattr(r, k): d[k] = getattr(r, k)
        if r.exc_info: d["exc"] = self.formatException(r.exc_info)[-1500:]
        return json.dumps(d, ensure_ascii=False)
def app_log_path(): return os.environ.get("DEVGUARD_APP_LOG", os.path.join(config.BASE, "logs", "devguard_app.log"))
def setup():
    lg = logging.getLogger("devguard")
    if getattr(lg, "_configured", False): return lg
    lg.setLevel(os.environ.get("DEVGUARD_LOG_LEVEL", "INFO").upper()); lg.propagate = False
    try:
        os.makedirs(os.path.dirname(app_log_path()), exist_ok=True)
        h = RotatingFileHandler(app_log_path(), maxBytes=5_000_000, backupCount=5, encoding="utf-8"); h.setFormatter(JsonFormatter()); lg.addHandler(h)
    except OSError: pass                                       # read-only file system (some containers): log to stderr only
    sh = logging.StreamHandler(); sh.setFormatter(JsonFormatter()); lg.addHandler(sh); lg._configured = True; return lg
def init_app(app):
    lg = setup()
    @app.before_request
    def _rid(): g.rid = (request.headers.get("X-Request-ID") or "")[:40] if (request.headers.get("X-Request-ID") or "").replace("-", "").isalnum() else uuid.uuid4().hex[:12]; g.t0 = time.time()
    @app.after_request
    def _log(resp):
        resp.headers["X-Request-ID"] = g.get("rid", "")
        if request.endpoint != "static" and request.path.startswith(("/api", "/login", "/logout")):
            u = g.get("user")
            lg.info("request", extra=dict(request_id=g.get("rid"), method=request.method, path=request.path, status=resp.status_code,
                                          ms=round((time.time() - g.get("t0", time.time())) * 1000, 1), user=u["id"] if u else None))
        return resp
