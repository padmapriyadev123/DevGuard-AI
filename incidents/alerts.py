"""Alert entry points used by the incident manager. Delivery itself lives in the `notifications` package."""
import notifications
from incidents import retry          # re-exported: tests patch alerts.retry.time.sleep
# Route each incident to an owner by error type. Edit this table for your own team.
OWNERS = {"OperationalError": "@database-owner", "ApplicationUnavailable": "@on-call-sre"}
def owner_for(error_type): return OWNERS.get(error_type, "@backend-owner")

def notify(iid, rec, severity, kind="incident_created", extra=None):
    """Send an alert to every configured channel. Returns a short result string; never raises."""
    try:
        title = f"{iid}: {rec['error_type']} in {rec['file']}:{rec['function']}"
        fields = {"Incident": iid, "Severity": severity.upper(), "Error": f"{rec['error_type']}: {str(rec['message'])[:200]}", "Where": f"{rec['file']}:{rec['function']}", "Endpoint": rec.get("endpoint") or "-"}
        if rec.get("app_name"): fields["Application"] = rec["app_name"]
        if extra: fields.update(extra)
        m = notifications.build(kind, iid, severity, ({"escalated": "ESCALATED - ", "escalation_unacked": "STILL UNACKNOWLEDGED - ", "recovered": "RECOVERED - "}.get(kind, "") + title), fields, owner_for(rec["error_type"]))
        res = notifications.dispatch(m); s = notifications.summarize(res)
        return s.replace("ALERT_SENT via", "ALERT_SENT to " + owner_for(rec["error_type"]) + " via", 1) if s.startswith("ALERT_SENT") else s
    except Exception as e: return f"ALERT_FAILED: {type(e).__name__}"
