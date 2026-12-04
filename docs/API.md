# DevGuard AI - API reference

All `/api/*` endpoints return JSON (except downloads) and require a signed-in session cookie. Write requests also need the `X-CSRF-Token` header
(the dashboard page carries it in `<meta name="csrf-token">`). A missing/bad token returns 400; no session 401; missing permission 403; unknown id 404;
a state conflict (e.g. approving an untested fix) 409; invalid input 400 with `{error, fields}`; rate limit 429 with `Retry-After`.
Incident ids look like `INC-1A2B3C4D`.

| Method and path | Permission | Purpose |
|---|---|---|
| GET `/api/health` | public | Liveness: `{status, monitoring}` |
| GET `/api/me` | any user | Current user and permissions |
| GET `/api/metrics` | view | Overview KPIs (incidents, health, MTTR, availability, awaiting decision) |
| GET `/api/monitoring?app_id=&hours=` | view | Health history, metrics series, error rate, availability, system health |
| GET `/api/analytics?days=&app_id=` | view | Charts data + `summary` (totals, MTTR sandbox/live, availability, trend, top errors) |
| GET `/api/incidents?q=&severity=&status=&assignee=&app_id=` | view | Incident list (filters are server-side) |
| GET `/api/incidents/{id}` | view | Detail: diagnosis, fix, tests, events, comments, approvals, stack, `actions` allowed for you |
| GET `/api/incidents/{id}/timeline` | view | Event history |
| GET `/api/incidents/{id}/postmortem?format=md\|json&download=1` | view | Generated postmortem |
| POST `/api/incidents/{id}/diagnose` | diagnosis.run | Run diagnosis (and propose a fix) |
| POST `/api/incidents/{id}/test-fix` | sandbox.run | Test the proposed patch in a sandbox copy |
| POST `/api/incidents/{id}/verify` | recovery.run | Sandbox recovery verification |
| POST `/api/incidents/{id}/verify-production` | recovery.run | Read-only GET checks against the **live** application |
| POST `/api/incidents/{id}/review` `{recommendation: approve\|reject, note}` | fixes.review | Non-binding recommendation |
| POST `/api/incidents/{id}/approve` `{note}` | fixes.approve | Approve a sandbox-verified fix (records reviewer, role, time) |
| POST `/api/incidents/{id}/reject` `{note}` (3-1000 chars) | fixes.approve | Reject a fix; incident returns to manual review |
| POST `/api/incidents/{id}/assign` `{user_id\|null}` | incidents.manage | Assign to an active Engineer/Admin |
| GET / POST `/api/incidents/{id}/comments` | view / incidents.comment | Investigation notes (1-2000 chars) |
| GET `/api/assignees` | incidents.manage | Users that can be assigned |
| GET `/api/records/{diagnoses\|fixes\|sandbox_tests\|recovery_verification\|production_recovery\|approvals}` | view | History tables |
| GET `/api/reports/{incidents\|summary}.{csv\|json}?days=&app_id=` | view | Downloads |
| POST `/api/monitor/start`, `/api/monitor/stop` | monitoring.control | Control the monitor |
| POST `/api/demo/trigger/{kind}` | incidents.manage | Trigger a real failure in the demo app |
| GET / POST `/api/applications`; PATCH / DELETE `/api/applications/{id}` | view / applications.manage | Monitored applications |
| GET / PUT `/api/settings`; DELETE `/api/settings/{key}` | settings.manage | Active config (no secrets) and runtime overrides |
| GET `/api/notifications`; POST `/api/notifications/test` | notifications.manage | Delivery log; send a test alert |
| GET `/api/audit?q=&action=&limit=&offset=` | audit.view | Audit log |
| GET / POST `/api/users`; GET / PATCH / DELETE `/api/users/{id}` | users.manage | User management |

Incident statuses: DETECTED, INVESTIGATING, FIX_PROPOSED, AWAITING_APPROVAL (= "fix ready for sandbox test"), TESTING, VERIFICATION, RESOLVED, FAILED, NEEDS_REVIEW.
`RESOLVED` carries `verification` (`passed (sandbox)` or `recovered (production)`) and `production_status` (`not_verified`, `recovered`, `still_failing`) so the two kinds of "resolved" are never confused.
`approval_status` is `pending`, `approved` or `rejected`.
