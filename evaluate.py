
"""Runs failure scenarios through the REAL pipeline and writes EVAL_RESULTS.md with measured numbers."""

from importlib.metadata import version
import importlib.util
import os
import platform
import socket
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


ROOT = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="devguard_eval_")

os.environ.update(
    DEVGUARD_AUDIT_LOG=tmp + "/audit.log",
    DEVGUARD_DB=tmp + "/eval.db",
    DEVGUARD_LOG=tmp + "/sample.log",
    DEMO_SLOW_SECONDS="1.2",
)
os.environ.pop("PAYMENT_API_URL", None)

from database import db
db.init()

from incidents import manager
from monitoring.monitor import Monitor


spec = importlib.util.spec_from_file_location(
    "sample_mod",
    os.path.join(ROOT, "sample_app", "app.py"),
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

client = mod.create_app().test_client()
mon = Monitor(check_health=False)

lines = [
    "| Scenario | Requests | Error type | MTTD s | Diagnosis s | Retries | Sandbox tests | Sandbox recovery | Final status | Dupes suppressed | Manual time (you fill in) |",
    "|---|---|---|---|---|---|---|---|---|---|---|",
]


def finish(name, n, iid, mttd):
    t1 = time.time()
    manager.diagnose(iid)
    dg = time.time() - t1

    if manager.get(iid)["status"] == "AWAITING_APPROVAL":
        manager.test_fix(iid)

    if manager.get(iid)["status"] == "VERIFICATION":
        manager.verify(iid)

    i = manager.get(iid)

    tr = {
        r["kind"]: r["passed"]
        for r in db.rows(
            "SELECT kind,passed FROM test_results WHERE incident_id=?",
            (iid,),
        )
    }

    def result(k):
        return {1: "pass", 0: "fail", None: "n/a"}.get(
            tr.get(k), "n/a"
        )

    lines.append(
        f"| {name} | {n} | {i['error_type']} | {mttd} | "
        f"{dg:.3f} | {i['retry_count']} | "
        f"{result('sandbox_tests')} | "
        f"{result('recovery_verification')} | "
        f"{i['status']} | {i['occurrence_count'] - 1} | ___ |"
    )


# Run failure scenarios through the sample application.
scenarios = [
    ("Division by zero", "/demo/zero", 1),
    ("Missing configuration", "/demo/config", 1),
    ("Database failure", "/demo/db", 1),
    ("Slow response", "/demo/slow", 1),
    ("Repeated HTTP 500 (x5)", "/demo/http500", 5),
]

for name, path, n in scenarios:
    for _ in range(n):
        client.get(path)

    iid = mon.scan()[0][0]
    inc = manager.get(iid)

    finish(
        name,
        n,
        iid,
        f"{inc['created_at'] - inc['error_ts']:.3f}",
    )


# Nothing listens here -> retries exhaust.
os.environ["SAMPLE_APP_URL"] = "http://127.0.0.1:9"

iid = Monitor().scan()[0][0]
finish("Application unavailable", 0, iid, "n/a")


# Start a local HTTP server after a short delay.
s = socket.socket()
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
s.close()


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, *a):
        pass


def up():
    HTTPServer(("127.0.0.1", port), H).serve_forever()


threading.Timer(
    0.8,
    lambda: threading.Thread(target=up, daemon=True).start(),
).start()  # App starts 0.8 seconds late.

os.environ["SAMPLE_APP_URL"] = f"http://127.0.0.1:{port}"

before = db.val("SELECT COUNT(*) FROM incidents")
Monitor().scan()

recovered_without_incident = (
    db.val("SELECT COUNT(*) FROM incidents") == before
)


# Helper functions for evaluation metrics.
v = db.val

pct = lambda a, b: (
    f"{100 * (a or 0) / b:.0f}% ({a or 0}/{b})"
    if b
    else "n/a"
)


# Calculate SQL metrics separately from f-strings.
mean_detection = v(
    """
    SELECT ROUND(AVG(created_at-error_ts),4)
    FROM incidents
    WHERE error_ts IS NOT NULL
    AND error_type != 'ApplicationUnavailable'
    """
)

mean_diagnosis = v(
    """
    SELECT ROUND(AVG(e2.ts-e1.ts),4)
    FROM incident_events e1
    JOIN incident_events e2
    ON e2.id = (
        SELECT MIN(id)
        FROM incident_events
        WHERE incident_id = e1.incident_id
        AND event = 'DIAGNOSIS_COMPLETE'
        AND id > e1.id
    )
    WHERE e1.event = 'INVESTIGATING'
    """
)

duplicate_suppressed = v(
    "SELECT SUM(occurrence_count-1) FROM incidents"
)

sandbox_passed = v(
    """
    SELECT SUM(passed=1)
    FROM test_results
    WHERE kind='sandbox_tests'
    """
)

sandbox_total = v(
    """
    SELECT COUNT(*)
    FROM test_results
    WHERE kind='sandbox_tests'
    """
)

recovery_passed = v(
    """
    SELECT SUM(passed=1)
    FROM test_results
    WHERE kind='recovery_verification'
    """
)

recovery_total = v(
    """
    SELECT COUNT(*)
    FROM test_results
    WHERE kind='recovery_verification'
    """
)

retry_recovered = v(
    """
    SELECT COUNT(*)
    FROM monitoring_events
    WHERE kind='retry_recovered'
    """
)

retry_total = v(
    """
    SELECT COUNT(*)
    FROM monitoring_events
    WHERE kind IN ('retry_recovered','retry_exhausted')
    """
)


summary = [
    f"- Mean time to detect (log timestamp -> incident created, log scenarios): {mean_detection} s",
    f"- Mean diagnosis time (INVESTIGATING -> DIAGNOSIS_COMPLETE): {mean_diagnosis} s",
    f"- Duplicate incidents suppressed: {duplicate_suppressed}",
    f"- Sandbox test pass rate: {pct(sandbox_passed, sandbox_total)}",
    f"- Sandbox recovery verification rate: {pct(recovery_passed, recovery_total)}",
    f"- Retry success rate (health-check retry sequences): {pct(retry_recovered, retry_total)}; late-start app recovered with no false incident: {recovered_without_incident}",
]


out = [
    "# DevGuard AI evaluation (measured, not invented)",
    "",
    "## Environment used for these measurements",
    f"- OS: {platform.platform()} (NOT Windows unless the line says Windows)",
    f"- Python {platform.python_version()}; "
    + ", ".join(
        f"{p} {version(p)}"
        for p in ("flask", "pytest", "requests")
    ),
    "- Log scenarios use the Flask test client (no real HTTP); health scenarios use real localhost HTTP. Numbers vary by machine; re-run on your own PC before quoting them.",
    "",
    "Method: each failure hits the sample app (simulated), the monitor reads the log, then the real pipeline runs (diagnose, sandbox tests, sandbox verification).",
    "MTTD = incident created time minus the error's own log timestamp. Live mode adds up to MONITOR_INTERVAL seconds of polling delay.",
    "Retry rows: 'Application unavailable' = nothing listening (retries exhaust: 3 retries, waits 0.5/1/2 s). Late-start = server comes up 0.8 s after the first attempt.",
    "Sandbox 'recovery' = patched copy answers /health and the failing endpoint with 200. Production is never modified.",
    "Manual baseline: time yourself fixing the same bug by hand and fill in the last column.",
    "",
] + lines + [
    "",
    "## Summary metrics",
] + summary


with open(
    os.path.join(ROOT, "EVAL_RESULTS.md"),
    "w",
    encoding="utf-8",
) as f:
    f.write("\n".join(out) + "\n")

print("\n".join(out[7:]))
