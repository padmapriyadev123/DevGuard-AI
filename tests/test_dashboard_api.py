"""The read-only endpoints behind the new dashboard pages: real data only, correct empty states, no secrets."""
import time
import pytest
from incidents import manager
from monitoring.monitor import Monitor
from verification import health_check
REC = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/x")
@pytest.fixture
def client():
    from helpers import admin_client; return admin_client()

def test_empty_database_gives_empty_states_not_fake_data(client):
    a = client.get("/api/analytics").json
    assert a["incidents_over_time"] == [] and a["by_status"] == [] and a["response_times"] == [] and a["recovery"]["pct"] is None and a["retry"]["pct"] is None
    m = client.get("/api/monitoring").json
    assert m["history"] == [] and m["retries"] == [] and m["app_health"] == "unknown" and m["last_check_ts"] is None
    for kind in ("diagnoses", "fixes", "sandbox_tests", "recovery_verification"): assert client.get(f"/api/records/{kind}").json == []
def test_unknown_record_kind_is_404_json(client):
    r = client.get("/api/records/passwords"); assert r.status_code == 404 and r.is_json
def test_records_and_analytics_reflect_a_real_lifecycle(client):
    iid, _ = manager.report(REC); manager.run_all(iid)
    d = client.get("/api/records/diagnoses").json[0]; assert d["incident_id"] == iid and d["source"] == "rule-based" and d["confidence"] == 0.9
    f = client.get("/api/records/fixes").json[0]; assert "if not values" in f["new"] and "return sum(values)" in f["old"] and f["diff"].startswith("---")
    s = client.get("/api/records/sandbox_tests").json[0]; assert s["passed"] == 1 and s["category"] == "pass" and "passed" in s["output"]
    r = client.get("/api/records/recovery_verification").json[0]; assert r["passed"] == 1 and "health 200 endpoint 200" in r["output"] and r["incident_status"] == "RESOLVED"
    a = client.get("/api/analytics").json
    assert a["bucket_seconds"] == 60 and sum(p["n"] for p in a["incidents_over_time"]) == 1
    assert {x["status"]: x["n"] for x in a["by_status"]} == {"RESOLVED": 1} and a["by_severity"] == [{"severity": "medium", "n": 1}]
    assert a["recovery"] == {"passed": 1, "total": 1, "pct": 100.0}
def test_monitoring_endpoint_matches_metrics_and_lists_retries(client, monkeypatch):
    from incidents import retry
    monkeypatch.setattr(retry.time, "sleep", lambda s: None)
    monkeypatch.setattr(health_check, "check", lambda url, timeout=2.0: (_ for _ in ()).throw(ConnectionError("refused"))); Monitor().scan()
    m, k = client.get("/api/monitoring").json, client.get("/api/metrics").json
    assert m["app_health"] == k["app_health"] == "down" and m["retry_attempts_total"] == 3
    assert [e["kind"] for e in m["retries"]].count("retry") == 3 and m["history"][0]["kind"] == "health_down"
    assert m["recent_errors"][0]["error_type"] == "ApplicationUnavailable" and m["last_check_ts"] <= time.time()
    monkeypatch.setattr(health_check, "check", lambda url, timeout=2.0: {"ok": True, "status": 200, "ms": 7.5}); Monitor().scan()
    m = client.get("/api/monitoring").json
    assert m["app_health"] == "up" and m["last_response_ms"] == 7.5
    assert [e["kind"] for e in m["history"][:3]] == ["health_up", "health", "health_down"]   # newest first: UP event, the OK check, the earlier DOWN
    assert client.get("/api/analytics").json["retry"] == {"recovered": 0, "exhausted": 1, "pct": 0.0}
def test_settings_never_exposes_secrets(client, monkeypatch):
    monkeypatch.setenv("DEVGUARD_LLM_API_KEY", "sk-SECRET-123"); monkeypatch.setenv("DEVGUARD_LLM_MODEL", "some-model"); monkeypatch.setenv("DEVGUARD_WEBHOOK_URL", "https://hooks.example/SECRET-TOKEN")
    r = client.get("/api/settings"); body = r.get_data(as_text=True); s = r.json
    assert "SECRET" not in body and "some-model" not in body and s["llm_configured"] is True and s["webhook_configured"] is True
    assert s["authentication"].startswith("enabled") and s["editable_in_ui"] is True      # non-secret runtime settings are now editable by an Admin; secrets never are and "ZeroDivisionError" in s["auto_fix_types"]
    monkeypatch.delenv("DEVGUARD_LLM_API_KEY"); assert client.get("/api/settings").json["diagnosis_mode"] == "rule-based only"
