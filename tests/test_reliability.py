import time
from database import db
from incidents import manager, retry
from monitoring.monitor import Monitor
from repair import sandbox, fix_generator
from verification import health_check

def _no_sleep(monkeypatch): monkeypatch.setattr(retry.time, "sleep", lambda s: None)

def test_app_unavailable_retries_then_incident_then_dedupe(monkeypatch):
    _no_sleep(monkeypatch); monkeypatch.setenv("SAMPLE_APP_URL", "http://127.0.0.1:9")
    mon = Monitor(); a = mon.scan(); b = mon.scan()
    inc = manager.get(a[0][0])
    assert inc["error_type"] == "ApplicationUnavailable" and inc["retry_count"] == 3 and b[0][0] == a[0][0]
    assert manager.get(a[0][0])["occurrence_count"] == 2
    assert db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry'") == 6
    assert db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry_exhausted'") == 2

def test_transient_health_failure_recovers_without_incident(monkeypatch):
    _no_sleep(monkeypatch); n = [0]
    def flaky(url, timeout=2.0):
        n[0] += 1
        if n[0] < 3: raise ConnectionError("starting up")
        return {"ok": True, "status": 200, "ms": 1.0}
    monkeypatch.setattr(health_check, "check", flaky)
    assert Monitor().scan() == [] and db.val("SELECT COUNT(*) FROM incidents") == 0
    assert db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry_recovered'") == 1

def test_monitor_thread_survives_internal_errors(monkeypatch):
    monkeypatch.setenv("MONITOR_INTERVAL", "0.05"); calls = []
    def bad(self): calls.append(1); raise db.DBError("disk full")
    monkeypatch.setattr(Monitor, "scan", bad)
    m = Monitor(); m.start(); time.sleep(0.5); alive = m.running; m.stop()
    assert alive and len(calls) >= 3

def test_bad_monitor_interval_does_not_crash(monkeypatch):
    import config; monkeypatch.setenv("MONITOR_INTERVAL", "abc"); assert config.interval() == 3.0

def test_sandbox_hides_secrets_from_patched_code(monkeypatch):
    import shutil, tempfile
    monkeypatch.setenv("DEVGUARD_LLM_API_KEY", "secret"); monkeypatch.setenv("DEVGUARD_WEBHOOK_URL", "http://x")
    tmp = tempfile.mkdtemp(); dst, env = sandbox._prep(fix_generator.FIXES["ZeroDivisionError"], tmp)
    shutil.rmtree(tmp, ignore_errors=True)
    assert "DEVGUARD_LLM_API_KEY" not in env and "DEVGUARD_WEBHOOK_URL" not in env and "PATH" in env

def test_sandbox_timeout_is_not_a_patch_failure():
    f = dict(fix_generator.FIXES["ZeroDivisionError"], new="    while True:\n        pass\n")
    res = sandbox.run_tests(f, timeout=3)
    assert res["passed"] is None and res["category"] == "timeout"

def test_mttd_uses_real_log_timestamp():
    t = time.time() - 2.0
    iid, _ = manager.report(dict(error_type="KeyError", message="m", file="a", function="f", endpoint="/", ts=t))
    inc = manager.get(iid); assert 1.9 < inc["created_at"] - inc["error_ts"] < 3.0

# ---- health state shown on the dashboard must follow the latest real check ----
def _metrics():
    from helpers import admin_client; return admin_client().get("/api/metrics").json
def test_dashboard_health_goes_DOWN_after_retries_exhausted_then_UP_again(monkeypatch):
    _no_sleep(monkeypatch)
    ok = lambda url, timeout=2.0: {"ok": True, "status": 200, "ms": 2.0}
    monkeypatch.setattr(health_check, "check", ok); Monitor().scan(); assert _metrics()["app_health"] == "up"
    def dead(url, timeout=2.0): raise ConnectionError("refused")
    monkeypatch.setattr(health_check, "check", dead); Monitor().scan()
    assert db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='health_down'") == 1      # explicit DOWN event
    assert _metrics()["app_health"] == "down"
    monkeypatch.setattr(health_check, "check", ok); Monitor().scan(); assert _metrics()["app_health"] == "up"
def test_bad_status_and_503_are_handled(monkeypatch):
    _no_sleep(monkeypatch)
    class R:  # fake response
        def __init__(s, c): s.status_code = c
    monkeypatch.setattr(health_check.requests, "get", lambda *a, **k: R(503))
    Monitor().scan(); assert db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry'") == 3 and _metrics()["app_health"] == "down"   # 503 = transient, retried
    monkeypatch.setattr(health_check.requests, "get", lambda *a, **k: R(500))
    Monitor().scan(); assert db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry'") == 3                                          # 500 = not retried
def test_stale_flag_when_monitoring_off(monkeypatch):
    monkeypatch.setattr(health_check, "check", lambda url, timeout=2.0: {"ok": True, "status": 200, "ms": 1.0}); Monitor().scan()
    m = _metrics(); assert m["app_health"] == "up" and m["health_stale"] is True       # monitor thread not running -> flagged stale
def test_invalid_url_is_recorded_as_down_not_crash(monkeypatch):
    monkeypatch.setenv("SAMPLE_APP_URL", "not a url"); Monitor().scan()
    assert db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='health_down'") == 1
def test_retry_rejects_zero_attempts():
    import pytest as _p
    with _p.raises(ValueError): retry.call(lambda: 1, attempts=0)
