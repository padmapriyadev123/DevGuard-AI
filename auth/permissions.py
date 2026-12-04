"""Role -> permission table. This is the single source of truth: the Flask decorators enforce it on every request
and the dashboard only uses it to decide what to show."""
ROLES = ("admin", "engineer", "viewer")
ROLE_LABELS = {"admin": "Admin", "engineer": "Engineer", "viewer": "Viewer"}
PERMISSION_TEXT = {
    "view": "View the dashboard, monitoring, incidents and analytics",
    "monitoring.control": "Start and stop monitoring",
    "incidents.manage": "Manage incidents and simulate failures",
    "diagnosis.run": "Run AI diagnosis",
    "sandbox.run": "Run sandbox testing",
    "recovery.run": "Run recovery verification",
    "fixes.approve": "Approve suggested fixes",
    "settings.manage": "Open application settings",
    "users.manage": "Manage users and roles",
    "incidents.comment": "Comment on and assign incidents",
    "fixes.review": "Review suggested fixes (recommend approve or reject)",
    "applications.manage": "Register and edit monitored applications",
    "audit.view": "View the audit log",
    "notifications.manage": "View alert delivery and send test alerts",
}
_ENGINEER = {"view", "monitoring.control", "incidents.manage", "diagnosis.run", "sandbox.run", "recovery.run", "incidents.comment", "fixes.review"}
ROLE_PERMISSIONS = {
    "admin": frozenset(PERMISSION_TEXT),
    "engineer": frozenset(_ENGINEER),
    "viewer": frozenset({"view"}),
}
def permissions_for(role): return ROLE_PERMISSIONS.get(role, frozenset())
def has_permission(role, perm): return perm in permissions_for(role)
