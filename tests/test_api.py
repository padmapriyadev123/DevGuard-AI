import pytest
@pytest.fixture
def client():
    from helpers import admin_client
    return admin_client()
REC = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/x")

def test_health_metrics_dashboard(client):
    assert client.get("/api/health").json["status"] == "ok"
    m = client.get("/api/metrics").json
    assert m["total"] == 0 and "avg_detect_s" in m and "avg_diagnose_s" in m
    assert b"DevGuard" in client.get("/").data
def test_validation_and_json_errors(client):
    assert client.get("/api/incidents/xyz").status_code == 404
    assert client.get("/api/incidents/INC-AAAAAAAA/timeline").status_code == 404
    assert client.post("/api/demo/trigger/nope").status_code == 400
    r = client.get("/api/monitor/start"); assert r.status_code == 405 and r.is_json
def test_sample_app_unreachable_is_502(client, monkeypatch):
    monkeypatch.setenv("SAMPLE_APP_URL", "http://127.0.0.1:9")
    assert client.post("/api/demo/trigger/zero").status_code == 502
def test_wrong_state_is_409_and_full_flow_via_api(client):
    from incidents import manager
    iid, _ = manager.report(REC)
    assert client.post(f"/api/incidents/{iid}/test-fix").status_code == 409
    for step, expected in (("diagnose", "AWAITING_APPROVAL"), ("test-fix", "VERIFICATION"), ("verify", "RESOLVED"), ("approve", "RESOLVED")):
        r = client.post(f"/api/incidents/{iid}/{step}"); assert r.status_code == 200 and r.json["status"] == expected, r.json
    d = client.get(f"/api/incidents/{iid}").json
    assert d["incident"]["approved"] == 1 and len(d["tests"]) == 2 and d["fix"]["diff"]
    assert [e["event"] for e in client.get(f"/api/incidents/{iid}/timeline").json][-2:] == ["RESOLVED", "DEVELOPER_APPROVED"]
    m = client.get("/api/metrics").json; assert m["resolved"] == 1 and m["test_success_pct"] == 100.0
def test_database_failure_gives_generic_500(client, monkeypatch):
    from database import db
    monkeypatch.setattr(db, "rows", lambda *a, **k: (_ for _ in ()).throw(db.DBError("secret path C:\\private\\x.db")))
    r = client.get("/api/incidents"); assert r.status_code == 500 and r.is_json and "secret" not in r.get_data(as_text=True)
def test_unexpected_error_gives_generic_500(client, monkeypatch):
    from incidents import manager
    iid, _ = manager.report(REC); monkeypatch.setattr(manager.ai_diagnosis, "diagnose", lambda i: 1 / 0)
    r = client.post(f"/api/incidents/{iid}/diagnose"); assert r.status_code == 500 and "division" not in r.get_data(as_text=True)
    assert manager.get(iid)["status"] == "NEEDS_REVIEW"
