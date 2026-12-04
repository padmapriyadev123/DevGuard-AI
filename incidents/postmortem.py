"""Incident postmortem generated from recorded data only. Narrative sections that need human judgement are left as clearly marked
'to be completed' prompts: DevGuard does not invent causes, impact figures or lessons."""
import json, time
from analyzer import stack_analyzer
from database import db
from incidents import manager
from monitoring import apps

def _t(ts): return "-" if not ts else time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(ts))
def _dur(s):
    if s is None or s < 0: return "-"
    s = int(s); h, r = divmod(s, 3600); m, sec = divmod(r, 60); return (f"{h}h " if h else "") + (f"{m}m " if h or m else "") + f"{sec}s"
def build(iid):
    inc = manager.get(iid)
    if not inc: return None
    app = apps.get(inc["app_id"] or apps.default_id()) or {}; diag, fix = manager.latest("diagnoses", iid), manager.latest("proposed_fixes", iid)
    events = db.rows("SELECT * FROM incident_events WHERE incident_id=? ORDER BY id", (iid,)); tests = db.rows("SELECT * FROM test_results WHERE incident_id=? ORDER BY id", (iid,))
    appr, comm = manager.approvals(iid), manager.comments(iid)
    assignee = db.val("SELECT full_name FROM users WHERE id=?", (inc["assignee_id"],)) if inc["assignee_id"] else None
    end = inc["production_verified_at"] if inc["production_status"] == "recovered" else inc["resolved_at"]
    L = [f"# Postmortem: {iid} - {inc['error_type']}", "", f"_Generated {_t(time.time())} from DevGuard records. Items marked **To be completed** need human input._", "",
         "## Summary", f"- **Application:** {app.get('name', '-')}", f"- **Severity:** {inc['severity']}{' (escalated)' if inc['escalated'] else ''}", f"- **Status:** {inc['status']}",
         f"- **Detected:** {_t(inc['created_at'])}", f"- **Closed:** {_t(end)} ({'live application verified' if inc['production_status'] == 'recovered' else 'sandbox only' if inc['resolved_at'] else 'not closed'})",
         f"- **Time to resolution:** {_dur(end - inc['created_at']) if end else '-'}", f"- **Occurrences:** {inc['occurrence_count']}", f"- **Assignee:** {assignee or 'unassigned'}",
         f"- **Production status:** {inc['production_status'].replace('_', ' ')}", "", "## What happened",
         f"`{inc['error_type']}`: {stack_analyzer.redact(inc['message'])}", f"- Where: `{inc['file']}:{inc['function']}`" + (f" on `{inc['endpoint']}`" if inc["endpoint"] else "")]
    if inc.get("traceback"): L += ["", "```", inc["traceback"].strip()[-2500:], "```"]
    L += ["", "## Timeline (UTC)"] + [f"- {_t(e['ts'])} - **{e['event']}** {e['detail'] or ''}".rstrip() for e in events]
    L += ["", "## Root cause analysis"]
    if diag:
        L += [f"- **Source:** {diag['source']}" + (f" (confidence {diag['confidence']})" if diag["confidence"] is not None else " (no confidence reported)"), f"- **Likely cause:** {diag['root_cause']}", f"- **Recommended action:** {diag['solution']}"]
        if diag.get("explanation"): L.append(f"- **Explanation:** {diag['explanation']}")
        ev = json.loads(diag["evidence"]) if diag.get("evidence") else []
        if ev: L += ["- **Evidence:**"] + [f"  - {x}" for x in ev]
        L.append("- _Confirmed root cause:_ **To be completed** by the engineer.")
    else: L.append("No diagnosis was run. **To be completed.**")
    L += ["", "## Resolution"]
    if fix:
        L += [f"- **Suggested fix ({fix['source']}, {'sandbox-testable' if fix['verified'] else 'UNVERIFIED, never executed by DevGuard'}):** {fix['explanation']}", "", "```diff", (fix["diff"] or "").strip(), "```"]
    else: L.append("No fix was proposed.")
    for t in tests: L.append(f"- {_t(t['ts'])} {t['kind'].replace('_', ' ')}: {'PASS' if t['passed'] else 'FAIL' if t['passed'] == 0 else 'COULD NOT RUN'} [{t['category']}]" + (f" - {t['passed_count']} passed, {t['failed_count']} failed, {t['skipped_count']} skipped" if t["passed_count"] is not None else ""))
    L += ["", "## Reviews and approval"] + ([f"- {_t(a['ts'])} {a['reviewer']} ({a['role'] or '-'}): **{a['decision'].replace('_', ' ')}**" + (f" - {a['note']}" if a["note"] else "") for a in appr] or ["No review decisions recorded."])
    L += ["", "## Investigation notes"] + ([f"- {_t(c['ts'])} {c['author']}: {c['body']}" for c in comm] or ["No comments recorded."])
    L += ["", "## Follow-ups", "- **To be completed:** impact on users, contributing factors, prevention actions, owners and due dates."]
    return dict(markdown="\n".join(L) + "\n", incident=iid)
