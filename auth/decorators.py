"""Authentication / authorization decorators. 401 = not signed in, 403 = signed in but not allowed."""
from functools import wraps
from flask import abort, g, jsonify, redirect, request, url_for
from auth.permissions import has_permission

def wants_json(): return request.path.startswith("/api/") or request.is_json
def unauthorized():
    if wants_json(): return jsonify(error="Authentication required"), 401
    return redirect(url_for("auth.login", next=request.full_path.rstrip("?") if request.method == "GET" else "/"))
def forbidden(msg="You do not have permission to do this."):
    if wants_json(): return jsonify(error=msg), 403
    abort(403)

def login_required(f):
    @wraps(f)
    def w(*a, **k): return f(*a, **k) if g.get("user") else unauthorized()
    return w
def permission_required(*perms):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            if not g.get("user"): return unauthorized()
            if not all(has_permission(g.user["role"], p) for p in perms): return forbidden()
            return f(*a, **k)
        return w
    return deco
def role_required(*roles):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            if not g.get("user"): return unauthorized()
            if g.user["role"] not in roles: return forbidden()
            return f(*a, **k)
        return w
    return deco
