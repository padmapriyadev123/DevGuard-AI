import json
import config
from incidents import manager
from monitoring.monitor import Monitor
from repair import fix_generator
def _incident(error_type="ZeroDivisionError", fn="calculate_average"):
    mon = Monitor(check_health=False)
    with open(config.log_path(), "a") as f:
        f.write(json.dumps(dict(error_type=error_type, message="m", file="app.py", function=fn, endpoint="/x", level="ERROR")) + "\n")
    return mon.scan()[0][0]
def test_full_lifecycle_resolves():
    iid = _incident(); manager.run_all(iid)
    from database import db
    assert manager.get(iid)["status"] == "RESOLVED", db.rows("SELECT kind,passed,output FROM test_results")
    manager.approve(iid); assert manager.get(iid)["approved"] == 1
def test_bad_patch_fails_sandbox(monkeypatch):
    orig = fix_generator.FIXES["ZeroDivisionError"]
    monkeypatch.setitem(fix_generator.FIXES, "ZeroDivisionError", {**orig, "new": orig["old"]})
    iid = _incident(); manager.run_all(iid)
    assert manager.get(iid)["status"] == "FAILED"
def test_unknown_error_needs_review():
    iid = _incident("WeirdError", "f"); manager.run_all(iid)
    assert manager.get(iid)["status"] == "NEEDS_REVIEW"
def test_cannot_test_before_proposal():
    iid = _incident()
    try: manager.test_fix(iid); assert False
    except manager.StateError: pass
def test_environment_problem_is_not_reported_as_patch_failure(monkeypatch):
    from repair import sandbox
    monkeypatch.setattr(sandbox.sys, "executable", sandbox.sys.executable + "_missing")
    iid = _incident(); manager.run_all(iid)
    assert manager.get(iid)["status"] == "NEEDS_REVIEW"
def test_alert_routing_and_webhook_failure_is_safe(monkeypatch):
    from incidents import alerts
    assert alerts.owner_for("OperationalError") == "@database-owner"
    monkeypatch.setenv("DEVGUARD_WEBHOOK_URL", "http://127.0.0.1:9/nope"); monkeypatch.setattr(alerts.retry.time, "sleep", lambda s: None)
    iid, created = manager.report(dict(error_type="KeyError", message="m", file="a.py", function="f", endpoint="/x"))
    assert created and "ALERT_FAILED" in str(manager.db.rows("SELECT detail FROM incident_events WHERE event='ALERT'")[0])
def test_patch_with_syntax_error_is_FAILED_not_environment(monkeypatch):
    orig = fix_generator.FIXES["ZeroDivisionError"]
    monkeypatch.setitem(fix_generator.FIXES, "ZeroDivisionError", {**orig, "new": "    return ((\n"})
    iid = _incident(); manager.run_all(iid)
    assert manager.get(iid)["status"] == "FAILED"
def test_missing_dependency_is_NEEDS_REVIEW_with_clear_message(monkeypatch):
    from database import db
    from repair import sandbox
    monkeypatch.setattr(sandbox, "PREFLIGHT_MODULES", ("flask", "not_installed_pkg_xyz"))
    iid = _incident(); manager.run_all(iid)
    assert manager.get(iid)["status"] == "NEEDS_REVIEW"
    assert "pip install -r requirements.txt" in db.rows("SELECT output FROM test_results")[0]["output"]
def test_verification_failure_marks_incident_FAILED(monkeypatch):
    from repair import sandbox
    iid = _incident(); manager.diagnose(iid); manager.test_fix(iid)
    monkeypatch.setattr(sandbox, "verify", lambda fix: dict(passed=False, category="verification_failed", output="health 200 endpoint 500", duration=0.0))
    manager.verify(iid); assert manager.get(iid)["status"] == "FAILED"
