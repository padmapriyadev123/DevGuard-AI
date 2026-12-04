import difflib, json, threading, time, uuid
import config, settings_store
from database import db
from analyzer import ai_diagnosis, stack_analyzer
from incidents import alerts
from monitoring import apps
from repair import fix_generator, sandbox
from verification import production
from incidents.fingerprint import make

class StateError(Exception): pass
_lock = threading.Lock()   # makes 'check for duplicate, then insert' atomic
# The ONLY legal status changes. Anything else raises StateError.
ALLOWED = {
 "DETECTED": {"INVESTIGATING"},
 "INVESTIGATING": {"FIX_PROPOSED", "NEEDS_REVIEW", "FAILED"},
 "FIX_PROPOSED": {"AWAITING_APPROVAL", "NEEDS_REVIEW"},
 "AWAITING_APPROVAL": {"TESTING", "NEEDS_REVIEW"},          # NEEDS_REVIEW: a reviewer rejected the untested fix
 "TESTING": {"VERIFICATION", "FAILED", "NEEDS_REVIEW"},
 "VERIFICATION": {"RESOLVED", "FAILED", "NEEDS_REVIEW"},
 "FAILED": {"INVESTIGATING", "NEEDS_REVIEW", "RESOLVED"},    # RESOLVED only through verified production recovery
 "NEEDS_REVIEW": {"INVESTIGATING", "RESOLVED"},              # RESOLVED only through verified production recovery
 "RESOLVED": {"NEEDS_REVIEW"},                               # only when a reviewer rejects the sandbox-verified fix
}
OPEN = ("RESOLVED",)

def _audit(iid, name, detail, now):
    try:   # structured (JSON lines) audit log of DevGuard's own actions; logging must never break the workflow
        with open(config.audit_log_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": now, "incident": iid, "event": name, "detail": detail[:300]}) + "\n")
    except OSError: pass
def _ins_event(c, iid, name, detail, now):
    c.execute("INSERT INTO incident_events(incident_id,ts,event,detail) VALUES(?,?,?,?)", (iid, now, name, detail))
def event(iid, name, detail=""):
    now = time.time(); db.run("INSERT INTO incident_events(incident_id,ts,event,detail) VALUES(?,?,?,?)", (iid, now, name, detail)); _audit(iid, name, detail, now)
def who(user): return (user or {}).get("full_name") or (user or {}).get("email") or "system"

def get(iid):
    r = db.rows("SELECT * FROM incidents WHERE id=?", (iid,)); return r[0] if r else None
def latest(table, iid):
    assert table in ("diagnoses", "proposed_fixes")          # table name is internal, never user input
    r = db.rows(f"SELECT * FROM {table} WHERE incident_id=? ORDER BY id DESC LIMIT 1", (iid,)); return r[0] if r else None

def set_status(iid, status, detail=""):
    """Validated, atomic transition: the status change and its history event are saved together or not at all."""
    cur = get(iid)
    if not cur: raise StateError("unknown incident")
    if status not in ALLOWED.get(cur["status"], ()): raise StateError(f"illegal transition {cur['status']} -> {status}")
    now = time.time()
    def tx(c):
        if c.execute("UPDATE incidents SET status=?,updated_at=? WHERE id=? AND status=?", (status, now, iid, cur["status"])).rowcount == 0:
            raise StateError("incident changed at the same time; reload and try again")
        _ins_event(c, iid, status, detail, now)
    db.transact(tx); _audit(iid, status, detail, now)

# ---------------------------------------------------------------- detection / duplicates / escalation
def _report(rec, retries=0, app_id=None):
    app_id = app_id or apps.default_id()
    fp = make(rec["error_type"], rec["file"], rec["function"], rec["message"], "" if app_id == apps.default_id() else str(app_id)); now = time.time()
    threshold = settings_store.get("escalate_after_occurrences"); tb = stack_analyzer.redact(rec.get("traceback") or "")[:6000] or None
    sev = ai_diagnosis.severity(rec["error_type"])
    def tx(c):   # duplicate check + write + history event in ONE transaction
        ex = c.execute("SELECT id,severity,occurrence_count,escalated FROM incidents WHERE fingerprint=? AND status!='RESOLVED' LIMIT 1", (fp,)).fetchone()
        if ex:
            c.execute("UPDATE incidents SET occurrence_count=occurrence_count+1,last_seen=?,updated_at=? WHERE id=?", (now, now, ex["id"]))
            _ins_event(c, ex["id"], "DUPLICATE_SUPPRESSED", "same fingerprint " + fp, now)
            esc = ex["severity"] == "high" and not ex["escalated"] and ex["occurrence_count"] + 1 >= threshold       # repeated high-severity error -> critical
            if esc:
                c.execute("UPDATE incidents SET severity='critical',escalated=1,escalated_at=? WHERE id=?", (now, ex["id"]))
                _ins_event(c, ex["id"], "ESCALATED", f"severity raised high -> critical after {ex['occurrence_count'] + 1} occurrences", now)
            return ex["id"], False, "DUPLICATE_SUPPRESSED", "same fingerprint " + fp, esc
        iid = "INC-" + uuid.uuid4().hex[:8].upper(); detail = f"{rec['error_type']}: {rec['message']}"
        c.execute("INSERT INTO incidents(id,fingerprint,error_type,message,file,function,endpoint,severity,status,occurrence_count,retry_count,created_at,updated_at,last_seen,error_ts,app_id,traceback,escalated,escalated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (iid, fp, rec["error_type"], rec["message"], rec["file"], rec["function"], rec["endpoint"], sev, "DETECTED", 1, retries, now, now, now, rec.get("ts") or now,
                   app_id, tb, 1 if sev == "critical" else 0, now if sev == "critical" else None))
        _ins_event(c, iid, "DETECTED", detail, now)
        return iid, True, "DETECTED", detail, False
    iid, created, name, detail, esc = db.transact(tx); _audit(iid, name, detail, now)
    return iid, created, esc

def _auto_assign(iid, severity):
    """Give a new incident to the Engineer with the fewest open incidents (an Admin is used only for Critical ones when no Engineer exists)."""
    if not settings_store.get("auto_assign"): return
    q = ("SELECT u.id,u.full_name,COUNT(i.id) AS load FROM users u LEFT JOIN incidents i ON i.assignee_id=u.id AND i.status!='RESOLVED' "
         "WHERE u.role=? AND u.is_active=1 GROUP BY u.id ORDER BY load,u.id LIMIT 1")
    r = db.rows(q, ("engineer",)) or (db.rows(q, ("admin",)) if severity == "critical" else [])
    if r and db.run_count("UPDATE incidents SET assignee_id=? WHERE id=? AND assignee_id IS NULL", (r[0]["id"], iid)):
        event(iid, "ASSIGNED", f"auto-assigned to {r[0]['full_name']} (fewest open incidents)")

def report(rec, retries=0, app_id=None):
    """Idempotent entry point. Alerts are sent AFTER the lock is released so a slow webhook never blocks detection."""
    with _lock: iid, created, esc = _report(rec, retries, app_id)
    sev = ai_diagnosis.severity(rec["error_type"])
    if created:
        _auto_assign(iid, sev)
        if sev in ("high", "critical"): event(iid, "ALERT", alerts.notify(iid, _with_app(rec, app_id), sev))
    elif esc: event(iid, "ALERT", alerts.notify(iid, _with_app(rec, app_id), "critical", "escalated", {"Reason": "repeated occurrences"}))
    return iid, created
def _with_app(rec, app_id):
    a = apps.get(app_id or apps.default_id()); return {**rec, "app_name": a["name"] if a else None}

def escalate_stale():
    """Critical incidents nobody has started investigating are re-announced once after N minutes. Returns how many were escalated."""
    cutoff = time.time() - settings_store.get("escalate_unacked_minutes") * 60; n = 0
    for r in db.rows("SELECT * FROM incidents WHERE severity='critical' AND status='DETECTED' AND created_at<? AND NOT EXISTS (SELECT 1 FROM incident_events e WHERE e.incident_id=incidents.id AND e.event='ESCALATION_REALERT')", (cutoff,)):
        event(r["id"], "ESCALATION_REALERT", alerts.notify(r["id"], _with_app(r, r["app_id"]), "critical", "escalation_unacked", {"Reason": "no one has started investigating"})); n += 1
    return n

# ---------------------------------------------------------------- pipeline
def _fail_safe(iid, e):
    """An unexpected crash must never leave an incident stuck in a working state."""
    try: set_status(iid, "NEEDS_REVIEW", f"internal error: {type(e).__name__}")
    except Exception: pass

def _store_fix(iid, fix, source, verified):
    db.run("INSERT INTO proposed_fixes(incident_id,ts,file,explanation,diff,old,new,keyword,endpoint,source,verified) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
           (iid, time.time(), fix["file"], fix["explanation"], fix["diff"], fix["old"], fix["new"], fix.get("keyword"), fix.get("endpoint"), source, verified))
    db.run("UPDATE incidents SET approval_status='pending', approved=0 WHERE id=?", (iid,))        # a new proposal needs a new decision

def diagnose(iid):
    inc = get(iid)
    if not inc: raise StateError("unknown incident")
    set_status(iid, "INVESTIGATING", "diagnosis started")        # raises StateError if the status does not allow it
    try:
        d = ai_diagnosis.diagnose(inc)
        db.run("INSERT INTO diagnoses(incident_id,ts,source,root_cause,solution,confidence,severity,evidence,explanation,confidence_note) VALUES(?,?,?,?,?,?,?,?,?,?)",
               (iid, time.time(), d["source"], d["root_cause"], d["solution"], d["confidence"], d["severity"], json.dumps(d.get("evidence") or []), d.get("explanation"), d.get("confidence_note")))
        event(iid, "DIAGNOSIS_COMPLETE", "source=" + d["source"])
        fix = fix_generator.propose(inc)
        if not fix:
            p = d.get("suggested_patch")
            if p:     # AI-written patch: stored and shown for a human to read, but NEVER executed or sandbox-run automatically
                diff = "".join(difflib.unified_diff(p["old"].splitlines(True), p["new"].splitlines(True), "a/" + p["file"], "b/" + p["file"]))
                _store_fix(iid, dict(file=p["file"], explanation=p.get("explanation") or "AI-suggested change", diff=diff, old=p["old"], new=p["new"], keyword=None, endpoint=inc.get("endpoint")), "llm", 0)
                return set_status(iid, "NEEDS_REVIEW", "AI suggested a patch; it is UNVERIFIED and not sandbox-tested, so manual review is required")
            return set_status(iid, "NEEDS_REVIEW", "no safe automatic fix available; manual review required")
        _store_fix(iid, fix, "catalogue", 1)
        set_status(iid, "FIX_PROPOSED", "suggested patch generated")
        set_status(iid, "AWAITING_APPROVAL", "waiting for developer; real code NOT modified")
    except Exception as e: _fail_safe(iid, e); raise

def _store(iid, kind, res):
    p = None if res["passed"] is None else int(res["passed"])
    t = res.get("tests") or []; cnt = lambda s: sum(1 for x in t if x.get("status") == s)
    db.run("INSERT INTO test_results(incident_id,ts,kind,passed,duration,output,category,passed_count,failed_count,skipped_count,tests_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
           (iid, time.time(), kind, p, res["duration"], res["output"], res["category"],
            cnt("passed") if t else None, cnt("failed") if t else None, cnt("skipped") if t else None, json.dumps(t) if t else None))

def test_fix(iid):
    inc = get(iid)
    if not inc or inc["status"] != "AWAITING_APPROVAL": raise StateError("incident must be AWAITING_APPROVAL")
    fix = latest("proposed_fixes", iid)
    if not fix or not fix.get("verified", 1): raise StateError("only built-in verified patches can be run in the sandbox")
    set_status(iid, "TESTING", "sandbox tests started")
    try:
        res = sandbox.run_tests(fix); _store(iid, "sandbox_tests", res)
        tail = f"[{res['category']}] " + res["output"][-200:]
        if res["passed"]: set_status(iid, "VERIFICATION", "sandbox tests passed")
        elif res["passed"] is False: set_status(iid, "FAILED", "patch is bad: " + tail)
        else: set_status(iid, "NEEDS_REVIEW", "could not test: " + tail)
    except Exception as e: _fail_safe(iid, e); raise

def verify(iid):
    inc = get(iid)
    if not inc or inc["status"] != "VERIFICATION": raise StateError("incident must be in VERIFICATION")
    try:
        res = sandbox.verify(latest("proposed_fixes", iid)); _store(iid, "recovery_verification", res)
        now = time.time(); label = {True: "passed (sandbox)", False: "failed", None: "could not verify"}[res["passed"]]
        db.run("UPDATE incidents SET verification=?,resolved_at=? WHERE id=?", (label, now if res["passed"] else None, iid))
        if res["passed"]: set_status(iid, "RESOLVED", "verified in SANDBOX only, not production")
        elif res["passed"] is False: set_status(iid, "FAILED", f"[{res['category']}] " + res["output"][-200:])
        else: set_status(iid, "NEEDS_REVIEW", f"[{res['category']}] " + res["output"][-200:])
    except Exception as e: _fail_safe(iid, e); raise

# ---------------------------------------------------------------- review, approval, rejection
def _record_decision(c, inc, fix, user, decision, note, now):
    c.execute("INSERT INTO approvals(incident_id,fix_id,ts,user_id,reviewer,role,decision,note) VALUES(?,?,?,?,?,?,?,?)",
              (inc["id"], fix["id"] if fix else None, now, (user or {}).get("id"), who(user), (user or {}).get("role"), decision, (note or "")[:1000]))

def approve(iid, user=None, note=""):
    inc = get(iid)
    if not inc or inc["status"] != "RESOLVED": raise StateError("only a verified (RESOLVED) incident can be approved")
    if inc["approval_status"] == "rejected": raise StateError("this fix was rejected; run a new diagnosis to get a new proposal")
    fix = latest("proposed_fixes", iid)
    if not fix or not fix.get("verified", 1): raise StateError("only a sandbox-verified built-in fix can be approved")
    now = time.time()
    def tx(c):
        if c.execute("UPDATE incidents SET approved=1, approval_status='approved' WHERE id=? AND approved=0 AND approval_status!='rejected'", (iid,)).rowcount:   # idempotent: second click does nothing
            _record_decision(c, inc, fix, user, "approved", note, now)
            _ins_event(c, iid, "DEVELOPER_APPROVED", f"approved by {who(user)}; DevGuard never edits production, apply the diff yourself", now); return True
    if db.transact(tx): _audit(iid, "DEVELOPER_APPROVED", who(user), now)

def reject(iid, user, note):
    inc = get(iid)
    if not inc: raise StateError("unknown incident")
    fix = latest("proposed_fixes", iid)
    if not fix: raise StateError("there is no suggested fix to reject")
    if inc["approval_status"] == "approved": raise StateError("this fix is already approved")
    if inc["approval_status"] == "rejected": return                                        # idempotent
    if inc["status"] not in ("AWAITING_APPROVAL", "RESOLVED", "FAILED", "NEEDS_REVIEW"): raise StateError(f"a fix cannot be rejected while the incident is {inc['status']}")
    if len((note or "").strip()) < 3: raise StateError("a reason is required to reject a fix")
    now, back = time.time(), inc["status"] in ("AWAITING_APPROVAL", "RESOLVED")
    def tx(c):
        if c.execute("UPDATE incidents SET approval_status='rejected', approved=0 WHERE id=? AND approval_status='pending'", (iid,)).rowcount == 0: raise StateError("the incident changed at the same time; reload and try again")
        if back:
            if c.execute("UPDATE incidents SET status='NEEDS_REVIEW', updated_at=?, resolved_at=NULL, verification=CASE WHEN status='RESOLVED' THEN 'rejected by reviewer' ELSE verification END WHERE id=? AND status=?", (now, iid, inc["status"])).rowcount == 0: raise StateError("the incident changed at the same time; reload and try again")
            _ins_event(c, iid, "NEEDS_REVIEW", f"fix rejected by {who(user)}", now)
        _record_decision(c, inc, fix, user, "rejected", note.strip(), now)
        _ins_event(c, iid, "FIX_REJECTED", f"rejected by {who(user)}: {note.strip()[:200]}", now)
    db.transact(tx); _audit(iid, "FIX_REJECTED", who(user), now)

def review(iid, user, recommendation, note=""):
    """An Engineer's non-binding recommendation to the approver (approve / reject)."""
    inc = get(iid); fix = latest("proposed_fixes", iid) if inc else None
    if not inc: raise StateError("unknown incident")
    if not fix: raise StateError("there is no suggested fix to review")
    if recommendation not in ("approve", "reject"): raise StateError("recommendation must be approve or reject")
    if inc["approval_status"] != "pending": raise StateError(f"this fix is already {inc['approval_status']}")
    now = time.time()
    def tx(c): _record_decision(c, inc, fix, user, "recommend_" + recommendation, note, now); _ins_event(c, iid, "FIX_REVIEWED", f"{who(user)} recommends {recommendation}", now)
    db.transact(tx); _audit(iid, "FIX_REVIEWED", who(user), now)
def approvals(iid): return db.rows("SELECT * FROM approvals WHERE incident_id=? ORDER BY id", (iid,))

# ---------------------------------------------------------------- assignment and comments
def assign(iid, assignee_id, actor=None):
    if not get(iid): raise StateError("unknown incident")
    name = None
    if assignee_id is not None:
        u = db.rows("SELECT id,full_name,role,is_active FROM users WHERE id=?", (assignee_id,))
        if not u or not u[0]["is_active"] or u[0]["role"] not in ("admin", "engineer"): raise StateError("incidents can only be assigned to an active Engineer or Admin")
        name = u[0]["full_name"]
    db.run("UPDATE incidents SET assignee_id=?, updated_at=? WHERE id=?", (assignee_id, time.time(), iid))
    event(iid, "ASSIGNED" if name else "UNASSIGNED", f"{'assigned to ' + name if name else 'assignment removed'} by {who(actor)}")
def add_comment(iid, user, body):
    body = (body or "").strip()
    if not get(iid): raise StateError("unknown incident")
    if not 1 <= len(body) <= 2000: raise StateError("a comment must be 1-2000 characters")
    cid = db.run("INSERT INTO incident_comments(incident_id,user_id,author,ts,body) VALUES(?,?,?,?,?)", (iid, (user or {}).get("id"), who(user), time.time(), body))
    return db.rows("SELECT * FROM incident_comments WHERE id=?", (cid,))[0]
def comments(iid): return db.rows("SELECT * FROM incident_comments WHERE incident_id=? ORDER BY id", (iid,))

# ---------------------------------------------------------------- production recovery (the REAL application, not the sandbox)
def verify_production(iid, user=None):
    inc = get(iid)
    if not inc: raise StateError("unknown incident")
    app = apps.get(inc["app_id"] or apps.default_id())
    if not app: raise StateError("the monitored application of this incident no longer exists")
    fix = latest("proposed_fixes", iid)
    res = production.verify(app, (fix or {}).get("endpoint") or inc.get("endpoint"), check_latency=inc["error_type"] == "SlowResponse")
    _store(iid, "production_recovery", res); now = time.time()
    if res["passed"]:
        db.run("UPDATE incidents SET production_status='recovered', production_verified_at=? WHERE id=?", (now, iid))
        event(iid, "PRODUCTION_RECOVERED", f"live application verified healthy by {who(user)}: " + res["output"][:200])
        if inc["status"] in ("NEEDS_REVIEW", "FAILED"): _close_recovered(iid, "recovered (production)", f"live application verified healthy ({who(user)}); no sandbox involved")
        if inc["severity"] in ("high", "critical"): alerts.notify(iid, _with_app(inc, inc["app_id"]), inc["severity"], "recovered", {"Verified": "live application"})
    else:
        db.run("UPDATE incidents SET production_status='still_failing', production_verified_at=? WHERE id=?", (now, iid))
        event(iid, "PRODUCTION_STILL_FAILING", res["output"][:250])
    return res
def _close_recovered(iid, label, detail):
    set_status(iid, "RESOLVED", detail); db.run("UPDATE incidents SET verification=?, resolved_at=? WHERE id=?", (label, time.time(), iid))

def auto_recover_availability(app_id):
    """Called when a health check succeeds again after being DOWN: close that app's open 'application unavailable' incidents. Returns ids closed."""
    if not settings_store.get("auto_recover"): return []
    closed = []; now = time.time()
    for r in db.rows("SELECT id,status FROM incidents WHERE error_type='ApplicationUnavailable' AND status IN ('DETECTED','NEEDS_REVIEW','FAILED') AND COALESCE(app_id,?)=?", (apps.default_id(), app_id)):
        try:
            if r["status"] == "DETECTED": set_status(r["id"], "INVESTIGATING", "application answered health checks again"); set_status(r["id"], "NEEDS_REVIEW", "no code fix applies to an outage")
            db.run("UPDATE incidents SET production_status='recovered', production_verified_at=? WHERE id=?", (now, r["id"]))
            _close_recovered(r["id"], "recovered (production)", "health checks succeeded again (automatic)")
            event(r["id"], "AUTO_RECOVERED", "monitoring saw the application healthy again"); closed.append(r["id"])
        except StateError: continue
    return closed

def run_all(iid):
    diagnose(iid)
    if get(iid)["status"] == "AWAITING_APPROVAL": test_fix(iid)
    if get(iid)["status"] == "VERIFICATION": verify(iid)
