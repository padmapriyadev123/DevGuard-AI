"""Applications registry, metrics history, multi-app monitoring, stack-trace analysis and the diagnosis engine (rules + LLM)."""
import json, time
import pytest
from fakeapp import FakeApp
from helpers import client_for
from database import db
from analyzer import ai_diagnosis, stack_analyzer
from incidents import manager, retry
from monitoring import apps, metrics
from monitoring.monitor import Monitor

TB = '''Traceback (most recent call last):
  File "/x/site-packages/flask/app.py", line 917, in full_dispatch_request
    rv = self.dispatch_request()
  File "/srv/app/app.py", line 52, in zero
    def zero(): return jsonify(average=calculate_average([]))
  File "/srv/app/app.py", line 8, in calculate_average
    return sum(values) / len(values)
ZeroDivisionError: division by zero
'''
REC = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/demo/zero")

@pytest.fixture
def fake():
    f = FakeApp(); yield f; f.close()

# ---------- applications registry ----------
def test_default_app_follows_environment(monkeypatch):
    monkeypatch.setenv("SAMPLE_APP_URL", "http://127.0.0.1:7777")
    a = apps.list_apps()[0]; assert a["is_default"] == 1 and a["base_url"] == "http://127.0.0.1:7777" and a["metrics_path"] == "/metrics"
def test_application_validation():
    for bad in (dict(name="x", base_url="http://a.b"), dict(name="Good", base_url="ftp://a.b"), dict(name="Good", base_url="http://u:p@a.b"), dict(name="Good", base_url="http://a.b/?q=1"),
                dict(name="Good", base_url="http://169.254.169.254"), dict(name="Good", base_url="http://a.b", health_path="health"), dict(name="Good", base_url="http://a.b", health_path="/../etc"),
                dict(name="Good", base_url="http://a.b", log_path="relative.log")):
        with pytest.raises(apps.AppError): apps.create(bad)
    a = apps.create(dict(name="Billing", base_url="http://127.0.0.1:9/", metrics_path="/metrics")); assert a["base_url"] == "http://127.0.0.1:9"
    with pytest.raises(apps.AppError): apps.create(dict(name="billing", base_url="http://127.0.0.1:9"))        # duplicate name, case-insensitive
def test_default_app_cannot_be_deleted_or_readdressed():
    d = apps.list_apps()[0]
    with pytest.raises(apps.AppError): apps.delete(d["id"])
    with pytest.raises(apps.AppError, match="environment"): apps.update(d["id"], dict(base_url="http://evil.example"))
    assert apps.update(d["id"], dict(is_active=False))["is_active"] == 0
def test_applications_api_rbac():
    ok = dict(name="Orders", base_url="http://127.0.0.1:9")
    assert client_for("admin").post("/api/applications", json=ok).status_code == 201
    for role in ("engineer", "viewer"):
        c = client_for(role); assert c.post("/api/applications", json={**ok, "name": "Other"}).status_code == 403 and c.get("/api/applications").status_code == 200
    r = client_for("admin").post("/api/applications", json=dict(name="Bad", base_url="javascript:alert(1)")); assert r.status_code == 400 and "base_url" in r.json["fields"]

# ---------- metrics ----------
def test_metrics_counters_survive_restart_and_report_error_rate():
    a = apps.list_apps()[0]["id"]; t = time.time()
    for i, (req, err, pid) in enumerate([(100, 2, 1), (200, 4, 1), (50, 1, 2), (150, 3, 2)]):      # pid change = restart: counters start again
        metrics.store(a, dict(cpu_pct=None, mem_pct=None, mem_mb=None, requests_total=req, errors_total=err, avg_latency_ms=1, p95_latency_ms=2, uptime_s=1, db_ok=1, pid=pid), now=t + i)
    tot = metrics.totals(a, t - 1); assert tot["requests"] == 100 + 50 + 100 and tot["errors"] == 2 + 1 + 2 and tot["error_rate_pct"] == round(100 * 5 / 250, 2)
def test_metrics_fetch_validation(fake):
    a = apps.create(dict(name="M1", base_url=fake.url, metrics_path="/metrics")); m = metrics.fetch(a); assert m["cpu_pct"] == 3.5 and m["db_ok"] == 1 and m["pid"] == 4242
    fake.metrics_on = False; assert metrics.fetch(a) is None                                          # 404 -> "not supported", nothing invented
    assert metrics.fetch(dict(a, metrics_path=None)) is None
def test_prune_removes_only_old_rows():
    a = apps.list_apps()[0]["id"]; old = time.time() - 40 * 86400
    metrics.store(a, dict(cpu_pct=1, mem_pct=1, mem_mb=1, requests_total=1, errors_total=0, avg_latency_ms=1, p95_latency_ms=1, uptime_s=1, db_ok=1, pid=1), now=old)
    metrics.store(a, dict(cpu_pct=1, mem_pct=1, mem_mb=1, requests_total=2, errors_total=0, avg_latency_ms=1, p95_latency_ms=1, uptime_s=1, db_ok=1, pid=1))
    metrics.prune(30); assert db.val("SELECT COUNT(*) FROM metrics_samples") == 1

# ---------- multi-application monitoring with a real HTTP server ----------
def test_monitor_samples_metrics_and_separates_apps(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(retry.time, "sleep", lambda s: None); monkeypatch.setenv("SAMPLE_APP_URL", "http://127.0.0.1:9")      # default app is down
    log2 = tmp_path / "billing.log"
    b = apps.create(dict(name="Billing", base_url=fake.url, metrics_path="/metrics", log_path=str(log2)))
    mon = Monitor(); res = mon.scan()
    assert len(res) == 1 and manager.get(res[0][0])["error_type"] == "ApplicationUnavailable"                          # only the default app is down
    assert db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='health' AND app_id=? AND status_code=200", (b["id"],)) == 1
    assert db.val("SELECT COUNT(*) FROM metrics_samples WHERE app_id=?", (b["id"],)) == 1 and metrics.latest(b["id"])["requests_total"] == 0
    rec = dict(error_type="ZeroDivisionError", message="m", file="app.py", function="f", endpoint="/x", level="ERROR", traceback=TB)
    with open(log2, "a") as f: f.write(json.dumps(rec) + "\n")
    inc = next(i for i in (manager.get(x) for x, _ in mon.scan()) if i["error_type"] == "ZeroDivisionError")
    assert inc["app_id"] == b["id"] and "Traceback" in inc["traceback"] and inc["severity"] == "medium"
    d1, _ = manager.report(REC); d2, _ = manager.report(REC, app_id=b["id"]); assert d1 != d2                           # same error, different app = different incident
def test_monitoring_api_returns_real_metrics(fake, monkeypatch):
    monkeypatch.setenv("SAMPLE_APP_URL", fake.url); mon = Monitor(); mon.scan(); fake.requests, fake.errors = 40, 4; mon.scan()
    j = client_for("viewer").get("/api/monitoring?hours=1").json
    assert j["app_health"] == "up" and j["metrics"]["supported"] and j["metrics"]["latest"]["requests_total"] == 40 and j["metrics"]["totals"]["error_rate_pct"] == 10.0
    assert j["availability"]["pct"] == 100.0 and j["system"]["db_ok"] is True and len(j["response_series"]) == 2
def test_app_without_metrics_is_reported_as_unsupported(fake, monkeypatch):
    fake.metrics_on = False; monkeypatch.setenv("SAMPLE_APP_URL", fake.url); Monitor().scan()
    j = client_for("viewer").get("/api/monitoring").json; assert j["metrics"]["supported"] is False and j["metrics"]["latest"] is None

# ---------- stack traces and the rule engine ----------
def test_stack_trace_parsing_finds_application_frame():
    p = stack_analyzer.parse(TB); c = stack_analyzer.culprit(p)
    assert p["exc_type"] == "ZeroDivisionError" and c["func"] == "calculate_average" and c["line"] == 8 and p["frames"][0]["is_library"] and not c["is_library"]
    assert "can be zero" in stack_analyzer.describe_code(c["code"])
def test_secrets_are_redacted_everywhere():
    assert "hunter2" not in stack_analyzer.redact("password=hunter2 api_key: abc123") and "abc123" not in stack_analyzer.redact("api_key: abc123")
    iid, _ = manager.report({**REC, "traceback": TB + "\npassword=hunter2"}); assert "hunter2" not in manager.get(iid)["traceback"]
def test_traceback_raises_confidence_and_adds_evidence():
    no_tb, with_tb = ai_diagnosis.diagnose(REC), ai_diagnosis.diagnose({**REC, "traceback": TB})
    assert no_tb["confidence"] == 0.9 and with_tb["confidence"] > no_tb["confidence"] and with_tb["source"] == "rule-based"
    assert any("app.py:8" in e for e in with_tb["evidence"]) and any("No stack trace" in e for e in no_tb["evidence"]) and "not a statistical probability" in with_tb["confidence_note"]
def test_unknown_error_gets_low_confidence_and_says_so():
    d = ai_diagnosis.diagnose(dict(error_type="WeirdError", message="x", file="a.py", function="f", endpoint="/")); assert d["confidence"] == 0.3 and "no specific rule" in d["explanation"] and d["severity"] == "medium"
@pytest.mark.parametrize("etype,sev", [("MemoryError", "critical"), ("ModuleNotFoundError", "high"), ("IndexError", "medium"), ("ConnectionRefusedError", "high")])
def test_generic_python_errors_have_rules(etype, sev): assert ai_diagnosis.severity(etype) == sev and etype in ai_diagnosis.RULES
def test_diagnosis_persists_evidence_and_api_returns_it():
    iid, _ = manager.report({**REC, "traceback": TB}); manager.diagnose(iid)
    j = client_for("viewer").get(f"/api/incidents/{iid}").json
    assert isinstance(j["diagnosis"]["evidence"], list) and j["diagnosis"]["evidence"] and j["stack"]["culprit"]["func"] == "calculate_average" and j["diagnosis"]["confidence_note"]

# ---------- optional LLM ----------
class _R:
    status_code = 200
    def __init__(self, text): self.text = text
    def raise_for_status(self): pass
    def json(self): return {"content": [{"text": self.text}]}
def _llm_env(monkeypatch): monkeypatch.setenv("DEVGUARD_LLM_API_KEY", "k"); monkeypatch.setenv("DEVGUARD_LLM_MODEL", "m"); monkeypatch.setattr(retry.time, "sleep", lambda s: None)
LLM_OK = json.dumps(dict(root_cause="Likely an empty list.", explanation="len() is 0.", evidence=["line 8 divides by len(values)"], solution="Guard it.", confidence=0.8,
                         suggested_patch=dict(file="mod.py", old="return a / b", new="return a / b if b else 0", explanation="guard")))
def test_llm_result_is_labelled_and_sent_without_secrets(monkeypatch):
    _llm_env(monkeypatch); sent = {}
    monkeypatch.setattr(ai_diagnosis.requests, "post", lambda url, **k: sent.update(k) or _R("```json\n" + LLM_OK + "\n```"))
    d = ai_diagnosis.diagnose({**REC, "traceback": TB + "\ntoken=SECRETTOKEN"})
    assert d["source"] == "llm" and d["confidence"] == 0.8 and "not calibrated" in d["confidence_note"] and d["suggested_patch"]["file"] == "mod.py"
    assert "SECRETTOKEN" not in json.dumps(sent["json"]) and any(e.startswith("Model reasoning") for e in d["evidence"]) and any("app.py:8" in e for e in d["evidence"])
@pytest.mark.parametrize("reply", ["not json at all", '{"root_cause": ""}', '{"x":1}'])
def test_unusable_llm_reply_falls_back_and_says_so(monkeypatch, reply):
    _llm_env(monkeypatch); monkeypatch.setattr(ai_diagnosis.requests, "post", lambda *a, **k: _R(reply))
    d = ai_diagnosis.diagnose(REC); assert d["source"] == "rule-based" and any("language model is configured" in e for e in d["evidence"])
def test_llm_patch_is_stored_unverified_and_never_sandbox_run(monkeypatch):
    _llm_env(monkeypatch); monkeypatch.setattr(ai_diagnosis.requests, "post", lambda *a, **k: _R(LLM_OK))
    iid, _ = manager.report(dict(error_type="WeirdError", message="m", file="mod.py", function="f", endpoint="/w")); manager.diagnose(iid)
    fix = manager.latest("proposed_fixes", iid); assert fix["source"] == "llm" and fix["verified"] == 0 and manager.get(iid)["status"] == "NEEDS_REVIEW"
    for fn in (manager.test_fix, manager.approve):
        with pytest.raises(manager.StateError): fn(iid)
    j = client_for("admin").get(f"/api/incidents/{iid}").json["actions"]; assert not j["test_fix"] and not j["approve"] and j["reject"]
def test_llm_patch_with_traversal_path_is_dropped():
    bad = json.dumps(dict(root_cause="x", suggested_patch=dict(file="../../etc/passwd", old="a", new="b"))); assert ai_diagnosis._parse_llm(bad)["suggested_patch"] is None
