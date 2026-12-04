# DevGuard AI evaluation (measured, not invented)

## Environment used for these measurements
- OS: Linux-6.18.44-fc-v880-x86_64-with-glibc2.39 (NOT Windows unless the line says Windows)
- Python 3.12.3; flask 3.1.3, pytest 9.2.0, requests 2.34.2
- Log scenarios use the Flask test client (no real HTTP); health scenarios use real localhost HTTP. Numbers vary by machine; re-run on your own PC before quoting them.

Method: each failure hits the sample app (simulated), the monitor reads the log, then the real pipeline runs (diagnose, sandbox tests, sandbox verification).
MTTD = incident created time minus the error's own log timestamp. Live mode adds up to MONITOR_INTERVAL seconds of polling delay.
Retry rows: 'Application unavailable' = nothing listening (retries exhaust: 3 retries, waits 0.5/1/2 s). Late-start = server comes up 0.8 s after the first attempt.
Sandbox 'recovery' = patched copy answers /health and the failing endpoint with 200. Production is never modified.
Manual baseline: time yourself fixing the same bug by hand and fill in the last column.

| Scenario | Requests | Error type | MTTD s | Diagnosis s | Retries | Sandbox tests | Sandbox recovery | Final status | Dupes suppressed | Manual time (you fill in) |
|---|---|---|---|---|---|---|---|---|---|---|
| Division by zero | 1 | ZeroDivisionError | 0.002 | 0.012 | 0 | pass | pass | RESOLVED | 0 | ___ |
| Missing configuration | 1 | KeyError | 0.002 | 0.010 | 0 | pass | pass | RESOLVED | 0 | ___ |
| Database failure | 1 | OperationalError | 0.002 | 0.009 | 0 | pass | pass | RESOLVED | 0 | ___ |
| Slow response | 1 | SlowResponse | 0.002 | 0.006 | 0 | n/a | n/a | NEEDS_REVIEW | 0 | ___ |
| Repeated HTTP 500 (x5) | 5 | RuntimeError | 0.003 | 0.007 | 0 | n/a | n/a | NEEDS_REVIEW | 4 | ___ |
| Application unavailable | 0 | ApplicationUnavailable | n/a | 0.007 | 3 | n/a | n/a | NEEDS_REVIEW | 0 | ___ |

## Summary metrics
- Mean time to detect (log timestamp -> incident created, log scenarios): 0.0022 s
- Mean diagnosis time (INVESTIGATING -> DIAGNOSIS_COMPLETE): 0.0029 s
- Duplicate incidents suppressed: 4
- Sandbox test pass rate: 100% (3/3)
- Sandbox recovery verification rate: 100% (3/3)
- Retry success rate (health-check retry sequences): 50% (1/2); late-start app recovered with no false incident: True
