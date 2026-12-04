"""Shared test helpers: users, logged-in clients that automatically send the CSRF token."""
import re
from flask.testing import FlaskClient

PASSWORD = "Passw0rd-test"
class CsrfClient(FlaskClient):
    """Like the normal test client, but adds the session's CSRF token to state-changing requests (as the real dashboard does)."""
    def open(self, *a, **kw):
        method = (kw.get("method") or "GET").upper()
        if method in ("POST", "PUT", "PATCH", "DELETE") and not kw.pop("no_csrf", False):
            with self.session_transaction() as s: tok = s.get("csrf")
            if tok: kw.setdefault("headers", {}); kw["headers"] = {**dict(kw["headers"]), "X-CSRF-Token": tok}
        kw.pop("no_csrf", None); return super().open(*a, **kw)

def flask_app():
    import app as devguard
    devguard.app.test_client_class = CsrfClient
    return devguard.app
def make_user(role="viewer", email=None, password=PASSWORD, active=True, name=None):
    from auth import service
    return service.create_user(name or f"Test {role.title()}", email or f"{role}@example.com", password, role, active)
def csrf_from(client):
    client.get("/login")
    with client.session_transaction() as s: return s["csrf"]
def login(client, email, password=PASSWORD, remember=False, follow=False):
    tok = csrf_from(client); data = {"email": email, "password": password, "csrf_token": tok}
    if remember: data["remember"] = "on"
    return client.post("/login", data=data, follow_redirects=follow, no_csrf=True)
def client_for(role, **kw):
    """A fresh client signed in as a user with the given role (the user is created if needed)."""
    from auth import service
    email = kw.pop("email", f"{role}@example.com")
    if not service.get_by_email(email): make_user(role, email=email, **kw)
    c = flask_app().test_client(); r = login(c, email); assert r.status_code == 303, r.get_data(as_text=True)[:300]; return c
def admin_client(): return client_for("admin")
