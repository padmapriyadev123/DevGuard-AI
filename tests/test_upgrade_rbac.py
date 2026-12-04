"""Permission matrix for every endpoint added in the upgrade. The BACKEND must refuse, regardless of what the UI shows."""
import pytest
from helpers import client_for, flask_app
from incidents import manager

REC = dict(error_type="KeyError", message="x", file="a.py", function="f", endpoint="/x")
ALL, ENG_UP, ADMIN = {"viewer", "engineer", "admin"}, {"engineer", "admin"}, {"admin"}
# (method, path, who may call it, json body)
MATRIX = [
 ("GET", "/api/applications", ALL, None), ("POST", "/api/applications", ADMIN, {"name": "ZZ App", "base_url": "http://127.0.0.1:9"}),
 ("PATCH", "/api/applications/1", ADMIN, {"is_active": True}), ("DELETE", "/api/applications/999", ADMIN, None),
 ("GET", "/api/assignees", ENG_UP, None), ("GET", "/api/audit", ADMIN, None), ("GET", "/api/notifications", ADMIN, None), ("POST", "/api/notifications/test", ADMIN, {}),
 ("PUT", "/api/settings", ADMIN, {"values": {"retention_days": 30}}), ("DELETE", "/api/settings/retention_days", ADMIN, None), ("GET", "/api/settings", ADMIN, None),
 ("POST", "/api/incidents/{id}/assign", ENG_UP, {"user_id": None}), ("GET", "/api/incidents/{id}/comments", ALL, None), ("POST", "/api/incidents/{id}/comments", ENG_UP, {"body": "hi"}),
 ("POST", "/api/incidents/{id}/reject", ADMIN, {"note": "reason"}), ("POST", "/api/incidents/{id}/review", ENG_UP, {"recommendation": "approve"}),
 ("POST", "/api/incidents/{id}/approve", ADMIN, {}), ("POST", "/api/incidents/{id}/verify-production", ENG_UP, {}), ("GET", "/api/incidents/{id}/postmortem", ALL, None),
 ("GET", "/api/reports/incidents.csv", ALL, None), ("GET", "/api/reports/summary.json", ALL, None), ("GET", "/api/analytics", ALL, None), ("GET", "/api/monitoring", ALL, None),
 ("GET", "/api/records/production_recovery", ALL, None), ("GET", "/api/records/approvals", ALL, None),
]
def call(c, method, path, body): return c.open(path, method=method, json=body) if body is not None else c.open(path, method=method)

@pytest.mark.parametrize("method,path,who,body", MATRIX, ids=[f"{m} {p}" for m, p, _, _ in MATRIX])
def test_matrix(method, path, who, body):
    iid, _ = manager.report(REC); path = path.replace("{id}", iid)
    anon = flask_app().test_client(); r = call(anon, method, path, body); assert r.status_code == 401, f"anonymous got {r.status_code}"
    for role in ("viewer", "engineer", "admin"):
        r = call(client_for(role), method, path, body)
        if role in who: assert r.status_code not in (401, 403), f"{role} was wrongly refused ({r.status_code})"
        else: assert r.status_code == 403, f"{role} should get 403, got {r.status_code}"
def test_csrf_is_required_on_new_write_endpoints():
    iid, _ = manager.report(REC); c = client_for("admin")
    for method, path in (("POST", f"/api/incidents/{iid}/reject"), ("POST", f"/api/incidents/{iid}/comments"), ("PUT", "/api/settings"), ("POST", "/api/applications"), ("POST", "/api/notifications/test")):
        assert c.open(path, method=method, json={"note": "csrf-test-note", "body": "x", "name": "Csrf App", "base_url": "http://127.0.0.1:9", "values": {"retention_days": 9}}, no_csrf=True).status_code == 400, path   # the existing design answers 400 for a missing/bad CSRF token
    from database import db
    assert db.val("SELECT COUNT(*) FROM incident_comments") == 0 and db.val("SELECT COUNT(*) FROM applications WHERE name='Csrf App'") == 0 and db.val("SELECT COUNT(*) FROM settings") == 0   # and nothing was changed
def test_permission_names_are_what_the_ui_expects():
    from auth.permissions import permissions_for
    e, v, a = permissions_for("engineer"), permissions_for("viewer"), permissions_for("admin")
    assert "fixes.approve" not in e and "fixes.review" in e and "incidents.comment" in e and v == {"view"} and {"fixes.approve", "applications.manage", "audit.view", "users.manage", "settings.manage"} <= a
