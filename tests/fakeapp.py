"""A tiny REAL HTTP server that plays the part of a monitored application (health, metrics, arbitrary endpoints)."""
import json, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class FakeApp:
    def __init__(self):
        self.health, self.paths, self.requests, self.errors, self.pid, self.metrics_on = 200, {}, 0, 0, 4242, True
        fa = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                if self.path == "/health": code, body = fa.health, {"status": "ok"}
                elif self.path == "/metrics":
                    if not fa.metrics_on: code, body = 404, {}
                    else: code, body = 200, dict(requests_total=fa.requests, errors_total=fa.errors, avg_latency_ms=12.5, p95_latency_ms=30.0, cpu_pct=3.5, mem_pct=1.2, mem_mb=55.0, uptime_s=100.0, pid=fa.pid, db_ok=True)
                else:
                    code, body = fa.paths.get(self.path, 200), {}
                    fa.requests += 1; fa.errors += code >= 500
                data = json.dumps(body).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H); self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()
    def close(self): self.server.shutdown(); self.server.server_close()
