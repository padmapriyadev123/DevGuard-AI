"""Assignment, comments, escalation, review/approve/reject, production recovery, audit log, rate limiting, runtime settings."""
import time
import pytest
from fakeapp import FakeApp
from helpers import client_for, flask_app, make_user
from database import db
from auth import service
from incidents import manager, retry
from monitoring.monitor import Monitor
from repair import fix_generator
import settings_store

ZERO = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/demo/zero")
HIGH = dict(error_type="KeyError", message="'X'", file="app.py", function="get_setting", endpoint="/demo/config")
def resolved_incident():
    iid, _ = manager.report(ZERO); manager.run_all(iid); assert manager.get(iid)["status"] == "RESOLVED"; return iid
@pytest.fixture
def fake():
    f = FakeApp(); yield f; f.close()
def uid(role): return db.val("SELECT id FROM users WHERE role=? ORDER BY id LIMIT 1", (role,))

# ---------- assignment & comments ----------
def test_auto_assign_picks_least_loaded_engineer_and_records_event():
    make_user("engineer", email="e1@example.com", name="Ann"); make_user("engineer", email="e2@example.com", name="Bob"); make_user("viewer", email="v@example.com")
    a, _ = manager.report(ZERO); b, _ = manager.report(HIGH)
    assert {manager.get(a)["assignee_id"], manager.get(b)["assignee_id"]} == {uid_ for uid_ in (db.val("SELECT id FROM users WHERE email='e1@example.com'"), db.val("SELECT id FROM users WHERE email='e2@example.com'"))}
    assert db.val("SELECT COUNT(*) FROM incident_events WHERE event='ASSIGNED'") == 2
def test_no_engineers_means_unassigned_and_admin_only_for_critical():
    make_user("admin", email="boss@example.com")
    a, _ = manager.report(ZERO); assert manager.get(a)["assignee_id"] is None
    c, _ = manager.report(dict(error_type="ApplicationUnavailable", message="down", file="sample_app", function="health", endpoint="/health")); assert manager.get(c)["assignee_id"] is not None
def test_auto_assign_can_be_disabled(monkeypatch):
    make_user("engineer"); settings_store.update({"auto_assign": False}, "t"); a, _ = manager.report(ZERO); assert manager.get(a)["assignee_id"] is None
def test_manual_assignment_rules():
    iid, _ = manager.report(ZERO); eng = client_for("engineer"); client_for("viewer"); client_for("admin")
    assert eng.post(f"/api/incidents/{iid}/assign", json={"user_id": uid("engineer")}).status_code == 200 and manager.get(iid)["assignee_id"] == uid("engineer")
    assert eng.post(f"/api/incidents/{iid}/assign", json={"user_id": uid("viewer")}).status_code == 409          # viewers cannot own incidents
    assert eng.post(f"/api/incidents/{iid}/assign", json={"user_id": "x"}).status_code == 400
    assert client_for("viewer").post(f"/api/incidents/{iid}/assign", json={"user_id": None}).status_code == 403
    assert eng.post(f"/api/incidents/{iid}/assign", json={"user_id": None}).status_code == 200 and manager.get(iid)["assignee_id"] is None
    assert [r["name"] for r in eng.get("/api/assignees").json] and client_for("viewer").get("/api/assignees").status_code == 403
def test_comments_rbac_and_validation():
    iid, _ = manager.report(ZERO); eng, v = client_for("engineer"), client_for("viewer")
    assert eng.post(f"/api/incidents/{iid}/comments", json={"body": "  looking now  "}).status_code == 201
    assert v.post(f"/api/incidents/{iid}/comments", json={"body": "hi"}).status_code == 403
    for bad in ("", "   ", "x" * 2001, 5): assert eng.post(f"/api/incidents/{iid}/comments", json={"body": bad}).status_code in (400, 409)
    c = v.get(f"/api/incidents/{iid}/comments").json; assert len(c) == 1 and c[0]["body"] == "looking now" and c[0]["author"] == "Test Engineer"
    assert eng.post("/api/incidents/INC-NOPE/comments", json={"body": "x"}).status_code == 404
    assert v.get(f"/api/incidents/{iid}").json["comments"][0]["body"] == "looking now"
def test_incident_list_filters():
    a, _ = manager.report(ZERO); b, _ = manager.report(HIGH); v = client_for("viewer")
    assert [i["id"] for i in v.get("/api/incidents?severity=high").json] == [b] and [i["id"] for i in v.get("/api/incidents?q=zero").json] == [a]
    assert len(v.get("/api/incidents?status=DETECTED,RESOLVED").json) == 2 and v.get("/api/incidents?q=%25").json == [] and "traceback" not in v.get("/api/incidents").json[0]
    assert v.get("/api/incidents").json[0]["app_name"] == "Sample App"

# ---------- escalation ----------
def test_critical_incident_is_escalated_on_creation_and_alerts(monkeypatch):
    monkeypatch.setenv("DEVGUARD_SLACK_WEBHOOK_URL", "https://hooks.slack.test/x"); posts = []
    import notifications; monkeypatch.setattr(notifications.requests, "post", lambda url, **k: posts.append(k["json"]) or type("R", (), {"status_code": 200, "raise_for_status": lambda s: None})())
    iid, _ = manager.report(dict(error_type="ApplicationUnavailable", message="down", file="sample_app", function="health", endpoint="/health"))
    i = manager.get(iid); assert i["escalated"] == 1 and i["severity"] == "critical" and posts and "CRITICAL" in posts[0]["text"]
def test_repeated_high_severity_error_escalates_to_critical():
    settings_store.update({"escalate_after_occurrences": 3}, "t"); iid, _ = manager.report(HIGH)
    manager.report(HIGH); assert manager.get(iid)["severity"] == "high"
    manager.report(HIGH); i = manager.get(iid); assert i["severity"] == "critical" and i["escalated"] == 1 and i["occurrence_count"] == 3
    manager.report(HIGH); assert db.val("SELECT COUNT(*) FROM incident_events WHERE event='ESCALATED'") == 1            # escalates only once
def test_unacknowledged_critical_is_realerted_once():
    iid, _ = manager.report(dict(error_type="ApplicationUnavailable", message="down", file="sample_app", function="health", endpoint="/health"))
    assert manager.escalate_stale() == 0
    db.run("UPDATE incidents SET created_at=? WHERE id=?", (time.time() - 3600, iid)); assert manager.escalate_stale() == 1 and manager.escalate_stale() == 0
    db.run("UPDATE incidents SET created_at=?, status='INVESTIGATING' WHERE id=?", (time.time() - 7200, iid))
    assert db.val("SELECT COUNT(*) FROM incident_events WHERE event='ESCALATION_REALERT'") == 1

# ---------- review / approval / rejection ----------
def test_full_decision_flow_records_identity_and_time():
    iid = resolved_incident(); eng, adm, v = client_for("engineer"), client_for("admin"), client_for("viewer")
    assert eng.post(f"/api/incidents/{iid}/review", json={"recommendation": "approve", "note": "diff looks right"}).status_code == 200
    assert eng.post(f"/api/incidents/{iid}/approve").status_code == 403 and eng.post(f"/api/incidents/{iid}/reject", json={"note": "no"}).status_code == 403
    assert v.post(f"/api/incidents/{iid}/review", json={"recommendation": "approve"}).status_code == 403
    assert manager.get(iid)["approved"] == 0                                                                           # a recommendation is not an approval
    assert adm.post(f"/api/incidents/{iid}/approve", json={"note": "ship it"}).status_code == 200
    d = adm.get(f"/api/incidents/{iid}").json; a = [x for x in d["approvals"] if x["decision"] == "approved"][0]
    assert d["incident"]["approval_status"] == "approved" and a["reviewer"] == "Test Admin" and a["role"] == "admin" and a["note"] == "ship it" and abs(a["ts"] - time.time()) < 30
    assert [x["decision"] for x in d["approvals"]] == ["recommend_approve", "approved"] and not d["actions"]["approve"] and not d["actions"]["reject"]
    assert adm.post(f"/api/incidents/{iid}/approve").status_code == 200 and db.val("SELECT COUNT(*) FROM approvals WHERE decision='approved'") == 1          # idempotent
    assert adm.post(f"/api/incidents/{iid}/reject", json={"note": "changed my mind"}).status_code == 409                # cannot flip a decision silently
def test_reject_sandbox_verified_fix_returns_incident_to_review_and_can_be_rediagnosed():
    iid = resolved_incident(); adm = client_for("admin")
    assert adm.post(f"/api/incidents/{iid}/reject", json={"note": ""}).status_code == 400 and adm.post(f"/api/incidents/{iid}/reject", json={}).status_code == 400
    r = adm.post(f"/api/incidents/{iid}/reject", json={"note": "touches the wrong module"}); assert r.status_code == 200 and r.json["status"] == "NEEDS_REVIEW"
    i = manager.get(iid); assert i["approval_status"] == "rejected" and i["approved"] == 0 and i["resolved_at"] is None and i["verification"] == "rejected by reviewer"
    with pytest.raises(manager.StateError): manager.approve(iid)
    assert "rejected by Test Admin" in " ".join(e["detail"] for e in db.rows("SELECT detail FROM incident_events WHERE event='FIX_REJECTED'"))
    manager.run_all(iid); i = manager.get(iid); assert i["status"] == "RESOLVED" and i["approval_status"] == "pending"      # a new proposal needs a new decision
    assert client_for("admin").post(f"/api/incidents/{iid}/approve").status_code == 200
def test_reject_before_testing_moves_to_needs_review_and_blocks_sandbox():
    iid, _ = manager.report(ZERO); manager.diagnose(iid); assert manager.get(iid)["status"] == "AWAITING_APPROVAL"
    assert client_for("admin").post(f"/api/incidents/{iid}/reject", json={"note": "not convinced"}).status_code == 200
    assert manager.get(iid)["status"] == "NEEDS_REVIEW"
    with pytest.raises(manager.StateError): manager.test_fix(iid)
def test_decisions_need_the_right_state():
    iid, _ = manager.report(ZERO); adm = client_for("admin")
    assert adm.post(f"/api/incidents/{iid}/reject", json={"note": "no fix yet"}).status_code == 409                    # nothing to reject yet
    assert adm.post(f"/api/incidents/{iid}/approve").status_code == 409 and client_for("engineer").post(f"/api/incidents/{iid}/review", json={"recommendation": "approve"}).status_code == 409
    manager.diagnose(iid); assert client_for("engineer").post(f"/api/incidents/{iid}/review", json={"recommendation": "maybe"}).status_code == 409
    assert adm.post(f"/api/incidents/{iid}/approve").status_code == 409                                                  # not yet sandbox-verified
def test_available_actions_follow_role_and_state():
    iid = resolved_incident()
    a, e, v = (client_for(r).get(f"/api/incidents/{iid}").json["actions"] for r in ("admin", "engineer", "viewer"))
    assert a["approve"] and a["reject"] and a["review"] and not e["approve"] and e["review"] and e["comment"] and not any(v.values())
def test_failing_sandbox_reports_each_test(monkeypatch):
    bad = dict(fix_generator.FIXES["ZeroDivisionError"]); bad["new"] = bad["old"]; monkeypatch.setitem(fix_generator.FIXES, "ZeroDivisionError", bad)
    iid, _ = manager.report(ZERO); manager.run_all(iid); assert manager.get(iid)["status"] == "FAILED"
    t = client_for("viewer").get(f"/api/incidents/{iid}").json["tests"][0]
    assert t["failed_count"] >= 1 and t["passed_count"] >= 1 and {x["status"] for x in t["tests"]} >= {"passed", "failed"} and any(x["name"].endswith("test_zero") and x["status"] == "failed" for x in t["tests"])
def test_passing_sandbox_reports_counts_and_records_api():
    iid = resolved_incident(); r = client_for("viewer").get("/api/records/sandbox_tests").json[0]
    assert r["passed_count"] == 3 and r["failed_count"] == 0 and r["skipped_count"] == 0 and len(r["tests"]) == 3

# ---------- production recovery vs sandbox ----------
def test_sandbox_success_is_not_production_recovery(fake, monkeypatch):
    monkeypatch.setenv("SAMPLE_APP_URL", fake.url); fake.paths["/demo/zero"] = 500
    iid = resolved_incident(); i = manager.get(iid); assert i["production_status"] == "not_verified" and i["verification"] == "passed (sandbox)"
    eng = client_for("engineer"); r = eng.post(f"/api/incidents/{iid}/verify-production").json
    assert r["passed"] is False and r["category"] == "still_failing" and r["production_status"] == "still_failing" and r["status"] == "RESOLVED"      # sandbox-resolved, live app still broken
    fake.paths["/demo/zero"] = 200; r = eng.post(f"/api/incidents/{iid}/verify-production").json
    assert r["passed"] is True and manager.get(iid)["production_status"] == "recovered" and [c["status"] for c in r["checks"]] == ["passed", "passed"]
    kinds = {x["kind"] for x in db.rows("SELECT kind FROM test_results WHERE incident_id=?", (iid,))}; assert {"sandbox_tests", "recovery_verification", "production_recovery"} <= kinds
    assert client_for("viewer").post(f"/api/incidents/{iid}/verify-production").status_code == 403
    assert client_for("viewer").get("/api/records/production_recovery").json[0]["category"] == "pass"
def test_production_unreachable(monkeypatch):
    monkeypatch.setenv("SAMPLE_APP_URL", "http://127.0.0.1:9"); iid = resolved_incident()
    r = client_for("engineer").post(f"/api/incidents/{iid}/verify-production").json; assert r["passed"] is False and r["category"] == "unreachable"
def test_production_check_closes_an_incident_that_had_no_sandbox_path(fake, monkeypatch):
    monkeypatch.setenv("SAMPLE_APP_URL", fake.url); iid, _ = manager.report(dict(error_type="RuntimeError", message="boom", file="x.py", function="f", endpoint="/ok")); manager.diagnose(iid)
    assert manager.get(iid)["status"] == "NEEDS_REVIEW"
    client_for("engineer").post(f"/api/incidents/{iid}/verify-production"); i = manager.get(iid)
    assert i["status"] == "RESOLVED" and i["verification"] == "recovered (production)" and i["production_status"] == "recovered"
def test_hostile_endpoint_is_not_requested(fake, monkeypatch):
    from verification import production
    for bad in ("http://evil.example/x", "//evil.example", "/../etc/passwd", "no-slash", "/a b", "/x\r\nHost: evil"): assert production.safe_endpoint(bad) is None
    assert production.safe_endpoint("/api/average?v=1") is None and production.safe_endpoint("/demo/zero") == "/demo/zero"
def test_outage_incident_closes_itself_when_health_returns(fake, monkeypatch):
    monkeypatch.setattr(retry.time, "sleep", lambda s: None); monkeypatch.setenv("SAMPLE_APP_URL", fake.url); mon = Monitor(check_health=True)
    fake.health = 500; (iid, created), = mon.scan(); assert created and manager.get(iid)["status"] == "DETECTED"
    fake.health = 200; mon.scan(); i = manager.get(iid)
    assert i["status"] == "RESOLVED" and i["production_status"] == "recovered" and i["verification"] == "recovered (production)"
    assert [e["event"] for e in manager_events(iid)][-1] == "AUTO_RECOVERED"
    fake.health = 500; (iid2, created2), = mon.scan(); assert created2 and iid2 != iid                      # a later outage is a NEW incident
def test_auto_recover_can_be_switched_off(fake, monkeypatch):
    monkeypatch.setenv("SAMPLE_APP_URL", fake.url); settings_store.update({"auto_recover": False}, "t"); mon = Monitor()
    fake.health = 500; (iid, _), = mon.scan(); fake.health = 200; mon.scan(); assert manager.get(iid)["status"] == "DETECTED"
def manager_events(iid): return db.rows("SELECT * FROM incident_events WHERE incident_id=? ORDER BY id", (iid,))

# ---------- audit log, rate limiting, settings, https ----------
def test_audit_log_records_who_did_what_and_hides_nothing_sensitive():
    from helpers import login, PASSWORD
    iid = resolved_incident(); adm = client_for("admin"); adm.post(f"/api/incidents/{iid}/approve", json={"note": "ok"}); client_for("engineer").post(f"/api/incidents/{iid}/reject", json={"note": "nope"})
    c = flask_app().test_client(); login(c, "admin@example.com", "wrong-Password-1")
    rows = adm.get("/api/audit").json; acts = [(r["action"], r["actor"], r["status"]) for r in rows]
    assert ("POST /api/incidents/<iid>/approve", "admin@example.com", 200) in acts and ("POST /api/incidents/<iid>/reject", "engineer@example.com", 403) in acts      # refusals are logged too
    assert any(a[0] == "auth.login" for a in acts) and any(a[0] == "auth.login_failed" for a in acts)
    assert "Passw0rd" not in str(rows) and "wrong-Password" not in str(rows)
    assert client_for("engineer").get("/api/audit").status_code == 403 and client_for("viewer").get("/api/audit").status_code == 403
    assert len(adm.get("/api/audit?q=approve").json) >= 1 and adm.get("/api/audit?q=%25%25zz").json == []
def test_api_rate_limit_returns_429_with_retry_after(monkeypatch):
    monkeypatch.setenv("DEVGUARD_API_WRITE_LIMIT", "3"); eng = client_for("engineer"); iid, _ = manager.report(ZERO)
    codes = [eng.post(f"/api/incidents/{iid}/comments", json={"body": f"n{i}"}).status_code for i in range(5)]
    assert codes[:3] == [201] * 3 and codes[3:] == [429, 429]
    r = eng.post(f"/api/incidents/{iid}/comments", json={"body": "x"}); assert int(r.headers["Retry-After"]) >= 1 and eng.get("/api/metrics").status_code == 200          # reads have their own budget
def test_runtime_settings_api():
    adm, eng = client_for("admin"), client_for("engineer")
    assert eng.put("/api/settings", json={"values": {"retention_days": 5}}).status_code == 403
    r = adm.put("/api/settings", json={"values": {"retention_days": 5, "monitor_interval_s": 10, "auto_assign": False}}); assert r.status_code == 200
    s = {x["key"]: x for x in r.json["settings"]}; assert s["retention_days"]["value"] == 5 and s["retention_days"]["source"] == "dashboard" and s["auto_assign"]["value"] is False
    import config; assert config.interval() == 10 and adm.get("/api/monitoring").json["interval_s"] == 10
    for bad in ({"retention_days": 0}, {"monitor_interval_s": "fast"}, {"nope": 1}, {"auto_assign": "maybe"}, {"retention_days": True}):
        r = adm.put("/api/settings", json={"values": bad}); assert r.status_code == 400 and r.json["fields"], bad
    assert db.val("SELECT value FROM settings WHERE key='retention_days'") == "5"                                      # a rejected batch changes nothing
    assert adm.delete("/api/settings/retention_days").status_code == 200 and adm.delete("/api/settings/zzz").status_code == 404
    assert {x["key"]: x for x in adm.get("/api/settings").json["runtime_settings"]}["retention_days"]["source"] in ("default", "environment")
def test_https_redirect_is_opt_in(monkeypatch):
    c = flask_app().test_client(); assert c.get("/api/health").status_code == 200
    monkeypatch.setenv("DEVGUARD_FORCE_HTTPS", "1"); r = c.get("/login"); assert r.status_code == 301 and r.headers["Location"].startswith("https://") and c.get("/api/health").status_code == 200
    assert c.get("/login", base_url="https://localhost").status_code == 200
