"""Sample Flask app that DevGuard monitors. The /demo/* routes fail ON PURPOSE (simulated)."""
import json, os, sqlite3, tempfile, threading, time, traceback
from collections import deque
from flask import Flask, jsonify, request, g
from werkzeug.exceptions import HTTPException

def calculate_average(values):
    if not values:
        return 0
    return sum(values) / len(values)

def get_setting(name):
    return os.environ[name]

def query_db(path):
    return sqlite3.connect(path).execute("SELECT * FROM missing_table").fetchall()

def _log(level, **kw):
    path = os.environ.get("DEVGUARD_LOG", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logs", "sample_app.log"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "level": level, **kw}) + "\n")

class Stats:
    """Per-process request statistics served by /metrics (real counters, nothing simulated)."""
    def __init__(self):
        self.t0, self.lock, self.requests, self.errors, self.lat = time.time(), threading.Lock(), 0, 0, deque(maxlen=500)
    def add(self, status, ms):
        with self.lock:
            self.requests += 1; self.errors += status >= 500; self.lat.append(ms)
    def snapshot(self):
        with self.lock: lat = sorted(self.lat); n, req, err = len(sorted(self.lat)), self.requests, self.errors
        snap = dict(uptime_s=round(time.time() - self.t0, 1), pid=os.getpid(), requests_total=req, errors_total=err,
                    avg_latency_ms=round(sum(lat) / n, 2) if n else None, p95_latency_ms=round(lat[min(n - 1, int(n * 0.95))], 2) if n else None,
                    cpu_pct=None, mem_pct=None, mem_mb=None)
        try:        # CPU / memory only when psutil is installed; otherwise they stay null ("not reported")
            import psutil; p = psutil.Process(); snap.update(cpu_pct=p.cpu_percent(interval=None), mem_pct=round(p.memory_percent(), 2), mem_mb=round(p.memory_info().rss / 1048576, 1))
        except Exception: pass
        try: sqlite3.connect(":memory:").execute("SELECT 1").fetchone(); snap["db_ok"] = True      # sqlite driver is usable
        except Exception: snap["db_ok"] = False
        return snap

def create_app():
    app = Flask(__name__)
    stats = Stats()

    @app.before_request
    def start(): g.t = time.time()

    @app.after_request
    def slow_check(resp):
        d = time.time() - g.get("t", time.time())
        if d > 1.0:
            _log("WARNING", error_type="SlowResponse", message=f"{request.path} took {d:.2f}s",
                 file="app.py", function=str(request.endpoint), endpoint=request.path)
        if request.path != "/metrics": stats.add(resp.status_code, d * 1000)
        return resp

    @app.errorhandler(Exception)
    def boom(e):
        if isinstance(e, HTTPException): return e
        tb = traceback.extract_tb(e.__traceback__)[-1]
        _log("ERROR", error_type=type(e).__name__, message=str(e), file=os.path.basename(tb.filename),
             function=tb.name, endpoint=request.path,
             traceback="".join(traceback.format_exception(type(e), e, e.__traceback__))[-4000:])
        return jsonify(error=type(e).__name__), 500

    @app.get("/")
    def home(): return jsonify(app="sample_app", note="Routes under /demo fail on purpose (simulated).")
    @app.get("/health")
    def health(): return jsonify(status="ok")
    @app.get("/metrics")
    def metrics(): return jsonify(stats.snapshot())
    @app.get("/api/average")
    def average():
        vals = [float(v) for v in request.args.get("values", "").split(",") if v]
        return jsonify(average=calculate_average(vals))
    @app.get("/demo/zero")
    def zero(): return jsonify(average=calculate_average([]))
    @app.get("/demo/config")
    def config(): return jsonify(url=get_setting("PAYMENT_API_URL"))
    @app.get("/demo/db")
    def db(): return jsonify(rows=query_db(os.path.join(tempfile.gettempdir(), "devguard_sample.db")))
    @app.get("/demo/slow")
    def slow():
        time.sleep(float(os.environ.get("DEMO_SLOW_SECONDS", "1.5")))
        return jsonify(status="slow but ok")
    @app.get("/demo/http500")
    def http500(): raise RuntimeError("simulated internal server error")
    return app

if __name__ == "__main__":
    create_app().run(host=os.environ.get("SAMPLE_APP_HOST", "127.0.0.1"), port=int(os.environ.get("SAMPLE_APP_PORT", "5001")))   # containers set SAMPLE_APP_HOST=0.0.0.0
