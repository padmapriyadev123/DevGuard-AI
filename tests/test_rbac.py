"""Backend-enforced role permissions: every protected endpoint x every role, direct API access, no side effects when denied."""
import pytest
from helpers import client_for, flask_app
from incidents import manager

REC = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/x")
VIEW_GETS = ["/api/metrics", "/api/incidents", "/api/monitoring", "/api/analytics", "/api/records/diagnoses", "/api/records/fixes", "/api/records/sandbox_tests", "/api/records/recovery_verification", "/api/me", "/profile", "/"]
ROLES = ["admin", "engineer", "viewer"]

@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("url", VIEW_GETS)
def test_every_role_can_view(role, url):
    assert client_for(role).get(url).status_code == 200
@pytest.mark.parametrize("role", ROLES)
def test_incident_detail_and_timeline_viewable_by_all_roles(role):
    iid, _ = manager.report(REC); c = client_for(role)
    assert c.get(f"/api/incidents/{iid}").status_code == 200 and c.get(f"/api/incidents/{iid}/timeline").status_code == 200

@pytest.mark.parametrize("role,expected", [("admin", 200), ("engineer", 403), ("viewer", 403)])
def test_settings_is_admin_only(role, expected): assert client_for(role).get("/api/settings").status_code == expected
@pytest.mark.parametrize("role,expected", [("admin", 200), ("engineer", 403), ("viewer", 403)])
def test_user_list_is_admin_only(role, expected): assert client_for(role).get("/api/users").status_code == expected
@pytest.mark.parametrize("role", ["engineer", "viewer"])
def test_non_admins_cannot_manage_users_in_any_way(role):
    from helpers import make_user
    victim = make_user("viewer", email="victim@example.com"); c = client_for(role)
    assert c.post("/api/users", json={"full_name": "Evil Admin", "email": "evil@example.com", "password": "Abcdef12", "role": "admin"}).status_code == 403
    assert c.patch(f"/api/users/{victim['id']}", json={"role": "admin"}).status_code == 403
    assert c.delete(f"/api/users/{victim['id']}").status_code == 403 and c.get(f"/api/users/{victim['id']}").status_code == 403
    from auth import service; assert service.get_by_email("evil@example.com") is None and service.get_user(victim["id"])["role"] == "viewer"

# action -> which roles may do it (status must NOT be 401/403 for allowed roles; 403 for others)
ACTIONS = [("monitor start", "/api/monitor/start", {"admin", "engineer"}), ("monitor stop", "/api/monitor/stop", {"admin", "engineer"}),
           ("diagnose", "/api/incidents/{iid}/diagnose", {"admin", "engineer"}), ("test-fix", "/api/incidents/{iid}/test-fix", {"admin", "engineer"}),
           ("verify", "/api/incidents/{iid}/verify", {"admin", "engineer"}), ("approve", "/api/incidents/{iid}/approve", {"admin"}),
           ("simulate", "/api/demo/trigger/zero", {"admin", "engineer"})]
@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("name,url,allowed", ACTIONS, ids=[a[0] for a in ACTIONS])
def test_action_permissions(role, name, url, allowed, monkeypatch):
    from monitoring.monitor import Monitor; monkeypatch.setattr(Monitor, "scan", lambda self: []); monkeypatch.setenv("SAMPLE_APP_URL", "http://127.0.0.1:9")
    iid, _ = manager.report(REC); c = client_for(role); r = c.post(url.format(iid=iid))
    if role in allowed: assert r.status_code not in (401, 403), (role, name, r.status_code)
    else: assert r.status_code == 403 and r.is_json and "permission" in r.json["error"]

def test_viewer_denied_actions_change_nothing():
    iid, _ = manager.report(REC); v = client_for("viewer")
    for step in ("diagnose", "test-fix", "verify", "approve"): assert v.post(f"/api/incidents/{iid}/{step}").status_code == 403
    assert v.post("/api/monitor/start").status_code == 403 and manager.get(iid)["status"] == "DETECTED"
    from database import db; assert db.val("SELECT COUNT(*) FROM diagnoses") == 0 and db.val("SELECT approved FROM incidents WHERE id=?", (iid,)) == 0
    assert flask_app().test_client().get("/api/health").json["monitoring"] is False
def test_engineer_can_run_the_pipeline_but_not_approve_admin_can():
    iid, _ = manager.report(REC); e = client_for("engineer")
    for step, st in (("diagnose", "AWAITING_APPROVAL"), ("test-fix", "VERIFICATION"), ("verify", "RESOLVED")): r = e.post(f"/api/incidents/{iid}/{step}"); assert r.status_code == 200 and r.json["status"] == st, r.json
    assert e.post(f"/api/incidents/{iid}/approve").status_code == 403 and manager.get(iid)["approved"] == 0
    a = client_for("admin"); assert a.post(f"/api/incidents/{iid}/approve").status_code == 200 and manager.get(iid)["approved"] == 1
def test_engineer_can_start_and_stop_monitoring(monkeypatch):
    from monitoring.monitor import Monitor; monkeypatch.setattr(Monitor, "scan", lambda self: []); e = client_for("engineer")
    assert e.post("/api/monitor/start").json["monitoring"] is True and e.post("/api/monitor/stop").json["monitoring"] is False
def test_role_changes_take_effect_on_the_next_request_without_relogin():
    a = client_for("admin"); from helpers import make_user, login; u = make_user("engineer", email="promo@example.com"); c = flask_app().test_client(); login(c, "promo@example.com")
    iid, _ = manager.report(REC); assert c.post(f"/api/incidents/{iid}/diagnose").status_code == 200
    assert a.patch(f"/api/users/{u['id']}", json={"role": "viewer"}).status_code == 200
    assert c.get("/api/me").status_code == 401                       # role change ends the old session: must sign in again with the new role
    assert login(c, "promo@example.com").status_code == 303 and c.post(f"/api/incidents/{iid}/test-fix").status_code == 403

def test_forged_role_in_a_request_body_is_ignored_for_actions():
    iid, _ = manager.report(REC); v = client_for("viewer")
    assert v.post(f"/api/incidents/{iid}/diagnose", json={"role": "admin"}, headers={"X-Role": "admin"}).status_code == 403
def test_dashboard_page_embeds_only_the_permissions_of_the_role():
    import json, re
    for role, has_users in (("admin", True), ("engineer", False), ("viewer", False)):
        html = client_for(role).get("/").get_data(as_text=True); boot = json.loads(re.search(r'id="boot">(.*?)</script>', html, re.S).group(1))
        assert boot["user"]["role"] == role and ("users.manage" in boot["permissions"]) == has_users and ("fixes.approve" in boot["permissions"]) == (role == "admin")
        assert ('href="#users"' in html) == has_users and ('href="#settings"' in html) == has_users
