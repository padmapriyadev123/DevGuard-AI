"""Downloadable reports (CSV / JSON), generated from stored data."""
import csv, io, json, time
from flask import Blueprint, Response, jsonify, request
from api import int_arg
from auth import permission_required
from database import db
from incidents import analytics
from monitoring import apps
bp = Blueprint("reports_api", __name__)

def _cell(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s       # spreadsheet formula injection guard
def _csv(header, rows):
    out = io.StringIO(); w = csv.writer(out); w.writerow(header)
    for r in rows: w.writerow([_cell(c) for c in r])
    return out.getvalue()
def _iso(ts): return "" if not ts else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))
def _download(data, fmt, name):
    mime = "text/csv; charset=utf-8" if fmt == "csv" else "application/json"
    r = Response(data, mimetype=mime); r.headers["Content-Disposition"] = f'attachment; filename="devguard-{name}-{time.strftime("%Y%m%d", time.gmtime())}.{fmt}"'; return r

@bp.get("/api/reports/<name>.<fmt>")
@permission_required("view")
def report(name, fmt):
    if name not in ("incidents", "summary") or fmt not in ("csv", "json"): return jsonify(error="unknown report"), 404
    days = int_arg("days", 30, 1, 365); app_id = request.args.get("app_id", type=int); since = time.time() - days * 86400
    if name == "summary":
        s = analytics.summary(app_id, days)
        if fmt == "json": return _download(json.dumps(s, indent=2), fmt, name)
        t, m, av = s["totals"], s["mttr"], s["availability"]
        rows = [("window_days", days), *((f"incidents_{k}", v) for k, v in t.items()), ("mttr_sandbox_seconds", m["sandbox_s"]), ("mttr_production_seconds", m["production_s"]),
                ("availability_percent", av["pct"]), ("availability_checks", av["checks"])] + [(f"severity_{x['severity']}", x["n"]) for x in s["by_severity"]] + [(f"top_error_{i + 1}", f"{x['error_type']} {x['file']}:{x['function']} ({x['occurrences']} occurrences)") for i, x in enumerate(s["top_errors"])]
        return _download(_csv(["metric", "value"], rows), fmt, name)
    w, a = ("AND COALESCE(i.app_id,?)=?", (apps.default_id(), app_id)) if app_id else ("", ())
    rows = db.rows(f"SELECT i.id,i.created_at,i.severity,i.status,i.error_type,i.message,i.file,i.function,i.endpoint,i.occurrence_count,i.approval_status,i.production_status,i.resolved_at,i.production_verified_at,i.escalated,ap.name AS app,u.full_name AS assignee "
                   f"FROM incidents i LEFT JOIN users u ON u.id=i.assignee_id LEFT JOIN applications ap ON ap.id=COALESCE(i.app_id,?) WHERE i.created_at>=? {w} ORDER BY i.created_at DESC", (apps.default_id(), since, *a))
    if fmt == "json": return _download(json.dumps(rows, indent=2), fmt, name)
    hdr = ["incident", "detected_at", "severity", "status", "error_type", "message", "file", "function", "endpoint", "occurrences", "fix_decision", "production_status", "sandbox_resolved_at", "production_verified_at", "escalated", "application", "assignee"]
    return _download(_csv(hdr, [(r["id"], _iso(r["created_at"]), r["severity"], r["status"], r["error_type"], r["message"], r["file"], r["function"], r["endpoint"], r["occurrence_count"], r["approval_status"], r["production_status"], _iso(r["resolved_at"]), _iso(r["production_verified_at"]), r["escalated"], r["app"], r["assignee"]) for r in rows]), fmt, name)
