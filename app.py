import json, os, re, time
import requests
from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException
import config
from database import db
import logging_setup, notifications, ratelimit, settings_store
from auth.otp import available as otp_available
from analyzer import ai_diagnosis, stack_analyzer
from incidents import alerts, manager
from incidents import analytics as analytics_mod
from monitoring import apps as apps_mod, metrics as app_metrics
from repair import fix_generator
from monitoring.monitor import Monitor
import auth
from auth import login_required, permission_required
from auth.permissions import permissions_for
from flask import g
from api import incidents_api, admin_api, reports_api

app = Flask(__name__)
db.init()
logging_setup.init_app(app)
auth.init_app(app)            # sessions, CSRF, security headers, /login /register /logout /profile and the user-management API
for _bp in (incidents_api.bp, admin_api.bp, reports_api.bp): app.register_blueprint(_bp)
state = {"mon": None}
ID = re.compile(r"^INC-[0-9A-F]{8}$")
TRIGGERS = {"zero": "/demo/zero", "config": "/demo/config", "db": "/demo/db", "slow": "/demo/slow", "http500": "/demo/http500"}

@app.errorhandler(manager.StateError)
def _state(e): return jsonify(error=str(e)), 409
@app.errorhandler(apps_mod.AppError)
def _apperr(e): return jsonify(error=e.message, fields=e.fields), 400
@app.errorhandler(apps_mod.NotFound)
def _app404(e): return jsonify(error="application not found"), 404
@app.errorhandler(db.DBError)
def _db(e):
    app.logger.error("database error: %s", e)          # details go to the server log only
    return jsonify(error="database error"), 500
@app.errorhandler(HTTPException)
def _http(e): return (jsonify(error=e.name), e.code) if request.path.startswith("/api") else e
@app.errorhandler(Exception)
def _any(e):
    app.logger.exception("unhandled error"); return jsonify(error="internal error"), 500

def valid(iid):
    if not ID.match(iid): return None
    return manager.get(iid)

@app.get("/")
@login_required
def index(): return render_template("index.html", boot=auth.boot_payload())
@app.get("/api/health")
def health(): return jsonify(status="ok", monitoring=bool(state["mon"] and state["mon"].running))

def _health_state(app_id=None):
    """Latest REAL health state, shared by /api/metrics and /api/monitoring so they can never disagree. app_id=None: latest check of any application."""
    w, a = ("AND COALESCE(app_id,?)=?", (apps_mod.default_id(), app_id)) if app_id else ("", ())
    last = db.rows(f"SELECT ts,kind,status_code,response_ms FROM monitoring_events WHERE kind IN ('health','health_down') {w} ORDER BY id DESC LIMIT 1", a)
    running = bool(state["mon"] and state["mon"].running)
    health = "unknown" if not last else ("up" if last[0]["kind"] == "health" and last[0]["status_code"] == 200 else "down")
    age = round(time.time() - last[0]["ts"], 1) if last else None
    stale = bool(last and (not running or age > max(10, 4 * config.interval())))   # latest check is old or monitoring is off
    return dict(app_health=health, health_age_s=age, health_stale=stale, monitoring=running,
                last_check_ts=last[0]["ts"] if last else None, last_response_ms=last[0]["response_ms"] if last else None)

def _rate(a, b): return round(100 * (a or 0) / b, 1) if b else None

@app.get("/api/metrics")
@permission_required("view")
def metrics():
    v = db.val
    ok_t, all_t = v("SELECT SUM(passed=1) FROM test_results WHERE kind='sandbox_tests'"), v("SELECT COUNT(*) FROM test_results WHERE kind='sandbox_tests'")
    ok_v, all_v = v("SELECT SUM(passed=1) FROM test_results WHERE kind='recovery_verification'"), v("SELECT COUNT(*) FROM test_results WHERE kind='recovery_verification'")
    rec, exh = v("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry_recovered'"), v("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry_exhausted'")
    rate = _rate
    return jsonify(
        **_health_state(),
        total=v("SELECT COUNT(*) FROM incidents"),
        active=v("SELECT COUNT(*) FROM incidents WHERE status NOT IN ('RESOLVED','FAILED')"),
        resolved=v("SELECT COUNT(*) FROM incidents WHERE status='RESOLVED'"),
        failed=v("SELECT COUNT(*) FROM incidents WHERE status='FAILED'"),
        needs_review=v("SELECT COUNT(*) FROM incidents WHERE status='NEEDS_REVIEW'"),
        duplicates_suppressed=v("SELECT COALESCE(SUM(occurrence_count-1),0) FROM incidents"),
        avg_response_ms=v("SELECT ROUND(AVG(response_ms),1) FROM monitoring_events WHERE kind='health'"),
        avg_detect_s=v("SELECT ROUND(AVG(created_at-error_ts),4) FROM incidents WHERE error_ts IS NOT NULL AND error_type!='ApplicationUnavailable'"),
        avg_diagnose_s=v("SELECT ROUND(AVG(e2.ts-e1.ts),4) FROM incident_events e1 JOIN incident_events e2 ON e2.id=(SELECT MIN(id) FROM incident_events WHERE incident_id=e1.incident_id AND event='DIAGNOSIS_COMPLETE' AND id>e1.id) WHERE e1.event='INVESTIGATING'"),
        test_success_pct=rate(ok_t, all_t), recovery_success_pct=rate(ok_v, all_v), retry_success_pct=rate(rec, (rec or 0) + (exh or 0)),
        critical_open=v("SELECT COUNT(*) FROM incidents WHERE severity='critical' AND status!='RESOLVED'"),
        unassigned_open=v("SELECT COUNT(*) FROM incidents WHERE assignee_id IS NULL AND status!='RESOLVED'"),
        awaiting_decision=v("SELECT COUNT(*) FROM incidents i WHERE i.status='RESOLVED' AND i.approval_status='pending' AND EXISTS (SELECT 1 FROM proposed_fixes f WHERE f.incident_id=i.id AND f.verified=1)"),
        production_recovered=v("SELECT COUNT(*) FROM incidents WHERE production_status='recovered'"),
        sandbox_only_resolved=v("SELECT COUNT(*) FROM incidents WHERE status='RESOLVED' AND production_status!='recovered'"),
        apps_total=v("SELECT COUNT(*) FROM applications WHERE is_active=1"),
        availability_24h_pct=analytics_mod.availability(None, time.time() - 86400)["pct"],
        mttr=analytics_mod.mttr(None, 0))

INC_COLS = ("i.id,i.fingerprint,i.error_type,i.message,i.file,i.function,i.endpoint,i.severity,i.status,i.occurrence_count,i.retry_count,i.created_at,i.updated_at,i.last_seen,i.error_ts,"
            "i.resolved_at,i.verification,i.approved,i.approval_status,i.production_status,i.production_verified_at,i.escalated,i.escalated_at,i.assignee_id,COALESCE(i.app_id,?) AS app_id")
def _like(s): return "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
@app.get("/api/incidents")
@permission_required("view")
def incidents():
    """All incidents (newest first). Optional server-side filters: status, severity, q, app_id, assignee (me | none | user id)."""
    where, args = [], [apps_mod.default_id()]
    for key, col in (("status", "i.status"), ("severity", "i.severity")):
        vals = [x for x in request.args.get(key, "").split(",") if x]
        if vals: where.append(f"{col} IN ({','.join('?' * len(vals))})"); args += vals
    q = request.args.get("q", "").strip()[:100]
    if q: where.append("(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in ("i.id", "i.error_type", "i.message", "i.file", "i.function", "i.endpoint")) + ")"); args += [_like(q)] * 6
    if request.args.get("app_id", type=int): where.append("COALESCE(i.app_id,?)=?"); args += [apps_mod.default_id(), request.args.get("app_id", type=int)]
    asg = request.args.get("assignee", "")
    if asg == "me": where.append("i.assignee_id=?"); args.append(g.user["id"])
    elif asg == "none": where.append("i.assignee_id IS NULL")
    elif asg.isdigit(): where.append("i.assignee_id=?"); args.append(int(asg))
    sql = (f"SELECT {INC_COLS}, u.full_name AS assignee_name, a.name AS app_name FROM incidents i LEFT JOIN users u ON u.id=i.assignee_id "
           "LEFT JOIN applications a ON a.id=COALESCE(i.app_id,?) " + ("WHERE " + " AND ".join(where) if where else "") + " ORDER BY i.created_at DESC LIMIT 2000")
    return jsonify(db.rows(sql, (args[0], *args)))

def _json_list(v):
    try: x = json.loads(v) if v else []; return x if isinstance(x, list) else []
    except ValueError: return []
def _actions(inc, fix):
    """Which actions THIS user may take on THIS incident now. The UI only mirrors this; every endpoint re-checks permission and state."""
    perms, st, pend, verified = permissions_for(g.user["role"]), inc["status"], inc["approval_status"] == "pending", bool(fix and fix.get("verified", 1))
    return dict(
        diagnose="diagnosis.run" in perms and st in ("DETECTED", "FAILED", "NEEDS_REVIEW"),
        test_fix="sandbox.run" in perms and st == "AWAITING_APPROVAL" and verified,
        verify="recovery.run" in perms and st == "VERIFICATION",
        approve="fixes.approve" in perms and st == "RESOLVED" and pend and verified,
        reject="fixes.approve" in perms and bool(fix) and pend and st in ("AWAITING_APPROVAL", "RESOLVED", "FAILED", "NEEDS_REVIEW"),
        review="fixes.review" in perms and bool(fix) and pend,
        verify_production="recovery.run" in perms, assign="incidents.manage" in perms, comment="incidents.comment" in perms)

@app.get("/api/incidents/<iid>")
@permission_required("view")
def detail(iid):
    inc = valid(iid)
    if not inc: return jsonify(error="invalid or unknown incident id"), 404
    diag, fix = manager.latest("diagnoses", iid), manager.latest("proposed_fixes", iid)
    if diag: diag["evidence"] = _json_list(diag.get("evidence"))
    tests = db.rows("SELECT * FROM test_results WHERE incident_id=? ORDER BY id", (iid,))
    for t in tests: t["tests"] = _json_list(t.pop("tests_json", None))
    parsed = stack_analyzer.parse(inc.get("traceback")); cul = stack_analyzer.culprit(parsed) if parsed["frames"] else None
    inc["app_id"] = inc["app_id"] or apps_mod.default_id()
    return jsonify(incident=inc, diagnosis=diag, fix=fix, tests=tests, events=db.rows("SELECT * FROM incident_events WHERE incident_id=? ORDER BY id", (iid,)),
                   comments=manager.comments(iid), approvals=manager.approvals(iid), actions=_actions(inc, fix),
                   assignee=(db.rows("SELECT id, full_name AS name, role FROM users WHERE id=?", (inc["assignee_id"],)) or [None])[0],
                   application=(lambda a: a and dict(id=a["id"], name=a["name"], base_url=a["base_url"]))(apps_mod.get(inc["app_id"])),
                   stack=dict(exc_type=parsed["exc_type"], exc_message=parsed["exc_message"], frames=parsed["frames"][-12:], culprit=cul))

@app.get("/api/incidents/<iid>/timeline")
@permission_required("view")
def timeline(iid):
    if not valid(iid): return jsonify(error="invalid or unknown incident id"), 404
    return jsonify(db.rows("SELECT * FROM incident_events WHERE incident_id=? ORDER BY id", (iid,)))

@app.post("/api/monitor/start")
@permission_required("monitoring.control")
def mon_start():
    if not state["mon"] or not state["mon"].running: state["mon"] = Monitor()
    state["mon"].start(); return jsonify(monitoring=state["mon"].running)
@app.post("/api/monitor/stop")
@permission_required("monitoring.control")
def mon_stop():
    if state["mon"]: state["mon"].stop()
    return jsonify(monitoring=False)

@app.post("/api/demo/trigger/<kind>")
@permission_required("incidents.manage")
def trigger(kind):
    if kind not in TRIGGERS: return jsonify(error="unknown type", allowed=list(TRIGGERS)), 400
    try: r = requests.get(config.sample_url() + TRIGGERS[kind], timeout=15)
    except requests.RequestException as e: return jsonify(error=f"sample app unreachable: {e}"), 502
    return jsonify(simulated=True, triggered=kind, http_status=r.status_code)

def _action(fn, iid, *a, **kw):
    if not valid(iid): return jsonify(error="invalid or unknown incident id"), 404
    fn(iid, *a, **kw); return jsonify(status=manager.get(iid)["status"])
@app.post("/api/incidents/<iid>/diagnose")
@permission_required("diagnosis.run")
def a_diag(iid): return _action(manager.diagnose, iid)
@app.post("/api/incidents/<iid>/test-fix")
@permission_required("sandbox.run")
def a_test(iid): return _action(manager.test_fix, iid)
@app.post("/api/incidents/<iid>/verify")
@permission_required("recovery.run")
def a_verify(iid): return _action(manager.verify, iid)
@app.post("/api/incidents/<iid>/approve")
@permission_required("fixes.approve")
def a_approve(iid):
    d = request.get_json(silent=True); note = d.get("note", "") if isinstance(d, dict) else ""
    if not isinstance(note, str) or len(note) > 1000: return jsonify(error="note must be text up to 1000 characters"), 400
    g.audit_detail = "fix approved"; return _action(manager.approve, iid, g.user, note)

# ---------- read-only data for the dashboard pages (all values come from the database) ----------
def _app_arg(allow_all=False):
    """?app_id=N (an existing application). Missing -> the default application, or None ('all') when allow_all."""
    raw = request.args.get("app_id", "")
    if raw == "all" and allow_all: return None
    if raw.isdigit() and apps_mod.get(int(raw)): return int(raw)
    return None if allow_all else apps_mod.default_id()
@app.get("/api/monitoring")
@permission_required("view")
def monitoring():
    app_id = _app_arg(); hours = {1: 1, 6: 6, 24: 24, 168: 168}.get(request.args.get("hours", type=int), 1); since = time.time() - hours * 3600
    sc, sa = "COALESCE(app_id,?)=?", (apps_mod.default_id(), app_id)
    ev = db.rows(f"SELECT ts,kind,status_code,response_ms,detail FROM monitoring_events WHERE {sc} ORDER BY id DESC LIMIT 80", sa)
    latest = app_metrics.latest(app_id)
    series = app_metrics.series(app_id, since); totals = app_metrics.totals(app_id, since)
    return jsonify(**_health_state(app_id), interval_s=config.interval(), application=apps_mod.get(app_id), applications=[dict(id=a["id"], name=a["name"], is_default=a["is_default"], is_active=a["is_active"]) for a in apps_mod.list_apps()],
        history=[e for e in ev if e["kind"] in ("health", "health_down", "health_up")][:30],
        retries=[e for e in ev if e["kind"] in ("retry", "retry_recovered", "retry_exhausted")][:15],
        notices=[e for e in ev if e["kind"] in ("malformed_logs", "monitor_error")][:5],
        retry_attempts_total=db.val(f"SELECT COUNT(*) FROM monitoring_events WHERE kind='retry' AND {sc}", sa),
        recent_errors=db.rows("SELECT id,error_type,message,severity,status,occurrence_count,last_seen FROM incidents WHERE COALESCE(app_id,?)=? ORDER BY last_seen DESC LIMIT 8", sa),
        response_series=db.rows(f"SELECT ts,response_ms FROM monitoring_events WHERE kind='health' AND response_ms IS NOT NULL AND ts>=? AND {sc} ORDER BY id DESC LIMIT 600", (since, *sa))[::-1],
        availability=dict(analytics_mod.availability(app_id, since), window_hours=hours),
        metrics=dict(supported=bool(latest), latest=latest, series=series, totals=totals, window_hours=hours),
        system=dict(app_metrics.system_health(), monitor_running=bool(state["mon"] and state["mon"].running)))

@app.get("/api/analytics")
@permission_required("view")
def analytics():
    app_id = _app_arg(allow_all=True); days = max(1, min(365, request.args.get("days", 30, type=int) or 30))
    v = db.val; w, a = ("WHERE COALESCE(app_id,?)=?", (apps_mod.default_id(), app_id)) if app_id else ("", ())
    first = v(f"SELECT MIN(created_at) FROM incidents {w}", a); bucket, series = None, []
    if first:
        span = time.time() - first; bucket = 60 if span < 7200 else 3600 if span < 3 * 86400 else 86400
        series = db.rows(f"SELECT CAST(created_at/? AS INTEGER)*? AS t, COUNT(*) AS n FROM incidents {w} GROUP BY t ORDER BY t", (bucket, bucket, *a))
    rec, exh = v("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry_recovered'") or 0, v("SELECT COUNT(*) FROM monitoring_events WHERE kind='retry_exhausted'") or 0
    ok_v, all_v = v("SELECT SUM(passed=1) FROM test_results WHERE kind='recovery_verification'") or 0, v("SELECT COUNT(*) FROM test_results WHERE kind='recovery_verification'") or 0
    return jsonify(bucket_seconds=bucket, incidents_over_time=series,
        by_status=db.rows(f"SELECT status, COUNT(*) AS n FROM incidents {w} GROUP BY status", a),
        by_severity=db.rows(f"SELECT severity, COUNT(*) AS n FROM incidents {w} GROUP BY severity", a),
        response_times=db.rows("SELECT ts, response_ms FROM (SELECT id,ts,response_ms FROM monitoring_events WHERE kind='health' AND response_ms IS NOT NULL ORDER BY id DESC LIMIT 100) ORDER BY id"),
        recovery=dict(passed=ok_v, total=all_v, pct=_rate(ok_v, all_v)), retry=dict(recovered=rec, exhausted=exh, pct=_rate(rec, rec + exh)),
        summary=analytics_mod.summary(app_id, days))

RECORD_KINDS = ("diagnoses", "fixes", "sandbox_tests", "recovery_verification", "production_recovery", "approvals")
@app.get("/api/records/<kind>")
@permission_required("view")
def records(kind):
    """Newest-first records across ALL incidents, used by the AI Diagnosis / Fixes / Sandbox / Recovery pages."""
    if kind not in RECORD_KINDS: return jsonify(error="unknown record kind", allowed=list(RECORD_KINDS)), 404
    head = "i.id AS incident_id, i.error_type, i.severity, i.status AS incident_status, i.approved, i.message, i.approval_status, i.production_status, i.file AS src_file, i.function AS src_function, i.endpoint AS src_endpoint, "
    if kind == "diagnoses":
        rows = db.rows("SELECT " + head + "d.ts, d.source, d.root_cause, d.solution, d.confidence, d.evidence, d.explanation, d.confidence_note FROM diagnoses d JOIN incidents i ON i.id=d.incident_id ORDER BY d.id DESC LIMIT 100")
    elif kind == "fixes":
        rows = db.rows("SELECT " + head + "f.ts, f.file, f.explanation, f.diff, f.old, f.new, f.endpoint, f.source, f.verified FROM proposed_fixes f JOIN incidents i ON i.id=f.incident_id ORDER BY f.id DESC LIMIT 100")
    elif kind == "approvals":
        rows = db.rows("SELECT " + head + "a.ts, a.reviewer, a.role, a.decision, a.note FROM approvals a JOIN incidents i ON i.id=a.incident_id ORDER BY a.id DESC LIMIT 200")
    else:
        rows = db.rows("SELECT " + head + "t.ts, t.kind, t.passed, t.duration, t.output, t.category, t.passed_count, t.failed_count, t.skipped_count, t.tests_json FROM test_results t JOIN incidents i ON i.id=t.incident_id WHERE t.kind=? ORDER BY t.id DESC LIMIT 100", (kind,))
    for r in rows:
        if "evidence" in r: r["evidence"] = _json_list(r["evidence"])
        if "tests_json" in r: r["tests"] = _json_list(r.pop("tests_json"))
    return jsonify(rows)

@app.get("/api/settings")
@permission_required("settings.manage")
def settings():
    """Active configuration. Secrets are reported only as configured / not configured, never their values."""
    llm = ai_diagnosis.llm_configured()
    return jsonify(monitor_interval_s=config.interval(), sample_app_url=config.sample_url(), llm_configured=llm,
                   diagnosis_mode="LLM (with rule-based fallback)" if llm else "rule-based only",
                   webhook_configured=bool(os.environ.get("DEVGUARD_WEBHOOK_URL")), alert_owners=alerts.OWNERS, default_owner=alerts.owner_for("other"),
                   database_file=os.path.basename(config.db_path()), auto_fix_types=sorted(fix_generator.FIXES),
                   authentication="enabled (sign-in required, role-based access)", editable_in_ui=True,
                   email_verification=dict(available=otp_available(), note="Self-registration needs SMTP (DEVGUARD_SMTP_HOST and DEVGUARD_SMTP_FROM); without it new accounts can only be created by an Admin."), runtime_settings=settings_store.describe(), notification_channels=notifications.configured(), public_url=notifications.public_url() or None,
                   https_enforced=config.force_https(), rate_limit=dict(enabled=ratelimit.enabled()), app_log_file=os.path.basename(logging_setup.app_log_path()))

if not auth.admin_exists():
    print("NOTE: no administrator account exists yet. Create one with:  python create_admin.py")
if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)   # local only; for a network deployment see README (HTTPS + production settings)
