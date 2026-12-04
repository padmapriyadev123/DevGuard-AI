"""Admin user management: CRUD, search/filter, last-admin protection, no secrets in responses."""
from helpers import client_for, make_user, login, flask_app, PASSWORD
NEW = dict(full_name="Dana Doe", email="dana@example.com", password="Abcdef123", role="engineer")

def test_admin_creates_edits_changes_role_deactivates_and_deletes():
    a = client_for("admin"); r = a.post("/api/users", json=NEW); assert r.status_code == 201; u = r.json["user"]
    assert u["role"] == "engineer" and u["is_active"] is True and "password_hash" not in u and "password" not in u
    assert login(flask_app().test_client(), "dana@example.com", "Abcdef123").status_code == 303
    r = a.patch(f"/api/users/{u['id']}", json={"full_name": "Dana Smith", "role": "viewer"}); assert r.status_code == 200 and r.json["user"]["full_name"] == "Dana Smith" and r.json["user"]["role"] == "viewer"
    assert a.patch(f"/api/users/{u['id']}", json={"is_active": False}).json["user"]["is_active"] is False
    assert login(flask_app().test_client(), "dana@example.com", "Abcdef123").status_code == 403
    assert a.patch(f"/api/users/{u['id']}", json={"is_active": True}).status_code == 200
    assert a.delete(f"/api/users/{u['id']}").status_code == 200 and a.get(f"/api/users/{u['id']}").status_code == 404
def test_list_shows_required_columns_and_never_the_hash():
    make_user("viewer"); a = client_for("admin"); users = a.get("/api/users").json["users"]; assert len(users) == 2
    assert set(users[0]) == {"id", "full_name", "email", "role", "is_active", "created_at", "last_login", "email_verified"} and "pbkdf2" not in a.get("/api/users").get_data(as_text=True)
    assert [u["last_login"] is not None for u in users if u["role"] == "admin"] == [True]
def test_search_and_role_filter():
    a = client_for("admin"); make_user("engineer", email="zed@example.com", name="Zed Zimmer"); make_user("viewer", email="vic@example.com", name="Vic Viewer")
    names = lambda q: sorted(u["full_name"] for u in a.get("/api/users", query_string=q).json["users"])
    assert names({"q": "zed"}) == ["Zed Zimmer"] and names({"q": "VIC@"}) == ["Vic Viewer"] and names({"role": "engineer"}) == ["Zed Zimmer"] and len(names({"role": "admin"})) == 1
    assert names({"q": "%"}) == [] and names({"q": "_"}) == []                             # wildcards are escaped, not interpreted
    assert a.get("/api/users", query_string={"role": "root"}).status_code == 400 and names({"status": "inactive"}) == []
    assert a.get("/api/users", query_string={"q": "'; DROP TABLE users;--"}).status_code == 200 and len(names({})) == 3
def test_duplicate_email_and_validation_errors():
    a = client_for("admin"); assert a.post("/api/users", json=NEW).status_code == 201
    r = a.post("/api/users", json={**NEW, "email": "DANA@example.com"}); assert r.status_code == 409 and "email" in r.json["fields"]
    for bad in ({**NEW, "email": "nope"}, {**NEW, "password": "short"}, {**NEW, "role": "superuser"}, {**NEW, "full_name": ""}, {**NEW, "full_name": "<script>"}, {**NEW, "email": 5}):
        r = a.post("/api/users", json=bad); assert r.status_code == 400, bad
    assert a.post("/api/users", data="not json", content_type="text/plain").status_code == 400 and a.post("/api/users", json=[1]).status_code == 400
    assert a.patch("/api/users/999", json={"role": "viewer"}).status_code == 404 and a.delete("/api/users/999").status_code == 404
    u = a.post("/api/users", json={**NEW, "email": "e2@example.com"}).json["user"]
    assert a.patch(f"/api/users/{u['id']}", json={"email": "dana@example.com"}).status_code == 409 and a.patch(f"/api/users/{u['id']}", json={}).status_code == 400

# ---- last administrator protection ----
def test_last_active_admin_cannot_be_deleted_deactivated_or_demoted():
    from auth import service; a = client_for("admin"); me = a.get("/api/me").json["user"]["id"]
    assert a.delete(f"/api/users/{me}").status_code == 409 and a.patch(f"/api/users/{me}", json={"is_active": False}).status_code == 409 and a.patch(f"/api/users/{me}", json={"role": "viewer"}).status_code == 409
    assert service.count_active_admins() == 1
def test_service_level_guard_even_when_an_admin_acts_on_another_last_admin():
    from auth import service; a = make_user("admin", email="a1@example.com"); b = make_user("admin", email="a2@example.com")
    service.update_user(b["id"], a["id"], {"is_active": False})                             # a1 deactivates a2: fine, a1 remains
    import pytest
    with pytest.raises(service.ConflictError): service.update_user(a["id"], b["id"], {"is_active": False})   # another actor cannot remove the last active admin
    with pytest.raises(service.ConflictError): service.update_user(a["id"], b["id"], {"role": "viewer"})
    with pytest.raises(service.ConflictError): service.delete_user(a["id"], b["id"])
    assert service.count_active_admins() == 1
def test_with_two_admins_one_can_be_demoted_by_the_other_and_inactive_admins_do_not_count():
    a = client_for("admin"); other = make_user("admin", email="second@example.com")
    assert a.patch(f"/api/users/{other['id']}", json={"role": "engineer"}).status_code == 200
    third = make_user("admin", email="third@example.com", active=False); from auth import service; assert service.count_active_admins() == 1
    assert a.delete(f"/api/users/{third['id']}").status_code == 200                       # deleting an INACTIVE admin is fine
def test_admin_cannot_change_own_role_or_delete_self_but_can_edit_profile_fields():
    a = client_for("admin"); make_user("admin", email="backup@example.com"); me = a.get("/api/me").json["user"]["id"]
    assert a.delete(f"/api/users/{me}").status_code == 409 and a.patch(f"/api/users/{me}", json={"role": "viewer"}).status_code == 409
    assert a.patch(f"/api/users/{me}", json={"full_name": "Renamed Admin"}).status_code == 200
    assert a.patch(f"/api/users/{me}", json={"role": "admin", "is_active": True, "full_name": "Same Role"}).status_code == 200   # no actual change = allowed

# ---- sessions are revoked when it matters ----
def test_deleting_a_user_removes_their_sessions_and_access():
    from database import db; make_user("viewer"); v = flask_app().test_client(); login(v, "viewer@example.com"); uid = v.get("/api/me").json["user"]["id"]
    a = client_for("admin"); assert a.delete(f"/api/users/{uid}").status_code == 200
    assert v.get("/api/metrics").status_code == 401 and db.val("SELECT COUNT(*) FROM sessions WHERE user_id=?", (uid,)) == 0
def test_admin_password_reset_signs_the_user_out_and_new_password_works():
    make_user("viewer"); v = flask_app().test_client(); login(v, "viewer@example.com"); uid = v.get("/api/me").json["user"]["id"]
    a = client_for("admin"); assert a.patch(f"/api/users/{uid}", json={"password": "Reset12345"}).status_code == 200 and v.get("/api/me").status_code == 401
    assert login(flask_app().test_client(), "viewer@example.com", PASSWORD).status_code == 401 and login(flask_app().test_client(), "viewer@example.com", "Reset12345").status_code == 303
def test_mass_assignment_of_internal_columns_is_ignored():
    a = client_for("admin"); u = a.post("/api/users", json={**NEW, "id": 9999, "created_at": 1, "password_hash": "x", "last_login": 5}).json["user"]
    assert u["id"] != 9999 and u["created_at"] > 1000 and u["last_login"] is None
    from database import db; assert db.val("SELECT password_hash FROM users WHERE id=?", (u["id"],)).startswith("pbkdf2:")
def test_deleting_users_leaves_incident_data_untouched():
    from incidents import manager; from database import db
    iid, _ = manager.report(dict(error_type="KeyError", message="m", file="a", function="f", endpoint="/")); before = db.rows("SELECT * FROM incidents")
    a = client_for("admin"); u = a.post("/api/users", json=NEW).json["user"]; a.delete(f"/api/users/{u['id']}"); assert db.rows("SELECT * FROM incidents") == before
