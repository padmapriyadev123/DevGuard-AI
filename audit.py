"""Audit log of WHO did WHAT and WHEN (the `audit_log` table). Never stores passwords, tokens or API keys: callers pass short,
safe descriptions only. A failure to write the audit row never breaks the request it describes."""
import logging, time
from flask import g, has_request_context, request
from database import db
log = logging.getLogger("devguard.audit")
def record(action, target=None, detail=None, status=None, user=None, ip=None):
    try:
        u = user or (g.get("user") if has_request_context() else None) or {}
        if ip is None and has_request_context(): ip = request.remote_addr
        db.run("INSERT INTO audit_log(ts,user_id,actor,role,action,target,detail,ip,status) VALUES(?,?,?,?,?,?,?,?,?)",
               (time.time(), u.get("id"), u.get("email") or u.get("actor"), u.get("role"), str(action)[:120],
                None if target is None else str(target)[:120], None if detail is None else str(detail)[:500], ip, status))
    except Exception as e: log.error("audit write failed: %s", e)
def recent(limit=200, q="", action="", offset=0):
    sql, args = "SELECT * FROM audit_log WHERE 1=1", []
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql += " AND (actor LIKE ? ESCAPE '\\' OR target LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\')"; args += [like] * 3
    if action: sql += " AND action LIKE ?"; args.append(action + "%")
    return db.rows(sql + " ORDER BY id DESC LIMIT ? OFFSET ?", (*args, max(1, min(int(limit), 500)), max(0, int(offset))))
