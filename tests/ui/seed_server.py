"""Test helper for tests/ui. Starts a REAL DevGuard server (waitress) on :5055 with seeded users/incidents and a fake monitored app on :5056."""
import os, sys, tempfile, time, threading
d = tempfile.mkdtemp(); os.environ.update(DEVGUARD_DB=d + "/t.db", DEVGUARD_AUDIT_LOG=d + "/audit.jsonl", DEVGUARD_APP_LOG=d + "/app.log", DEVGUARD_SECRET_KEY="x" * 40, SAMPLE_APP_URL="http://127.0.0.1:5056", DEVGUARD_LOG=d + "/sample.log", DEVGUARD_RATE_LIMIT="0")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "tests"))
from http.server import ThreadingHTTPServer
import fakeapp
from database import db; db.init()
from auth import service
for role in ("admin", "engineer", "viewer"): service.create_user(f"Test {role.title()}", f"{role}@example.com", "Passw0rd-test", role, True)
fa = fakeapp.FakeApp.__new__(fakeapp.FakeApp)
# bind the fake app on a fixed port
import json
from http.server import BaseHTTPRequestHandler
fa.health, fa.paths, fa.requests, fa.errors, fa.pid, fa.metrics_on = 200, {"/demo/zero": 200}, 0, 0, 4242, True
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/health": code, body = 200, {"status": "ok"}
        elif self.path == "/metrics": fa.requests += 7; fa.errors += 1; code, body = 200, dict(requests_total=fa.requests, errors_total=fa.errors, avg_latency_ms=12.5, p95_latency_ms=30.0, cpu_pct=3.5, mem_pct=1.2, mem_mb=55.0, uptime_s=100.0, pid=4242, db_ok=True)
        else: code, body = 200, {}
        data = json.dumps(body).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
srv = ThreadingHTTPServer(("127.0.0.1", 5056), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
from monitoring.monitor import Monitor
from incidents import manager
mon = Monitor()
for _ in range(4): mon.scan(); time.sleep(0.2)
TB = 'Traceback (most recent call last):\n  File "/srv/app/app.py", line 52, in zero\n    def zero(): return jsonify(average=calculate_average([]))\n  File "/srv/app/app.py", line 8, in calculate_average\n    return sum(values) / len(values)\nZeroDivisionError: division by zero\n'
manager.report(dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/demo/zero", traceback=TB))
manager.report(dict(error_type="KeyError", message="'<img src=x onerror=alert(1)>'", file="app.py", function="get_setting", endpoint="/demo/config"))
done, _ = manager.report(dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_total", endpoint="/demo/zero2")); manager.run_all(done)
print("READY", flush=True)
import app as devguard
from waitress import serve
serve(devguard.app, host="127.0.0.1", port=5055, threads=6)
