"""Notifications (Slack, Teams, email via a real fake SMTP server, webhook), analytics, downloadable reports, postmortems."""
import socketserver, threading, time
import pytest, requests
import notifications, settings_store
from helpers import client_for
from database import db
from incidents import alerts, analytics, manager, retry

ZERO = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/demo/zero")
class Resp:
    def __init__(self, code=200): self.status_code = code
    def raise_for_status(self):
        if self.status_code >= 400: e = requests.HTTPError("secret-url-token-123"); e.response = self; raise e
@pytest.fixture
def posts(monkeypatch):
    monkeypatch.setattr(retry.time, "sleep", lambda s: None); box = dict(calls=[], code=[200], boom=None)
    def fake(url, **k):
        box["calls"].append((url, k["json"]))
        if box["boom"]: raise box["boom"]
        return Resp(box["code"][min(len(box["calls"]) - 1, len(box["code"]) - 1)])
    monkeypatch.setattr(notifications.requests, "post", fake); return box
def chan(monkeypatch, **env):
    for k, v in env.items(): monkeypatch.setenv(k, v)

def test_slack_teams_webhook_payloads(monkeypatch, posts):
    chan(monkeypatch, DEVGUARD_SLACK_WEBHOOK_URL="https://hooks.slack.test/T/B/TOKEN", DEVGUARD_TEAMS_WEBHOOK_URL="https://teams.test/hook/TOKEN", DEVGUARD_WEBHOOK_URL="https://other.test/TOKEN", DEVGUARD_PUBLIC_URL="https://devguard.example.com/")
    iid, _ = manager.report(dict(error_type="OperationalError", message="no such table: x", file="a.py", function="q", endpoint="/db"))
    by = {u.split("/")[2]: p for u, p in posts["calls"]}
    sl, tm = by["hooks.slack.test"], by["teams.test"]
    assert sl["blocks"][0]["type"] == "header" and iid in sl["blocks"][0]["text"]["text"] and sl["blocks"][2]["elements"][0]["url"] == f"https://devguard.example.com/#incidents/{iid}" and "@database-owner" in sl["text"]
    card = tm["attachments"][0]["content"]; assert tm["type"] == "message" and card["type"] == "AdaptiveCard" and {f["title"] for f in card["body"][1]["facts"]} >= {"Incident", "Severity", "Where"} and card["actions"][0]["type"] == "Action.OpenUrl"
    assert "[HIGH]" in by["other.test"]["content"]
    assert {r["channel"]: r["status"] for r in notifications.history()} == {"slack": "sent", "teams": "sent", "webhook": "sent"}
def test_low_and_medium_incidents_do_not_alert(monkeypatch, posts):
    chan(monkeypatch, DEVGUARD_SLACK_WEBHOOK_URL="https://hooks.slack.test/x"); manager.report(ZERO); assert posts["calls"] == []
def test_unconfigured_channels_are_skipped_not_faked():
    assert alerts.notify("INC-1", dict(ZERO, error_type="KeyError"), "high").startswith("ALERT_SKIPPED") and notifications.configured() == dict(email=False, slack=False, teams=False, webhook=False)
def test_identical_alert_is_suppressed_then_allowed_after_window(monkeypatch, posts):
    chan(monkeypatch, DEVGUARD_SLACK_WEBHOOK_URL="https://hooks.slack.test/x"); rec = dict(ZERO, error_type="KeyError")
    assert alerts.notify("INC-A", rec, "high").startswith("ALERT_SENT") and alerts.notify("INC-A", rec, "high").startswith("ALERT_SUPPRESSED") and len(posts["calls"]) == 1
    assert alerts.notify("INC-B", rec, "high").startswith("ALERT_SENT")                                                # a different incident is not suppressed
    assert alerts.notify("INC-A", rec, "high", "escalated").startswith("ALERT_SENT")                                    # a different kind of alert is not suppressed
    db.run("UPDATE notifications_log SET ts=ts-7200"); assert alerts.notify("INC-A", rec, "high").startswith("ALERT_SENT")
    settings_store.update({"alert_dedupe_minutes": 0}, "t"); assert alerts.notify("INC-A", rec, "high").startswith("ALERT_SENT")
def test_retry_then_failure_is_logged_without_leaking_the_url_token(monkeypatch, posts):
    chan(monkeypatch, DEVGUARD_SLACK_WEBHOOK_URL="https://hooks.slack.test/T/B/SECRETTOKEN"); posts["boom"] = requests.ConnectionError("HTTPSConnectionPool(host='hooks.slack.test'): url: /T/B/SECRETTOKEN")
    out = alerts.notify("INC-A", dict(ZERO, error_type="KeyError"), "high"); row = db.rows("SELECT * FROM notifications_log")[0]
    assert out.startswith("ALERT_FAILED") and len(posts["calls"]) == 3 and row["attempts"] == 3 and row["status"] == "failed" and row["payload"]
    assert "SECRETTOKEN" not in str(db.rows("SELECT * FROM notifications_log")) + out and "SECRETTOKEN" not in str(client_for("admin").get("/api/notifications").json)
def test_failed_alert_is_retried_later_and_marked_sent(monkeypatch, posts):
    chan(monkeypatch, DEVGUARD_SLACK_WEBHOOK_URL="https://hooks.slack.test/x"); posts["boom"] = requests.ConnectionError("down")
    alerts.notify("INC-A", dict(ZERO, error_type="KeyError"), "high"); assert notifications.retry_failed() == 0               # too soon
    db.run("UPDATE notifications_log SET ts=ts-120"); posts["boom"] = None; assert notifications.retry_failed() == 1
    r = db.rows("SELECT * FROM notifications_log")[0]; assert r["status"] == "sent" and r["attempts"] == 4 and r["payload"] is None and notifications.retry_failed() == 0
def test_permanent_http_error_is_not_retried(monkeypatch, posts):
    chan(monkeypatch, DEVGUARD_SLACK_WEBHOOK_URL="https://hooks.slack.test/x"); posts["code"] = [404]
    alerts.notify("INC-A", dict(ZERO, error_type="KeyError"), "high"); r = db.rows("SELECT * FROM notifications_log")[0]
    assert len(posts["calls"]) == 1 and r["status"] == "failed" and r["detail"] == "HTTP 404 from the endpoint"
def test_server_error_is_retried_until_it_works(monkeypatch, posts):
    chan(monkeypatch, DEVGUARD_SLACK_WEBHOOK_URL="https://hooks.slack.test/x"); posts["code"] = [503, 503, 200]
    assert alerts.notify("INC-A", dict(ZERO, error_type="KeyError"), "high").startswith("ALERT_SENT") and db.rows("SELECT attempts FROM notifications_log")[0]["attempts"] == 3
def test_incident_detection_survives_a_broken_alert_channel(monkeypatch, posts):
    chan(monkeypatch, DEVGUARD_SLACK_WEBHOOK_URL="https://hooks.slack.test/x"); posts["boom"] = RuntimeError("kaboom")
    iid, created = manager.report(dict(ZERO, error_type="KeyError", message="'Y'")); assert created and manager.get(iid) and "ALERT_FAILED" in db.val("SELECT detail FROM incident_events WHERE event='ALERT'")

class FakeSMTP:
    def __init__(self):
        self.messages = []; box = self
        class H(socketserver.StreamRequestHandler):
            def handle(self):
                w = lambda s: (self.wfile.write(s.encode() + b"\r\n"), self.wfile.flush()); w("220 fake"); data = None
                while True:
                    line = self.rfile.readline().decode(errors="replace")
                    if not line: return
                    c = line[:4].upper()
                    if c in ("EHLO", "HELO"): w("250 ok")
                    elif c in ("MAIL", "RCPT", "RSET", "NOOP"): w("250 ok")
                    elif c == "DATA":
                        w("354 go"); buf = []
                        while True:
                            l = self.rfile.readline().decode(errors="replace")
                            if l == ".\r\n": break
                            buf.append(l)
                        box.messages.append("".join(buf)); w("250 queued")
                    elif c == "QUIT": w("221 bye"); return
                    else: w("500 ?")
        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H); self.srv.daemon_threads = True; self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
    def close(self): self.srv.shutdown(); self.srv.server_close()
def test_email_is_really_delivered_over_smtp_and_header_injection_is_blocked(monkeypatch):
    s = FakeSMTP()
    try:
        chan(monkeypatch, DEVGUARD_SMTP_HOST="127.0.0.1", DEVGUARD_SMTP_PORT=str(s.port), DEVGUARD_SMTP_TLS="none", DEVGUARD_SMTP_FROM="devguard@example.com", DEVGUARD_SMTP_TO="a@example.com, b@example.com")
        for k in ("DEVGUARD_SMTP_USER", "DEVGUARD_SMTP_PASSWORD"): monkeypatch.delenv(k, raising=False)      # FakeSMTP has no AUTH; never inherit the developer's real .env (Gmail) login
        iid, _ = manager.report(dict(error_type="KeyError", message="x\r\nBcc: attacker@evil.test", file="a.py", function="f\r\nBcc: z@evil.test", endpoint="/x"))
        assert len(s.messages) == 1 and db.rows("SELECT status FROM notifications_log")[0]["status"] == "sent"
        head, _, body = s.messages[0].partition("\r\n\r\n"); head = head.lower()
        assert f"[devguard] {iid}".lower() in head and "to: a@example.com, b@example.com" in head and not any(l.startswith("bcc:") for l in head.splitlines()) and "[HIGH]" in body
    finally: s.close()
def test_email_failure_is_logged_without_credentials(monkeypatch):
    chan(monkeypatch, DEVGUARD_SMTP_HOST="127.0.0.1", DEVGUARD_SMTP_PORT="9", DEVGUARD_SMTP_TLS="none", DEVGUARD_SMTP_FROM="d@example.com", DEVGUARD_SMTP_TO="a@example.com", DEVGUARD_SMTP_USER="u", DEVGUARD_SMTP_PASSWORD="HUNTER2"); monkeypatch.setattr(retry.time, "sleep", lambda s: None)
    manager.report(dict(error_type="KeyError", message="x", file="a.py", function="f", endpoint="/x")); r = db.rows("SELECT * FROM notifications_log")[0]
    assert r["status"] == "failed" and r["attempts"] == 3 and "HUNTER2" not in str(db.rows("SELECT * FROM notifications_log"))
def test_notifications_api_rbac_and_test_alert(monkeypatch, posts):
    adm = client_for("admin")
    for role in ("engineer", "viewer"): assert client_for(role).get("/api/notifications").status_code == 403 and client_for(role).post("/api/notifications/test").status_code == 403
    assert adm.post("/api/notifications/test").status_code == 400 and adm.post("/api/notifications/test", json={"channel": "fax"}).status_code == 400
    chan(monkeypatch, DEVGUARD_TEAMS_WEBHOOK_URL="https://teams.test/x"); r = adm.post("/api/notifications/test", json={"channel": "teams"}); assert r.status_code == 200 and r.json["results"][0]["status"] == "sent"
    assert adm.post("/api/notifications/test", json={"channel": "teams"}).json["results"][0]["status"] == "sent"      # tests are never suppressed
    assert adm.get("/api/notifications").json["channels"]["teams"] is True

# ---------- analytics / reports / postmortem ----------
def _resolved(created_ago, resolve_after, sev_type=ZERO, prod_after=None):
    iid, _ = manager.report(sev_type); now = time.time(); c = now - created_ago
    db.run("UPDATE incidents SET status='RESOLVED', created_at=?, resolved_at=?, verification='passed (sandbox)', production_status=?, production_verified_at=? WHERE id=?",
           (c, c + resolve_after, "recovered" if prod_after else "not_verified", c + prod_after if prod_after else None, iid)); return iid
def test_mttr_and_totals_are_computed_from_real_timestamps():
    _resolved(1000, 100); _resolved(1000, 300, dict(ZERO, message="other")); _resolved(1000, 50, dict(ZERO, message="third"), prod_after=500); manager.report(dict(error_type="KeyError", message="open", file="a", function="f", endpoint="/"))
    s = analytics.summary(None, 30); t, m = s["totals"], s["mttr"]
    assert t["total"] == 4 and t["resolved"] == 3 and t["unresolved"] == 1 and t["resolved_production"] == 1 and t["resolved_sandbox_only"] == 2
    assert m["sandbox_s"] == 150.0 and m["production_s"] == 500.0 and m["resolved_count"] == 3                          # all three carry the sandbox label: (100+300+50)/3
def test_availability_counts_up_and_down_checks():
    now = time.time()
    for code in (200, 200, 200, 500): db.run("INSERT INTO monitoring_events(ts,kind,status_code,response_ms,detail) VALUES(?,?,?,?,?)", (now, "health", code, 5, ""))
    db.run("INSERT INTO monitoring_events(ts,kind,detail) VALUES(?,?,?)", (now, "health_down", "DOWN: health returned HTTP 500"))               # paired with the 500 row: not double counted
    db.run("INSERT INTO monitoring_events(ts,kind,detail) VALUES(?,?,?)", (now, "health_down", "DOWN: health check failed after 3 retries: refused"))   # no answer at all: counts
    a = analytics.availability(None, now - 60); assert a == dict(pct=60.0, checks=5, up_checks=3, down_checks=2)
    assert analytics.availability(None, now + 10)["pct"] is None                                                         # no data -> unknown, not 100%
def test_top_errors_and_trend():
    for _ in range(4): manager.report(ZERO)
    manager.report(dict(error_type="KeyError", message="k", file="a", function="f", endpoint="/")); s = analytics.summary(None, 30)
    assert s["top_errors"][0]["error_type"] == "ZeroDivisionError" and s["top_errors"][0]["occurrences"] == 4 and s["trend"][0]["total"] == 2 and s["totals"]["duplicates_suppressed"] == 3
def test_analytics_api_shape_and_viewer_access():
    manager.report(ZERO); j = client_for("viewer").get("/api/analytics?days=7").json
    assert j["summary"]["window_days"] == 7 and {"totals", "mttr", "availability", "by_severity", "trend", "top_errors", "health_checks"} <= set(j["summary"]) and "incidents_over_time" in j
    assert client_for("viewer").get("/api/analytics?days=abc").json["summary"]["window_days"] == 30
def test_csv_report_downloads_and_formula_injection_guard():
    manager.report(dict(error_type="KeyError", message="=HYPERLINK(\"http://evil\",\"x\")", file="a.py", function="f", endpoint="/x")); v = client_for("viewer")
    r = v.get("/api/reports/incidents.csv"); text = r.get_data(as_text=True)
    assert r.status_code == 200 and r.mimetype == "text/csv" and "attachment" in r.headers["Content-Disposition"] and ".csv" in r.headers["Content-Disposition"]
    assert text.splitlines()[0].startswith("incident,detected_at,severity") and "'=HYPERLINK" in text and ",=HYPERLINK" not in text
    assert v.get("/api/reports/summary.csv").get_data(as_text=True).startswith("metric,value") and isinstance(v.get("/api/reports/summary.json").json["totals"], dict) and isinstance(v.get("/api/reports/incidents.json").json, list)
    assert v.get("/api/reports/secrets.csv").status_code == 404 and v.get("/api/reports/incidents.xml").status_code == 404
    from flask import Flask; assert flask_client_anon().get("/api/reports/incidents.csv").status_code in (401, 302)
def flask_client_anon():
    from helpers import flask_app; return flask_app().test_client()
def test_postmortem_contains_only_recorded_facts():
    iid, _ = manager.report(dict(ZERO, traceback='Traceback (most recent call last):\n  File "/srv/app.py", line 8, in calculate_average\n    return sum(v) / len(v)\nZeroDivisionError: division by zero\n'))
    manager.run_all(iid); eng = client_for("engineer"); eng.post(f"/api/incidents/{iid}/comments", json={"body": "Checked the input source."}); client_for("admin").post(f"/api/incidents/{iid}/approve", json={"note": "good"})
    r = client_for("viewer").get(f"/api/incidents/{iid}/postmortem"); md = r.get_data(as_text=True)
    for part in ("# Postmortem: " + iid, "## Timeline (UTC)", "## Root cause analysis", "```diff", "Checked the input source.", "approved", "**To be completed**", "sandbox only", "return sum(v) / len(v)"): assert part in md, part
    assert "live application verified" not in md and r.mimetype == "text/markdown"
    assert "attachment" in client_for("viewer").get(f"/api/incidents/{iid}/postmortem?download=1").headers["Content-Disposition"] and "markdown" in client_for("viewer").get(f"/api/incidents/{iid}/postmortem?format=json").json
    assert client_for("viewer").get("/api/incidents/INC-BAD/postmortem").status_code == 404
