"""Shared helpers for the API blueprints."""
import re
from flask import jsonify, request
from incidents import manager
ID = re.compile(r"^INC-[0-9A-F]{8}$")
def valid(iid):
    """The incident row for a well-formed, existing id, else None (ids come from the URL, so they are validated first)."""
    return manager.get(iid) if ID.match(iid) else None
def not_found(): return jsonify(error="invalid or unknown incident id"), 404
def body():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}
def int_arg(name, default, lo, hi):
    try: return max(lo, min(hi, int(request.args.get(name, default))))
    except (TypeError, ValueError): return default
