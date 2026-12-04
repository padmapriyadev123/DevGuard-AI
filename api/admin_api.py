"""Administration: monitored applications, runtime settings, alert delivery log, audit log."""
import os, time
from flask import Blueprint, g, jsonify, request
import audit, notifications, settings_store
from api import body, int_arg
from auth import permission_required
from database import db
from monitoring import apps
bp = Blueprint("admin_api", __name__)

def _app_status(a):
    last = db.rows("SELECT ts,kind,status_code,response_ms FROM monitoring_events WHERE kind IN ('health','health_down') AND COALESCE(app_id,?)=? ORDER BY id DESC LIMIT 1", (apps.default_id(), a["id"]))
    st = "unknown" if not last else ("up" if last[0]["kind"] == "health" and last[0]["status_code"] == 200 else "down")
    open_inc = db.val("SELECT COUNT(*) FROM incidents WHERE COALESCE(app_id,?)=? AND status!='RESOLVED'", (apps.default_id(), a["id"]))
    return dict(a, health=st, last_check_ts=last[0]["ts"] if last else None, last_response_ms=last[0]["response_ms"] if last else None, open_incidents=open_inc)
@bp.get("/api/applications")
@permission_required("view")
def applications_list(): return jsonify([_app_status(a) for a in apps.list_apps()])
@bp.post("/api/applications")
@permission_required("applications.manage")
def applications_create():
    a = apps.create(body()); g.audit_detail = f"created {a['name']} -> {a['base_url']}"; return jsonify(_app_status(a)), 201
@bp.patch("/api/applications/<int:app_id>")
@permission_required("applications.manage")
def applications_update(app_id):
    a = apps.update(app_id, body()); g.audit_detail = f"updated {a['name']}"; return jsonify(_app_status(a))
@bp.delete("/api/applications/<int:app_id>")
@permission_required("applications.manage")
def applications_delete(app_id): apps.delete(app_id); return jsonify(deleted=True)

@bp.put("/api/settings")
@permission_required("settings.manage")
def settings_update():
    vals = body().get("values")
    if not isinstance(vals, dict) or not vals: return jsonify(error="Send {\"values\": {name: value}}."), 400
    try: clean = settings_store.update(vals, g.user["email"])
    except settings_store.SettingError as e: return jsonify(error="Some settings are invalid.", fields=e.args[0] if isinstance(e.args[0], dict) else {}), 400
    g.audit_detail = "changed " + ", ".join(f"{k}={v}" for k, v in clean.items()); return jsonify(settings=settings_store.describe())
@bp.delete("/api/settings/<key>")
@permission_required("settings.manage")
def settings_reset(key):
    try: settings_store.reset(key)
    except settings_store.SettingError: return jsonify(error="unknown setting"), 404
    g.audit_detail = f"reset {key}"; return jsonify(settings=settings_store.describe())

@bp.get("/api/notifications")
@permission_required("notifications.manage")
def notifications_list(): return jsonify(channels=notifications.configured(), history=notifications.history(int_arg("limit", 100, 1, 500)))
@bp.post("/api/notifications/test")
@permission_required("notifications.manage")
def notifications_test():
    ch = body().get("channel")
    if ch is not None and ch not in notifications.SENDERS: return jsonify(error="unknown channel"), 400
    if not any(v for k, v in notifications.configured().items() if not ch or k == ch): return jsonify(error="That channel is not configured. Set its environment variables first.", results=[]), 400
    m = notifications.build("test", None, "low", "DevGuard test alert", {"Sent by": g.user["full_name"], "Time": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())})
    res = notifications.dispatch(m, only=ch, force=True); g.audit_detail = "test alert " + ",".join(f"{r['channel']}={r['status']}" for r in res)
    return jsonify(results=res)

@bp.get("/api/audit")
@permission_required("audit.view")
def audit_list():
    return jsonify(audit.recent(int_arg("limit", 100, 1, 500), request.args.get("q", "")[:100], request.args.get("action", "")[:60], int_arg("offset", 0, 0, 10**7)))
