"""Regression tests for problems found in the final audit. Each was written BEFORE its fix and failed on the old code."""
import importlib.util, os, re, sqlite3, threading, time
import pytest, config
from database import db
from incidents import manager, retry
from monitoring.monitor import Monitor
from repair import fix_generator, sandbox
from verification import health_check
REC = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/x")
OK = lambda url, timeout=2.0: {"ok": True, "status": 200, "ms": 1.0}
def _dead(url, timeout=2.0): raise ConnectionError("refused")
def _kinds(): return [r["kind"] for r in db.rows("SELECT kind FROM monitoring_events WHERE kind LIKE 'health%' ORDER BY id")]
def _boom_trigger():     # makes every incident_events INSERT fail, like a full disk
    c = sqlite3.connect(config.db_path()); c.execute("CREATE TRIGGER boom BEFORE INSERT ON incident_events BEGIN SELECT RAISE(ABORT,'disk full'); END;"); c.commit(); c.close()

def test_explicit_UP_event_only_on_recovery(monkeypatch):
    monkeypatch.setattr(retry.time, "sleep", lambda s: None)
    monkeypatch.setattr(health_check, "check", OK); Monitor().scan()
    assert "health_up" not in _kinds()                                   # first ever check: nothing to recover from
    monkeypatch.setattr(health_check, "check", _dead); Monitor().scan()
    monkeypatch.setattr(health_check, "check", OK); Monitor().scan(); Monitor().scan()
    assert _kinds().count("health_down") == 1 and _kinds().count("health_up") == 1   # one DOWN, one UP, no repeats
def test_non_200_health_response_records_DOWN(monkeypatch):
    class R:
        status_code = 500
    monkeypatch.setattr(health_check.requests, "get", lambda *a, **k: R()); Monitor().scan()
    assert _kinds().count("health_down") == 1

def test_start_right_after_stop_keeps_monitoring_on(monkeypatch):
    monkeypatch.setenv("MONITOR_INTERVAL", "0.05"); calls = []
    def slow_scan(self): calls.append(1); time.sleep(0.2)
    monkeypatch.setattr(Monitor, "scan", slow_scan)
    m = Monitor(); m.start(); time.sleep(0.1); m.stop(); m.start()      # old thread is still finishing its scan
    n = len(calls); time.sleep(0.8); alive = m.running; m.stop()
    assert alive and len(calls) > n

def test_failed_event_write_rolls_back_new_incident():
    _boom_trigger()
    with pytest.raises(db.DBError): manager.report(REC)
    assert db.val("SELECT COUNT(*) FROM incidents") == 0
def test_failed_event_write_does_not_bump_duplicate_count():
    manager.report(REC); _boom_trigger()
    with pytest.raises(db.DBError): manager.report(REC)
    assert db.val("SELECT occurrence_count FROM incidents") == 1
def test_failed_event_write_does_not_change_status():
    iid, _ = manager.report(REC); _boom_trigger()
    with pytest.raises(db.DBError): manager.set_status(iid, "INVESTIGATING")
    assert manager.get(iid)["status"] == "DETECTED"

def test_stored_sandbox_output_hides_temp_paths():
    r = sandbox.run_tests(dict(fix_generator.FIXES["ZeroDivisionError"], new="    return ((\n"))   # collection errors print absolute paths
    assert r["category"] == "invalid_patch" and "devguard_sandbox_" not in r["output"] and "<sandbox>" in r["output"]

def test_requirements_list_only_packages_the_code_uses():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = "".join(open(os.path.join(d, f), encoding="utf-8").read() for d, _, fs in os.walk(root) if "tests" not in d and "venv" not in d for f in fs if f.endswith(".py"))
    for line in open(os.path.join(root, "requirements.txt")):
        name = re.split(r"[<>=!~\s]", line.strip())[0].lower()
        if not name or name.startswith("#") or name == "pytest": continue                        # pytest runs the tests and the sandbox via subprocess
        assert re.search(rf"^\s*(import|from)\s+{'dotenv' if name == 'python-dotenv' else name}\b|import .*\b{name}\b", code, re.M), f"{name} is never used"

def test_repeated_api_requests_are_safe(monkeypatch):
    from helpers import admin_client; c = admin_client(); monkeypatch.setattr(Monitor, "scan", lambda self: [])
    assert [c.post("/api/monitor/start").status_code for _ in range(2)] == [200, 200] and c.post("/api/monitor/start").json["monitoring"] is True
    assert [c.post("/api/monitor/stop").status_code for _ in range(2)] == [200, 200]
    iid, _ = manager.report(REC); manager.run_all(iid)
    assert c.post(f"/api/incidents/{iid}/verify").status_code == 409     # already RESOLVED
    assert [c.post(f"/api/incidents/{iid}/approve").status_code for _ in range(2)] == [200, 200]
    assert db.val("SELECT COUNT(*) FROM incident_events WHERE event='DEVELOPER_APPROVED'") == 1

def test_trigger_endpoint_end_to_end_with_a_real_sample_app_server(monkeypatch):
    from werkzeug.serving import make_server
    spec = importlib.util.spec_from_file_location("sample_mod2", os.path.join(os.path.dirname(fix_generator.APP), "app.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    srv = make_server("127.0.0.1", 0, mod.create_app()); threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("SAMPLE_APP_URL", f"http://127.0.0.1:{srv.server_port}")
        from helpers import admin_client; c = admin_client(); mon = Monitor()
        r = c.post("/api/demo/trigger/zero"); assert r.status_code == 200 and r.json["simulated"] is True and r.json["http_status"] == 500
        found = mon.scan(); assert found and found[0][1] is True
        assert manager.get(found[0][0])["error_type"] == "ZeroDivisionError" and _kinds().count("health") == 1
    finally: srv.shutdown()
