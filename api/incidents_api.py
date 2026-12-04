"""Incident collaboration: assignment, comments, review / approval decisions, production recovery check, postmortem."""
from flask import Blueprint, Response, g, jsonify, request
import audit
from api import body, int_arg, not_found, valid
from auth import permission_required
from database import db
from incidents import manager, postmortem
bp = Blueprint("incidents_api", __name__)

@bp.get("/api/assignees")
@permission_required("incidents.manage")
def assignees():
    return jsonify(db.rows("SELECT id, full_name AS name, role FROM users WHERE is_active=1 AND role IN ('admin','engineer') ORDER BY full_name"))

@bp.post("/api/incidents/<iid>/assign")
@permission_required("incidents.manage")
def assign(iid):
    if not valid(iid): return not_found()
    uid = body().get("user_id")
    if uid is not None and (not isinstance(uid, int) or isinstance(uid, bool)): return jsonify(error="user_id must be a number or null"), 400
    manager.assign(iid, uid, g.user); g.audit_detail = f"assignee={uid}"
    return jsonify(assignee_id=manager.get(iid)["assignee_id"])

@bp.get("/api/incidents/<iid>/comments")
@permission_required("view")
def comments_list(iid):
    if not valid(iid): return not_found()
    return jsonify(manager.comments(iid))
@bp.post("/api/incidents/<iid>/comments")
@permission_required("incidents.comment")
def comments_add(iid):
    if not valid(iid): return not_found()
    text = body().get("body")
    if not isinstance(text, str): return jsonify(error="body must be text"), 400
    c = manager.add_comment(iid, g.user, text); g.audit_detail = "comment added"
    return jsonify(c), 201

@bp.post("/api/incidents/<iid>/reject")
@permission_required("fixes.approve")
def reject(iid):
    if not valid(iid): return not_found()
    note = body().get("note")
    if not isinstance(note, str) or len(note.strip()) < 3 or len(note) > 1000: return jsonify(error="A reason (3-1000 characters) is required to reject a fix."), 400
    manager.reject(iid, g.user, note); g.audit_detail = "fix rejected: " + note.strip()[:200]
    return jsonify(status=manager.get(iid)["status"], approval_status=manager.get(iid)["approval_status"])

@bp.post("/api/incidents/<iid>/review")
@permission_required("fixes.review")
def review(iid):
    if not valid(iid): return not_found()
    d = body(); note = d.get("note") or ""
    if not isinstance(note, str) or len(note) > 1000: return jsonify(error="note must be text up to 1000 characters"), 400
    manager.review(iid, g.user, d.get("recommendation"), note); g.audit_detail = f"recommend {d.get('recommendation')}"
    return jsonify(ok=True)

@bp.post("/api/incidents/<iid>/verify-production")
@permission_required("recovery.run")
def verify_production(iid):
    if not valid(iid): return not_found()
    res = manager.verify_production(iid, g.user); inc = manager.get(iid); g.audit_detail = f"production check passed={res['passed']}"
    return jsonify(status=inc["status"], production_status=inc["production_status"], passed=res["passed"], category=res["category"], output=res["output"], checks=res["tests"])

@bp.get("/api/incidents/<iid>/postmortem")
@permission_required("view")
def postmortem_get(iid):
    if not valid(iid): return not_found()
    pm = postmortem.build(iid)
    if request.args.get("format") == "json": return jsonify(pm)
    r = Response(pm["markdown"], mimetype="text/markdown; charset=utf-8")
    if request.args.get("download"): r.headers["Content-Disposition"] = f'attachment; filename="postmortem-{iid}.md"'
    return r
