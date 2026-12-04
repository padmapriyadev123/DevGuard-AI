import json, threading
import pytest, config
from database import db
from analyzer import ai_diagnosis
from incidents import manager
from repair import sandbox
from tests.test_recovery import _incident
REC = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/x")

def test_illegal_transitions_are_rejected():
    iid = _incident()
    for bad in ("RESOLVED", "TESTING", "AWAITING_APPROVAL", "FAILED"):
        with pytest.raises(manager.StateError): manager.set_status(iid, bad)
    manager.run_all(iid); assert manager.get(iid)["status"] == "RESOLVED"
    with pytest.raises(manager.StateError): manager.set_status(iid, "INVESTIGATING")     # RESOLVED is terminal
def test_every_status_in_table_is_reachable_and_valid():
    assert set(manager.ALLOWED) == {"DETECTED", "INVESTIGATING", "FIX_PROPOSED", "AWAITING_APPROVAL", "TESTING", "VERIFICATION", "RESOLVED", "FAILED", "NEEDS_REVIEW"}
    assert all(t in manager.ALLOWED for ts in manager.ALLOWED.values() for t in ts)
def test_double_diagnose_and_double_test_conflict():
    iid = _incident(); manager.diagnose(iid)
    with pytest.raises(manager.StateError): manager.diagnose(iid)
    manager.test_fix(iid)
    with pytest.raises(manager.StateError): manager.test_fix(iid)
def test_approve_is_idempotent_and_requires_resolved():
    iid = _incident()
    with pytest.raises(manager.StateError): manager.approve(iid)
    manager.run_all(iid); manager.approve(iid); manager.approve(iid)
    assert db.val("SELECT COUNT(*) FROM incident_events WHERE event='DEVELOPER_APPROVED'") == 1
def test_crash_during_diagnosis_does_not_strand_incident(monkeypatch):
    iid = _incident()
    with monkeypatch.context() as m:
        m.setattr(ai_diagnosis, "diagnose", lambda inc: (_ for _ in ()).throw(RuntimeError("boom")))
        with pytest.raises(RuntimeError): manager.diagnose(iid)
    assert manager.get(iid)["status"] == "NEEDS_REVIEW"
    manager.diagnose(iid); assert manager.get(iid)["status"] == "AWAITING_APPROVAL"   # can be retried
def test_failed_incident_can_be_rediagnosed():
    iid = _incident(); manager.diagnose(iid)
    manager.test_fix = manager.test_fix; db.run("UPDATE incidents SET status='FAILED' WHERE id=?", (iid,))
    manager.diagnose(iid); assert manager.get(iid)["status"] == "AWAITING_APPROVAL"
def test_unverifiable_recovery_is_NEEDS_REVIEW_not_FAILED(monkeypatch):
    iid = _incident(); manager.diagnose(iid); manager.test_fix(iid)
    monkeypatch.setattr(sandbox, "verify", lambda fix: dict(passed=None, category="timeout", output="timeout after 30s", duration=30.0))
    manager.verify(iid); i = manager.get(iid); assert i["status"] == "NEEDS_REVIEW" and i["verification"] == "could not verify"
def test_events_record_every_transition_in_order():
    iid = _incident(); manager.run_all(iid)
    assert [e["event"] for e in db.rows("SELECT event FROM incident_events WHERE incident_id=? ORDER BY id", (iid,))] == [
        "DETECTED", "INVESTIGATING", "DIAGNOSIS_COMPLETE", "FIX_PROPOSED", "AWAITING_APPROVAL", "TESTING", "VERIFICATION", "RESOLVED"]
def test_structured_audit_log_is_written():
    iid = _incident(); manager.run_all(iid)
    lines = [json.loads(l) for l in open(config.audit_log_path(), encoding="utf-8")]
    assert lines[0]["incident"] == iid and lines[0]["event"] == "DETECTED" and lines[-1]["event"] == "RESOLVED" and all("ts" in l for l in lines)
def test_concurrent_reports_create_exactly_one_incident():
    ids = []
    ts = [threading.Thread(target=lambda: ids.append(manager.report(REC)[0])) for _ in range(12)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(set(ids)) == 1 and manager.get(ids[0])["occurrence_count"] == 12
    assert db.val("SELECT COUNT(*) FROM incidents") == 1
