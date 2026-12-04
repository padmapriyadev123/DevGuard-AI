# Demo script (3-5 min)
1. Run `python sample_app\app.py` and `python app.py`; open http://127.0.0.1:5000 (empty dashboard = real data only).
2. Click **Start monitoring**. Show app health "up".
3. Click **Division by zero** (SIMULATED). Within ~3s an incident appears (DETECTED).
4. Click **Division by zero** two more times: occurrence count rises, no new incident (duplicate suppression).
5. Open the incident, press **diagnose**: root cause + source (rule-based/LLM) + heuristic confidence + suggested diff. Status AWAITING_APPROVAL; real code untouched.
6. Press **test-fix** (sandbox pytest), then **verify** (health + failing endpoint in the sandbox copy) -> RESOLVED (sandbox only).
7. Press **approve**. Show the timeline and the metrics cards.
8. Trigger **Slow response** / **HTTP 500**: show NEEDS_REVIEW (honest limit: no safe auto-fix).
9. Show `EVAL_RESULTS.md` and `python -m pytest` (72 passed).

# Pitch (30 sec)
"When a Flask app breaks, developers lose time reading logs, guessing causes and testing fixes. DevGuard AI detects the failure, groups duplicates, explains the likely cause, proposes a patch, tests it in an isolated copy, and verifies recovery. A human approves every real change. It is built for reliability: retries with backoff, idempotent incident creation, safe sandbox, graceful fallback without an AI key, and measured results instead of claims."

# 8 slides
1 Title | 2 Problem (manual MTTR) | 3 Solution loop Detect->Diagnose->Fix->Test->Verify | 4 Architecture (README) | 5 Stack | 6 Live demo screenshots | 7 Reliability + EVAL_RESULTS table (+ your manual timings) | 8 Limits and future work (more fix types, real LLM, Docker sandbox)

# API
GET /api/health, /api/metrics, /api/incidents, /api/incidents/<id>, /api/incidents/<id>/timeline
POST /api/monitor/start|stop, /api/demo/trigger/<zero|config|db|slow|http500>, /api/incidents/<id>/diagnose|test-fix|verify|approve
IDs look like INC-1A2B3C4D. Wrong state -> 409, bad id -> 404, bad trigger -> 400.

# Bonus demo step (30 s): reliability
With monitoring ON, close the sample-app terminal (Ctrl+C). Within about 10 s the **App health** card turns `down`, a critical `ApplicationUnavailable` incident appears with Retries = 3 (waits 0.5/1/2 s). Start `python sample_app\app.py` again: the card returns to `up` and a `health_up` event is stored. This shows retries, exhaustion handling and honest health state.

# Button names in the new dashboard
Incidents page: **Run diagnosis**, **Test fix in sandbox**, **Verify recovery**, **Approve fix** (they enable one at a time). Simulate buttons are on Overview and Live Monitoring. Suggested order for the video: Overview > Live Monitoring (UP) > trigger > Incidents (detail) > AI Diagnosis > Suggested Fixes > Sandbox Testing > Recovery Verification > Analytics.
