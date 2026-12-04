"""Analytics computed ONLY from stored data. MTTR is reported in two separate flavours so sandbox success is never mistaken for
real recovery: 'sandbox' (a patch passed in a temporary copy) and 'production' (the live application was verified healthy)."""
import time
from database import db
from monitoring import apps, metrics

def _inc_scope(app_id):
    return ("AND COALESCE(app_id,?)=?", (apps.default_id(), app_id)) if app_id else ("", ())
def availability(app_id, since):
    """Share of health checks that succeeded (sampled by the monitor, so it is only as precise as the check interval)."""
    w, a = ("AND COALESCE(app_id,?)=?", (apps.default_id(), app_id)) if app_id else ("", ())
    up = db.val(f"SELECT COUNT(*) FROM monitoring_events WHERE kind='health' AND status_code=200 AND ts>=? {w}", (since, *a)) or 0
    bad = db.val(f"SELECT COUNT(*) FROM monitoring_events WHERE kind='health' AND status_code!=200 AND ts>=? {w}", (since, *a)) or 0
    gone = db.val(f"SELECT COUNT(*) FROM monitoring_events WHERE kind='health_down' AND detail NOT LIKE 'DOWN: health returned%' AND ts>=? {w}", (since, *a)) or 0     # no answer at all
    total = up + bad + gone
    return dict(pct=round(100 * up / total, 3) if total else None, checks=total, up_checks=up, down_checks=bad + gone)
def mttr(app_id, since):
    w, a = _inc_scope(app_id)
    sb = db.val(f"SELECT AVG(resolved_at-created_at) FROM incidents WHERE status='RESOLVED' AND resolved_at IS NOT NULL AND verification LIKE 'passed (sandbox)%' AND created_at>=? {w}", (since, *a))
    pr = db.val(f"SELECT AVG(production_verified_at-created_at) FROM incidents WHERE production_status='recovered' AND production_verified_at IS NOT NULL AND created_at>=? {w}", (since, *a))
    by = {r["severity"]: round(r["m"], 1) for r in db.rows(f"SELECT severity, AVG(COALESCE(production_verified_at,resolved_at)-created_at) m FROM incidents WHERE status='RESOLVED' AND COALESCE(production_verified_at,resolved_at) IS NOT NULL AND created_at>=? {w} GROUP BY severity", (since, *a))}
    n = db.val(f"SELECT COUNT(*) FROM incidents WHERE status='RESOLVED' AND created_at>=? {w}", (since, *a)) or 0
    return dict(sandbox_s=None if sb is None else round(sb, 1), production_s=None if pr is None else round(pr, 1), by_severity_s=by, resolved_count=n)
def summary(app_id=None, days=30):
    since = time.time() - days * 86400; w, a = _inc_scope(app_id); v = lambda sql, *x: db.val(sql, (since, *a, *x))
    q = lambda cond: v(f"SELECT COUNT(*) FROM incidents WHERE created_at>=? {w} {cond}") or 0
    tot = q("")
    ev_scope, ev_args = ("AND COALESCE(app_id,?)=?", (apps.default_id(), app_id)) if app_id else ("", ())
    rt = db.rows(f"SELECT AVG(response_ms) a, MAX(response_ms) m, COUNT(*) n FROM monitoring_events WHERE kind='health' AND response_ms IS NOT NULL AND ts>=? {ev_scope}", (since, *ev_args))[0]
    return dict(
        window_days=days, generated_at=time.time(), app_id=app_id,
        totals=dict(total=tot, resolved=q("AND status='RESOLVED'"), unresolved=q("AND status!='RESOLVED'"),
                    resolved_sandbox_only=q("AND status='RESOLVED' AND production_status!='recovered'"), resolved_production=q("AND production_status='recovered'"),
                    fix_rejected=q("AND approval_status='rejected'"), fix_approved=q("AND approval_status='approved'"), escalated=q("AND escalated=1"),
                    critical_open=q("AND severity='critical' AND status!='RESOLVED'"), duplicates_suppressed=v(f"SELECT COALESCE(SUM(occurrence_count-1),0) FROM incidents WHERE created_at>=? {w}") or 0),
        mttr=mttr(app_id, since), availability=availability(app_id, since),
        by_severity=db.rows(f"SELECT severity, COUNT(*) n FROM incidents WHERE created_at>=? {w} GROUP BY severity", (since, *a)),
        by_status=db.rows(f"SELECT status, COUNT(*) n FROM incidents WHERE created_at>=? {w} GROUP BY status", (since, *a)),
        trend=db.rows(f"SELECT strftime('%Y-%m-%d', created_at,'unixepoch') day, COUNT(*) total, SUM(severity='critical') critical, SUM(severity='high') high, SUM(severity='medium') medium, SUM(severity='low') low FROM incidents WHERE created_at>=? {w} GROUP BY day ORDER BY day", (since, *a)),
        top_errors=db.rows(f"SELECT error_type, file, function, COUNT(*) incidents, SUM(occurrence_count) occurrences, MAX(last_seen) last_seen FROM incidents WHERE created_at>=? {w} GROUP BY error_type,file,function ORDER BY occurrences DESC, incidents DESC LIMIT 10", (since, *a)),
        health_checks=dict(avg_response_ms=None if rt["a"] is None else round(rt["a"], 1), max_response_ms=None if rt["m"] is None else round(rt["m"], 1), samples=rt["n"]),
        http=metrics.totals(app_id, since) if app_id else dict(metrics.totals(apps.default_id(), since), note="default application only"))
